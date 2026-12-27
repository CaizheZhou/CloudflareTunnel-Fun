"""应用上下文：依赖组合 + 全局操作状态与进程持有。"""

from __future__ import annotations

import threading

from ..core.config_store import ConfigStore
from ..core.app_settings import AppSettings
from ..core.log_bus import LogBus
from ..core.models import BinaryStatus, OpState
from ..core.platform_paths import PlatformPaths
from ..infra.cloudflare_api import CloudflareApi
from ..infra.cloudflared_cli import CloudflaredCli
from ..infra.process_runner import ManagedProcess, ProcessRunner


class AppContext:
    def __init__(self, paths: PlatformPaths | None = None) -> None:
        self.paths = paths or PlatformPaths()
        self.log_bus = LogBus()
        self.config = ConfigStore(self.paths)
        self.settings = AppSettings(self.paths.config_path.parent / "settings.json")
        self.runner = ProcessRunner(self.log_bus)
        self.cli = CloudflaredCli(self.runner, self.paths, self.log_bus)
        self.api = CloudflareApi(self.log_bus)
        self.state_lock = threading.Lock()
        self.global_cancel = threading.Event()
        self.op_state: OpState = OpState.IDLE
        self.binary_status = BinaryStatus()
        self.quick_process: ManagedProcess | None = None
        self.quick_url: str = ""
        self.named_process: ManagedProcess | None = None
        self.named_tunnel_name: str = ""
        from .bundle import ServiceBundle

        self.services = ServiceBundle(self)

    @property
    def binary(self) -> str:
        return self.binary_status.path

    def require_binary(self) -> str:
        if not self.binary_status.found or not self.binary_status.path:
            raise RuntimeError("未检测到 cloudflared，请先点击底部「一键安装」")
        return self.binary_status.path

    def set_state(self, state: OpState) -> None:
        self.op_state = state

    def is_busy(self) -> bool:
        return self.op_state != OpState.IDLE

    def shutdown(self) -> None:
        """窗口关闭清理：终止本程序启动的隧道进程与后台任务（FR-24）。"""
        self.global_cancel.set()
        for attr in ("quick_process", "named_process"):
            proc: ManagedProcess | None = getattr(self, attr)
            if proc is not None:
                self.log_bus.info(f"关闭程序，正在终止进程 PID={proc.pid}")
                proc.stop()
                setattr(self, attr, None)
        self.quick_url = ""
        self.named_tunnel_name = ""
        # 本地测试服务在子线程里跑，进程退出前必须显式关闭端口
        try:
            self.services.demo.stop()
        except Exception:
            pass
        self.set_state(OpState.IDLE)
