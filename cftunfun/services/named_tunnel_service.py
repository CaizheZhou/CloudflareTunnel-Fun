"""命名隧道与域名绑定全流程（FR-13 ~ FR-17，CR-01）。"""

from __future__ import annotations

import threading
from typing import Callable

from ..core.config_store import ConfigCorruptedError
from ..core.models import TunnelRecord
from ..core.validators import (
    longest_zone_match,
    validate_fqdn,
    validate_host_header,
    validate_port,
    validate_tunnel_name,
)
from ..infra.cloudflare_api import CloudflareApiError, exact_cname_matches
from ..infra.process_runner import ProcessError
from .context import AppContext

StageCallback = Callable[[str], None]


class NamedTunnelService:
    def __init__(self, ctx: AppContext) -> None:
        self.ctx = ctx

    def create(
        self,
        name_value: object,
        domain_value: object,
        port_value: object,
        *,
        install_service: bool = False,
        host_value: object = "",
        cancel: threading.Event | None = None,
        on_stage: StageCallback | None = None,
    ) -> TunnelRecord:
        cancel = cancel or self.ctx.global_cancel

        def stage(text: str) -> None:
            self.ctx.log_bus.info(text)
            if on_stage:
                try:
                    on_stage(text)
                except Exception:
                    pass

        name = validate_tunnel_name(name_value)
        domain = validate_fqdn(domain_value)
        port = validate_port(port_value)
        host = validate_host_header(host_value)

        # 1. 前置检查
        if not self.ctx.paths.cert_path.is_file():
            raise RuntimeError("未检测到 ~/.cloudflared/cert.pem，请先到「账号与凭据」页执行 cloudflared tunnel login")
        try:
            token = self.ctx.config.api_token
        except ConfigCorruptedError as exc:
            raise RuntimeError(str(exc)) from exc
        if not token:
            raise RuntimeError("尚未配置 API Token，请先到「账号与凭据」页保存具备 Zone:Read、DNS:Edit、Cloudflare Tunnel:Edit 权限的 Token")

        binary = self.ctx.require_binary()
        stage("前置检查通过：cert.pem 与 API Token 已就绪")

        # 2. 创建隧道
        stage(f"步骤 1/6：cloudflared tunnel create {name}")
        uuid = self.ctx.cli.create_tunnel(binary, name, cancel=cancel)
        stage(f"已解析隧道 UUID：{uuid}")
        cname_target = f"{uuid}.cfargotunnel.com"

        # 3. 生成 config.yml（失败则中止后续 DNS 步骤）
        stage("步骤 2/6：生成 ~/.cloudflared/config.yml 与 ingress 规则")
        try:
            self.ctx.cli.write_config(uuid, domain, port, host)
        except OSError as exc:
            self.ctx.log_bus.error(
                f"隧道已创建（UUID={uuid}，域名={domain}）但 config.yml 写入失败：{exc}；"
                "后续 DNS 步骤已中止，请人工处理"
            )
            raise RuntimeError(f"隧道已创建但 config.yml 写入失败：{exc}") from exc

        # 4. Zone 识别
        stage("步骤 3/6：识别 Cloudflare 托管 Zone")
        try:
            zones = self.ctx.api.list_zones(token, cancel=cancel)
        except CloudflareApiError as exc:
            self.ctx.log_bus.error(
                f"隧道已创建（UUID={uuid}，域名={domain}），Zone 识别失败：{exc}；未执行 DNS 写入"
            )
            raise RuntimeError(f"Zone 识别失败（隧道已创建，UUID={uuid}）：{exc}") from exc
        zone_name = longest_zone_match(domain, [z.name for z in zones])
        zone = next((z for z in zones if z.name == zone_name), None)
        if zone is None:
            self.ctx.log_bus.error(
                f"隧道已创建（UUID={uuid}，域名={domain}），但域名未在 Cloudflare 托管，停止创建 CNAME"
            )
            raise RuntimeError(f"域名 {domain} 未在 Cloudflare 托管，无法创建代理 CNAME（隧道已创建，UUID={uuid}）")
        stage(f"匹配到 Zone：{zone.name}（{zone.id}）")

        # 5. 创建代理 CNAME（幂等，禁止覆盖其他目标）
        stage(f"步骤 4/6：检查并创建代理 CNAME → {cname_target}")
        try:
            existing = self.ctx.api.list_dns_records(token, zone.id, domain, cancel=cancel)
            exact = exact_cname_matches(existing, domain, uuid)
            if exact:
                stage("已存在精确匹配的代理 CNAME，幂等跳过")
            else:
                same_name_cname = [r for r in existing if r.type == "CNAME" and r.name.rstrip(".").lower() == domain.lower()]
                if same_name_cname:
                    raise CloudflareApiError(
                        f"同名 CNAME 已存在且指向其他目标：{same_name_cname[0].content}，拒绝覆盖既有记录"
                    )
                self.ctx.api.create_proxied_cname(token, zone.id, domain, cname_target, cancel=cancel)
                stage("代理 CNAME 创建成功")
        except CloudflareApiError as exc:
            self.ctx.log_bus.error(
                f"隧道已创建（UUID={uuid}，域名={domain}），DNS 未创建：{exc}；不会覆盖既有 DNS 记录"
            )
            raise RuntimeError(f"DNS 创建失败（隧道已创建，UUID={uuid}）：{exc}") from exc

        # 6. 保存本地元数据
        record = TunnelRecord(
            name=name,
            uuid=uuid,
            domain=domain,
            local_port=port,
            zone_id=zone.id,
            cname_target=cname_target,
            service_installed=install_service,
            created_at=self.ctx.config.now_iso(),
        )
        stage("步骤 5/6：保存本地隧道元数据")
        try:
            self.ctx.config.add_tunnel(record)
        except (OSError, ConfigCorruptedError) as exc:
            self.ctx.log_bus.error(f"隧道与 DNS 已存在，但本地元数据保存失败：{exc}；删除时将无法自动定位 CNAME")
            raise RuntimeError(f"本地元数据保存失败（隧道与 DNS 已创建）：{exc}") from exc

        # 7. 运行分支
        stage("步骤 6/6：按选项启动隧道")
        if install_service:
            try:
                result = self.ctx.cli.install_service(binary, self.ctx.paths.cloudflared_config_path, cancel=cancel)
                if not result.ok:
                    raise ProcessError(result.text or "系统服务安装失败")
                self.ctx.log_bus.ok("系统服务/开机自启安装成功，隧道由系统服务承载")
            except (ProcessError, OSError) as exc:
                self.ctx.log_bus.error(f"系统服务安装失败：{exc}；回退到 GUI 内运行模式")
                self.ctx.named_process = self.ctx.cli.run_named_tunnel(binary, name)
                self.ctx.named_tunnel_name = name
                record.service_installed = False
                self.ctx.config.add_tunnel(record)
                raise RuntimeError(
                    f"系统服务安装失败（{exc}），已回退在 GUI 内启动隧道并持续显示日志"
                ) from exc
        else:
            self.ctx.named_process = self.ctx.cli.run_named_tunnel(binary, name)
            self.ctx.named_tunnel_name = name
            self.ctx.log_bus.ok("隧道已在 GUI 内启动，输出持续写入底部运行日志")
        return record

    def stop_named_tunnel(self) -> None:
        proc = self.ctx.named_process
        if proc is None:
            return
        self.ctx.log_bus.info(f"正在停止 GUI 内命名隧道：{self.ctx.named_tunnel_name}")
        proc.stop()
        self.ctx.named_process = None
        self.ctx.named_tunnel_name = ""
        self.ctx.log_bus.ok("GUI 内命名隧道已停止")
