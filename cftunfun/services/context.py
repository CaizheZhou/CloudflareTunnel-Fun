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
from ..infra.log_file import FileLogSink
from ..infra.process_runner import ManagedProcess, ProcessRunner


class AppContext:
    def __init__(self, paths: PlatformPaths | None = None) -> None:
        self.paths = paths or PlatformPaths()
        self.log_bus = LogBus()
        self.config = ConfigStore(self.paths)
        self.settings = AppSettings(self.paths.config_path.parent / "settings.json")
        # 日志落盘：越早挂上越好，否则启动阶段的日志（检测 cloudflared、
        # 更新通道探测）会漏掉——那些恰好是最常被报上来的部分。
        self.log_sink = FileLogSink(
            self.paths.log_dir,
            retention_days=int(self.settings.get("log_retention_days")),
        )
        if bool(self.settings.get("log_to_file")):
            self.log_sink.set_enabled(True)
        self.log_bus.subscribe(self.log_sink.write)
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
        self._warm_up_route()

    def _warm_up_route(self) -> None:
        """后台预热 GitHub 通道，让整个会话复用同一条路。

        一次探测约 1.4s（三个域名并发取最慢那个）。原来更新检查、cloudflared
        下载、镜像清单、打赏名单各自 probe 一遍，用户点一次「检查更新」就要
        白等好几秒。现在启动时探一次并钉住，下次启动重新探。

        放后台线程：探测要等网络，绝不能挡住窗口出现。
        """
        import os

        from ..infra import net_probe

        # 测试环境不预热：后台线程会一直占着 session_route 的锁去等网络，
        # 后续用例取通道时全堵在这把锁上，整套测试从 50s 拖到超时。
        if os.environ.get("CFTUNFUN_NO_WARMUP"):
            return

        def run() -> None:
            try:
                choice = net_probe.session_route(cancel=self.global_cancel)
            except Exception as exc:  # 探测失败不致命，后续请求会各自重试
                self.log_bus.warn(f"启动通道探测失败：{exc}")
                return
            if choice.available:
                self.log_bus.info(
                    f"更新通道已固定为「{choice.channel_name}」"
                    f"（{choice.reason}），本会话内所有下载都走它"
                )
            else:
                self.log_bus.warn(f"所有 GitHub 通道均不可用：{choice.reason}")

        threading.Thread(target=run, daemon=True, name="net-probe-warmup").start()

    @property
    def binary(self) -> str:
        return self.binary_status.path

    def require_binary(self) -> str:
        if not self.binary_status.found or not self.binary_status.path:
            raise RuntimeError("未检测到 cloudflared，请先点击底部「一键安装」")
        return self.binary_status.path

    def __enter__(self) -> "AppContext":
        return self

    def __exit__(self, *exc_info) -> None:
        self.shutdown()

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
        # 最后关闭日志文件句柄：放在 set_state 之后，让收尾日志也写进去
        try:
            self.log_sink.stop()
        except Exception:
            pass
