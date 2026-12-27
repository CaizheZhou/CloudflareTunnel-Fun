"""cloudflared 检测与一键安装（FR-02 ~ FR-06）。"""

from __future__ import annotations

import threading

from ..core.models import BinaryStatus
from .context import AppContext


class InstallerService:
    def __init__(self, ctx: AppContext) -> None:
        self.ctx = ctx

    def detect(self, cancel: threading.Event | None = None) -> BinaryStatus:
        status = self.ctx.cli.detect(cancel=cancel or self.ctx.global_cancel)
        self.ctx.binary_status = status
        return status

    def install(self, cancel: threading.Event | None = None) -> BinaryStatus:
        token = cancel or self.ctx.global_cancel
        self.ctx.cli.install(cancel=token)
        return self.detect(token)
