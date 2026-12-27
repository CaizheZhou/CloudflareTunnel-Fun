"""~/.cftunfun/settings.json 原子读写：应用偏好（关闭最小化到托盘等）。

与 config.json（凭据与隧道元数据）分离，白名单字段，损坏时回退默认值。
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from .platform_paths import tighten_file

# 白名单：键 -> 默认值
DEFAULTS: dict[str, bool] = {
    "close_to_tray": False,  # 关闭窗口时最小化到托盘
}


class AppSettings:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._cache: dict[str, bool] | None = None

    def _load(self) -> dict[str, bool]:
        if not self.path.exists():
            return dict(DEFAULTS)
        try:
            raw = self.path.read_text(encoding="utf-8")
            data = json.loads(raw) if raw.strip() else {}
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return dict(DEFAULTS)
        if not isinstance(data, dict):
            return dict(DEFAULTS)
        return {key: bool(data.get(key, default)) for key, default in DEFAULTS.items()}

    def read(self, *, refresh: bool = False) -> dict[str, bool]:
        if refresh or self._cache is None:
            self._cache = self._load()
        return dict(self._cache)

    def get(self, key: str) -> bool:
        if key not in DEFAULTS:
            raise KeyError(key)
        return self.read().get(key, DEFAULTS[key])

    def set(self, key: str, value: bool) -> None:
        if key not in DEFAULTS:
            raise KeyError(key)
        data = self.read()
        data[key] = bool(value)
        self._write(data)

    def _write(self, data: dict[str, bool]) -> None:
        """原子写：临时文件 + fsync + os.replace，权限收紧。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {key: bool(data.get(key, default)) for key, default in DEFAULTS.items()}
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
