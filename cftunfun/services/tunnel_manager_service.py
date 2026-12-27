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
