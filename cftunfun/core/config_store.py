"""~/.cftunfun/config.json 原子读写、白名单字段与权限收紧（4.1 / A-05 / CR-01）。"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from .models import TunnelRecord
from .platform_paths import PlatformPaths, tighten_file
from .secret_masker import masker


class ConfigCorruptedError(RuntimeError):
    """配置文件损坏或不可解析。"""


class ConfigStore:
    def __init__(self, paths: PlatformPaths | None = None) -> None:
        self.paths = paths or PlatformPaths()
        self._cache: dict[str, Any] | None = None

    def _load(self) -> dict[str, Any]:
        path = self.paths.config_path
        if not path.exists():
            return {"api_token": "", "tunnels": []}
        try:
            raw = path.read_text(encoding="utf-8")
            data = json.loads(raw) if raw.strip() else {}
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ConfigCorruptedError(f"配置文件读取/解析失败：{path}") from exc
        if not isinstance(data, dict):
            raise ConfigCorruptedError(f"配置文件结构损坏：{path}")
        tunnels = data.get("tunnels", [])
        if not isinstance(tunnels, list):
            raise ConfigCorruptedError(f"配置文件 tunnels 字段损坏：{path}")
        return {
            "api_token": str(data.get("api_token", "") or ""),
            "tunnels": [
                TunnelRecord.from_dict(item).to_dict()
                for item in tunnels
                if isinstance(item, dict)
            ],
        }

    def read(self, *, refresh: bool = False) -> dict[str, Any]:
        """读取配置；每次默认重新读取以反映外部修改（FR-12）。"""
        if refresh or self._cache is None:
            data = self._load()
            self._cache = data
            masker.register(data["api_token"])
        return self._cache

    def _write(self, data: dict[str, Any]) -> None:
        self.paths.ensure_dirs()
        payload = {
            "api_token": str(data.get("api_token", "") or ""),
            "tunnels": [TunnelRecord.from_dict(item).to_dict() for item in data.get("tunnels", [])],
        }
        path = self.paths.config_path
        fd, tmp = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            tighten_file(Path(tmp))
            os.replace(tmp, path)
            tighten_file(path)
        finally:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        self._cache = payload
        masker.register(payload["api_token"])

    @property
    def api_token(self) -> str:
        return self.read(refresh=True)["api_token"]

    def set_api_token(self, token: str) -> None:
        data = self.read()
        data["api_token"] = token
        self._write(data)
        masker.register(token)

    def clear_api_token(self) -> None:
        data = self.read()
        data["api_token"] = ""
        self._write(data)

    def tunnels(self) -> list[TunnelRecord]:
        return [TunnelRecord.from_dict(item) for item in self.read(refresh=True)["tunnels"]]

    def find_tunnel(self, name: str) -> TunnelRecord | None:
        for record in self.tunnels():
            if record.name == name:
                return record
        return None

    def find_tunnel_by_uuid(self, uuid: str) -> TunnelRecord | None:
        for record in self.tunnels():
            if record.uuid.lower() == uuid.lower():
                return record
        return None

    def add_tunnel(self, record: TunnelRecord) -> None:
        data = self.read()
        items = [TunnelRecord.from_dict(item) for item in data["tunnels"]]
        items = [item for item in items if item.uuid.lower() != record.uuid.lower()]
        items.append(record)
        data["tunnels"] = [item.to_dict() for item in items]
        self._write(data)

    def remove_tunnel(self, uuid: str) -> None:
        data = self.read()
        items = [
            TunnelRecord.from_dict(item)
            for item in data["tunnels"]
            if str(item.get("uuid", "")).lower() != uuid.lower()
        ]
        data["tunnels"] = [item.to_dict() for item in items]
        self._write(data)

    @staticmethod
    def now_iso() -> str:
        return datetime.now().replace(microsecond=0).isoformat()
