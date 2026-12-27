"""cloudflared 检测与一键安装 / 一键更新（FR-02 ~ FR-06）。"""

from __future__ import annotations

import threading

from ..core.models import BinaryStatus
from .context import AppContext


class InstallerService:
    def __init__(self, ctx: AppContext) -> None:
        self.ctx = ctx

    def detect(
        self,
        cancel: threading.Event | None = None,
        *,
        check_latest: bool = False,
    ) -> BinaryStatus:
        """检测本地 cloudflared（纯本地操作，快）。

        默认不查询官方最新版本：该查询是纯网络操作（探测多个镜像，弱网下可达
        数秒），放进全局操作锁会阻塞其它页面（实测导致「检查更新」按钮长时间
        不可用）。需要版本信息时由调用方单独调用 check_latest()。
        """
        token = cancel or self.ctx.global_cancel
        status = self.ctx.cli.detect(cancel=token)
        if status.found and check_latest:
            self._attach_latest(status, token)
        self.ctx.binary_status = status
        return status

    def check_latest(self, cancel: threading.Event | None = None) -> None:
        """查询 cloudflared 官方最新版本并更新 ctx.binary_status。

        不占用全局操作锁：这是纯网络查询，失败只记录，不影响本地检测结果。
        """
        token = cancel or self.ctx.global_cancel
        status = self.ctx.binary_status
        if not status.found:
            return
        self._attach_latest(status, token)

    def _attach_latest(self, status: BinaryStatus, token: threading.Event) -> None:
        try:
            status.latest_version = self.ctx.cli.fetch_latest_version(cancel=token)
            if status.update_available:
                self.ctx.log_bus.info(
                    f"cloudflared 有可用更新：{status.version} → {status.latest_version}"
                )
            else:
                self.ctx.log_bus.info(f"cloudflared 已是最新版本（{status.version}）")
        except Exception as exc:  # 查询失败不影响本地检测结果
            status.update_error = str(exc)
            self.ctx.log_bus.warn(f"cloudflared 最新版本查询失败：{exc}")

    def install(self, cancel: threading.Event | None = None) -> BinaryStatus:
        """安装或更新 cloudflared。已安装时视为升级操作。"""
        token = cancel or self.ctx.global_cancel
        was_installed = self.ctx.binary_status.found
        action = "更新" if was_installed else "安装"
        self.ctx.log_bus.info(f"开始{action} cloudflared ...")
        self.ctx.cli.install(cancel=token)
        return self.detect(token, check_latest=True)
