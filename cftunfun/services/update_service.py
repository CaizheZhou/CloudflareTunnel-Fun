"""程序自身更新：检查、下载、校验、替换。

替换策略：
  * 已打包 EXE：把新版本写为 `cftunfun.exe.new`，再生成一个批处理脚本，在
    本进程退出后把 `.new` 覆盖为正式文件名并重启——Windows 无法覆盖正在运行
    的可执行文件，因此必须「退出后替换」；
  * 源码运行：不做自替换，只提示到 Release 页面下载。
"""

from __future__ import annotations

import os
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from ..core.version import normalize
from ..infra.net_probe import RouteChoice
from ..infra.update_client import ReleaseClient, UpdateError, UpdateInfo
from .context import AppContext


@dataclass
class UpdateCheckResult:
    current: str
    latest: UpdateInfo
    update_available: bool
    route: RouteChoice
    packaged: bool


class UpdateService:
    def __init__(self, ctx: AppContext) -> None:
        self.ctx = ctx
        self.client = ReleaseClient(ctx.log_bus)

    @property
    def packaged(self) -> bool:
        return bool(getattr(sys, "frozen", False))

    @property
    def current_version(self) -> str:
        from .. import __version__

        return __version__

    def staged_path(self) -> Path:
        """新版本暂存位置：与当前 EXE 同目录（保证同一卷，便于原子替换）。"""
        base = Path(sys.executable).resolve().parent if self.packaged else self.ctx.paths.cftunfun_dir / "update"
        return base / "cftunfun.exe.new"

    def check(self, *, cancel: threading.Event | None = None) -> UpdateCheckResult:
        route = self.client.probe(cancel=cancel)
        if not route.available:
            raise UpdateError(route.reason)
        info = self.client.fetch_latest(cancel=cancel)
        available = info.is_newer_than(self.current_version)
        self.ctx.log_bus.info(
            f"版本检查：当前 {self.current_version} · 最新 {info.version} · "
            f"{'有可用更新' if available else '已是最新'}"
        )
        return UpdateCheckResult(self.current_version, info, available, route, self.packaged)

    def download(
        self,
        info: UpdateInfo,
        *,
        cancel: threading.Event | None = None,
        on_progress=None,
    ) -> Path:
        if not self.packaged:
            raise UpdateError("源码运行模式下不支持自动更新，请到 Release 页面下载新版本")
        return self.client.download(info, self.staged_path(), cancel=cancel, on_progress=on_progress)

    def apply(self) -> None:
        """生成替换脚本；调用方需在之后退出程序。"""
        if not self.packaged:
            raise UpdateError("源码运行模式下不支持自动替换")
        staged = self.staged_path()
        if not staged.is_file():
            raise UpdateError("未找到已校验的新版本文件，请重新下载")
        target = Path(sys.executable).resolve()
        script = staged.parent / "_apply_update.bat"
        # 等待本进程退出 → 覆盖 → 重启 → 自删
        content = (
            "@echo off\r\n"
            "chcp 65001 >nul\r\n"
            "setlocal\r\n"
            f'set "SRC={staged}"\r\n'
            f'set "DST={target}"\r\n'
            ":wait\r\n"
            f'tasklist /FI "PID eq {os.getpid()}" 2>nul | find "{os.getpid()}" >nul\r\n'
            "if not errorlevel 1 (\r\n"
            "    timeout /t 1 /nobreak >nul\r\n"
            "    goto wait\r\n"
            ")\r\n"
            'copy /Y "%SRC%" "%DST%" >nul\r\n'
            'if errorlevel 1 (\r\n'
            '    echo 替换失败，请手动把 cftunfun.exe.new 覆盖为 cftunfun.exe\r\n'
            "    pause\r\n"
            "    exit /b 1\r\n"
            ")\r\n"
            'del "%SRC%" >nul 2>nul\r\n'
            'start "" "%DST%"\r\n'
            'del "%~f0" >nul 2>nul\r\n'
        )
        script.write_text(content, encoding="utf-8")
        self.ctx.log_bus.info(f"已生成替换脚本：{script}")
        import subprocess

        subprocess.Popen(
            ["cmd.exe", "/c", str(script)],
            close_fds=True,
            creationflags=0x00000008,  # DETACHED_PROCESS
        )
        self.ctx.log_bus.ok("更新脚本已启动，程序即将退出并重启为新版本")

    def discard(self) -> None:
        self.staged_path().unlink(missing_ok=True)


def current_version_label() -> str:
    from .. import __version__

    return normalize(__version__)
