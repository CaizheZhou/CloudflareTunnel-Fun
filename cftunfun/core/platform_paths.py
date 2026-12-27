"""用户目录与跨平台 cloudflared 常见安装位置（0.3 / 7.6）。"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


class PlatformPaths:
    def __init__(self, home: Path | None = None) -> None:
        self.home = Path(home) if home else Path.home()
        self.cftunfun_dir = self.home / ".cftunfun"
        self.config_path = self.cftunfun_dir / "config.json"
        self.cloudflared_dir = self.home / ".cloudflared"
        self.cert_path = self.cloudflared_dir / "cert.pem"
        self.cloudflared_config_path = self.cloudflared_dir / "config.yml"
        self.bin_dir = self.cftunfun_dir / "bin"
        self.log_dir = self.cftunfun_dir / "logs"
        self.executable_name = "cloudflared.exe" if sys.platform == "win32" else "cloudflared"

    def ensure_dirs(self) -> None:
        self.cftunfun_dir.mkdir(parents=True, exist_ok=True)
        self.cloudflared_dir.mkdir(parents=True, exist_ok=True)
        _tighten_dir(self.cftunfun_dir)

    def resolve_in_path(self, name: str = "cloudflared") -> str:
        return shutil.which(name) or ""

    def common_locations(self) -> list[Path]:
        home = self.home
        if sys.platform == "win32":
            local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
            program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
            return [
                local / "Microsoft" / "WinGet" / "Links" / "cloudflared.exe",
                program_files / "cloudflared" / "cloudflared.exe",
                home / ".cloudflared" / "cloudflared.exe",
                local / "cftunfun" / "bin" / "cloudflared.exe",
            ]
        if sys.platform == "darwin":
            return [
                Path("/opt/homebrew/bin/cloudflared"),
                Path("/usr/local/bin/cloudflared"),
                home / ".local" / "bin" / "cloudflared",
            ]
        return [
            Path("/usr/local/bin/cloudflared"),
            Path("/usr/bin/cloudflared"),
            home / ".local" / "bin" / "cloudflared",
            home / ".cftunfun" / "bin" / "cloudflared",
        ]


def _tighten_dir(path: Path) -> None:
    if sys.platform != "win32":
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass


def tighten_file(path: Path) -> None:
    """收紧配置文件权限：POSIX 0600，Windows 仅当前用户 ACL。"""
    if sys.platform != "win32":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    else:
        try:
            import subprocess

            subprocess.run(
                ["icacls", str(path), "/inheritance:r", "/grant:r", f"{os.environ.get('USERNAME', '')}:F"],
                check=False,
                capture_output=True,
                creationflags=0x08000000,  # CREATE_NO_WINDOW
            )
        except OSError:
            pass
