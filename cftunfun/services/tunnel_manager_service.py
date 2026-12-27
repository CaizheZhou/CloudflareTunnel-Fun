"""隧道列表查询与安全删除（FR-18 ~ FR-21，精确 CNAME 清理）。"""

from __future__ import annotations

import threading

from ..core.config_store import ConfigCorruptedError
from ..core.models import TunnelRecord
from ..infra.cloudflare_api import CloudflareApiError, exact_cname_matches
from ..infra.process_runner import ProcessError
from .context import AppContext


class TunnelManagerService:
    def __init__(self, ctx: AppContext) -> None:
        self.ctx = ctx

    def list_cloud_tunnels(self, cancel: threading.Event | None = None) -> str:
        try:
            binary = self.ctx.require_binary()
        except RuntimeError as exc:
            self.ctx.log_bus.warn(f"云端隧道列表查询跳过：{exc}")
            raise
        result = self.ctx.cli.list_tunnels(binary, cancel=cancel or self.ctx.global_cancel)
        if not result.ok:
            raise ProcessError(result.text or "cloudflared tunnel list 失败")
        return result.text

    def local_records(self) -> list[TunnelRecord]:
        try:
            return self.ctx.config.tunnels()
        except ConfigCorruptedError as exc:
            self.ctx.log_bus.error(str(exc))
            raise

    # ---------- 本机隧道控制 ----------
    def running_name(self) -> str:
        """当前在本程序内运行的命名隧道名；没有则空串。"""
        return self.ctx.named_tunnel_name if self.ctx.named_process is not None else ""

    def start_local(self, record: TunnelRecord, *, cancel: threading.Event | None = None) -> str:
        """在本程序内启动某条本地记录的命名隧道。

        先按记录的 domain / local_port 重写 config.yml（记录可能被编辑过），
        再 `cloudflared tunnel run <name>`。已有别的命名隧道在跑时先停掉——
        两条命名隧道共用同一个 config.yml，同时跑必然互相踩。
        """
        cancel = cancel or self.ctx.global_cancel
        binary = self.ctx.require_binary()
        if not record.uuid:
            raise RuntimeError("该记录缺少 UUID，无法启动；请重新创建命名隧道")

        current = self.ctx.named_process
        if current is not None:
            if self.ctx.named_tunnel_name == record.name:
                return record.name
            self.ctx.log_bus.info(
                f"停止正在运行的命名隧道 {self.ctx.named_tunnel_name}，切换为 {record.name}"
            )
            current.stop()
            self.ctx.named_process = None
            self.ctx.named_tunnel_name = ""

        self.ctx.cli.write_config(record.uuid, record.domain, record.local_port)
        self.ctx.named_process = self.ctx.cli.run_named_tunnel(binary, record.name)
        self.ctx.named_tunnel_name = record.name
        self.ctx.log_bus.ok(
            f"命名隧道 {record.name} 已在 GUI 内启动（{record.domain} → localhost:{record.local_port}）"
        )
        return record.name

    def stop_local(self, *, cancel: threading.Event | None = None) -> str:
        """停止本程序内运行的命名隧道，返回被停止的隧道名。"""
        name = self.ctx.named_tunnel_name
        proc = self.ctx.named_process
        if proc is None:
            return ""
        self.ctx.log_bus.info(f"正在停止 GUI 内命名隧道：{name}")
        proc.stop()
        self.ctx.named_process = None
        self.ctx.named_tunnel_name = ""
        self.ctx.log_bus.ok(f"命名隧道 {name} 已停止")
        return name

    def update_local(
        self,
        uuid: str,
        *,
        domain: str,
        local_port: int,
        host_header: str = "",
        cancel: threading.Event | None = None,
    ) -> TunnelRecord:
        """编辑本地记录的域名 / 本地端口，并同步重写 config.yml。

        只改本工具保存的元数据与本地 config.yml——云端 ingress 由 cloudflared
        读取本地配置决定，所以改完重启隧道即生效，不需要动 API。
        若该隧道正在运行，改完必须重启才会用上新配置。
        """
        cancel = cancel or self.ctx.global_cancel
        record = self.ctx.config.find_tunnel_by_uuid(uuid)
        if record is None:
            raise RuntimeError("本地记录不存在（可能已被删除），请刷新后重试")

        record.domain = domain
        record.local_port = local_port
        self.ctx.config.add_tunnel(record)
        self.ctx.cli.write_config(record.uuid, record.domain, record.local_port, host_header)
        self.ctx.log_bus.ok(
            f"本地记录 {record.name} 已更新：{record.domain} → localhost:{record.local_port}"
        )
        if self.ctx.named_tunnel_name == record.name:
            self.ctx.log_bus.warn(
                f"隧道 {record.name} 正在运行，新配置需要停止后重新启动才会生效"
            )
        return record

    def delete(self, name: str, *, cancel: threading.Event | None = None) -> None:
        """按名称删除：分支 A 精确 CNAME → 隧道 → 元数据；分支 B 仅删隧道并提示 DNS 边界。"""
        cancel = cancel or self.ctx.global_cancel
        binary = self.ctx.require_binary()
        local: TunnelRecord | None = None
        try:
            local = self.ctx.config.find_tunnel(name)
        except ConfigCorruptedError as exc:
            raise RuntimeError(str(exc)) from exc

        if local is None:
            # 分支 B（FR-21）：不执行任何 DNS 查询与删除
            self.ctx.log_bus.warn(
                f"该隧道（{name}）无本工具保存的本地记录，无法据此自动定位并清理对应 DNS 记录，请手动检查 DNS"
            )
            result = self.ctx.cli.delete_tunnel(binary, name, cancel=cancel)
            if not result.ok:
                raise ProcessError(result.text or f"删除隧道 {name} 失败")
            self.ctx.log_bus.ok(f"隧道 {name} 已删除；未执行任何 DNS 记录删除")
            return

        # 分支 A（FR-20）
        zone_id = local.zone_id
        token = self.ctx.config.api_token
        if not token:
            raise RuntimeError("已配置 API Token 缺失，无法安全清理 CNAME；请先到账号页重新配置")

        if not zone_id:
            zones = self.ctx.api.list_zones(token, cancel=cancel)
            from ..core.validators import longest_zone_match

            zone_id = next(
                (z.id for z in zones if longest_zone_match(local.domain, [z.name]) == z.name),
                "",
            )
        if not zone_id:
            raise RuntimeError("无法定位该隧道对应的 Cloudflare Zone，已中止删除以免残留孤立 DNS")

        try:
            records = self.ctx.api.list_dns_records(token, zone_id, local.domain, cancel=cancel)
            matches = exact_cname_matches(records, local.domain, local.uuid)
        except CloudflareApiError as exc:
            self.ctx.log_bus.error(f"DNS 查询失败：{exc}；未删除隧道，保留本地元数据以便重试")
            raise RuntimeError(f"DNS 查询失败，未继续删隧道：{exc}") from exc

        if not matches:
            self.ctx.log_bus.warn(
                f"未找到精确匹配 {local.cf_target} 的 CNAME，不删除任何 DNS 记录，可能需手工清理"
            )
        else:
            for record in matches:
                self.ctx.log_bus.info(f"删除精确匹配的 CNAME：{record.name} → {record.content}")
                try:
                    self.ctx.api.delete_dns_record(token, zone_id, record.id, cancel=cancel)
                except CloudflareApiError as exc:
                    self.ctx.log_bus.error(f"CNAME 删除失败：{exc}；未删除隧道，保留本地元数据以便重试")
                    raise RuntimeError(f"CNAME 删除失败，未继续删隧道：{exc}") from exc
            self.ctx.log_bus.ok("精确匹配的 CNAME 已删除，其他 DNS 记录未受影响")

        target = local.uuid or local.name
        result = self.ctx.cli.delete_tunnel(binary, target, cancel=cancel)
        if not result.ok:
            err_text = result.text
            self.ctx.log_bus.error(
                f"CNAME 已删除但隧道删除失败（目标 {target}）：{err_text}；保留本地元数据以便人工/重试"
            )
            raise ProcessError(f"CNAME 已删除但隧道删除失败：{err_text}")

        self.ctx.config.remove_tunnel(local.uuid)
        self.ctx.log_bus.ok(f"隧道 {local.name} 已删除，本地元数据已同步移除")
