"""cloudflared 检测与一键安装 / 一键更新（FR-02 ~ FR-06）。"""

from __future__ import annotations

import threading

from ..core.models import BinaryStatus
from .context import AppContext


class InstallerService:
    def __init__(self, ctx: AppContext) -> None:
        self.ctx = ctx

    def detect(self, cancel: threading.Event | None = None, *, check_latest: bool = True) -> BinaryStatus:
        """检测本地 cloudflared；已安装时顺带查询官方最新版本以判断是否可更新。"""
        token = cancel or self.ctx.global_cancel
        status = self.ctx.cli.detect(cancel=token)
        if status.found and check_latest:
            try:
                status.latest_version = self.ctx.cli.fetch_latest_version(cancel=token)
                if status.update_available:
                    self.ctx.log_bus.info(
                        f"cloudflared 有可用更新：{status.version} → {status.latest_version}"
                    )
                else:
                    self.ctx.log_bus.info(
                        f"cloudflared 已是最新版本（{status.version}）"
                    )
            except Exception as exc:  # 查询失败不影响本地检测结果
                status.update_error = str(exc)
                self.ctx.log_bus.warn(f"cloudflared 最新版本查询失败：{exc}")
        self.ctx.binary_status = status
        return status

    def install(self, cancel: threading.Event | None = None) -> BinaryStatus:
        """安装或更新 cloudflared。已安装时视为升级操作。"""
        token = cancel or self.ctx.global_cancel
        was_installed = self.ctx.binary_status.found
        action = "更新" if was_installed else "安装"
        self.ctx.log_bus.info(f"开始{action} cloudflared ...")
        self.ctx.cli.install(cancel=token)
        return self.detect(token)
