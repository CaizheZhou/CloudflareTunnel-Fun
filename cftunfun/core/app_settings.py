"""~/.cftunfun/settings.json 原子读写：应用偏好（托盘 / 默认端口等）。

与 config.json（凭据与隧道元数据）分离，白名单字段，损坏时回退默认值。
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from .platform_paths import tighten_file

# 白名单：键 -> 默认值
DEFAULTS: dict[str, Any] = {
    "close_to_tray": False,  # 关闭窗口时最小化到托盘
    "default_port": 8088,  # 快速隧道默认端口
    "check_port_before_start": True,  # 启动前检测本地端口是否有服务监听
    "check_update_on_startup": True,  # 启动时静默检查更新
    "skipped_version": "",  # 用户选择「跳过此版本」时记录
}


def _coerce(key: str, value: object) -> Any:
    """按默认值类型收敛，避免损坏的配置文件注入错误类型。"""
    default = DEFAULTS[key]
    if isinstance(default, bool):
        return bool(value)
    if isinstance(default, int):
        try:
            number = int(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return default
        return number if 1 <= number <= 65535 else default
    if isinstance(default, str):
        text = "" if value is None else str(value)
        return text[:64]
    return value


class AppSettings:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._cache: dict[str, Any] | None = None

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return dict(DEFAULTS)
        try:
            raw = self.path.read_text(encoding="utf-8")
            data = json.loads(raw) if raw.strip() else {}
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return dict(DEFAULTS)
        if not isinstance(data, dict):
            return dict(DEFAULTS)
        return {key: _coerce(key, data.get(key, default)) for key, default in DEFAULTS.items()}

    def read(self, *, refresh: bool = False) -> dict[str, Any]:
        if refresh or self._cache is None:
            self._cache = self._load()
        return dict(self._cache)

    def get(self, key: str) -> Any:
        if key not in DEFAULTS:
            raise KeyError(key)
        return self.read().get(key, DEFAULTS[key])

    def set(self, key: str, value: object) -> None:
        if key not in DEFAULTS:
            raise KeyError(key)
        data = self.read()
        data[key] = _coerce(key, value)
        self._write(data)

    def _write(self, data: dict[str, Any]) -> None:
        """原子写：临时文件 + fsync + os.replace，权限收紧。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {key: _coerce(key, data.get(key, default)) for key, default in DEFAULTS.items()}
        fd, tmp = tempfile.mkstemp(prefix=".settings-", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            tighten_file(Path(tmp))
            os.replace(tmp, self.path)
            tighten_file(self.path)
        finally:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        self._cache = payload
