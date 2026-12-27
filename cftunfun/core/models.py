"""领域模型与操作状态枚举（零 UI 依赖）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class OpState(str, Enum):
    IDLE = "idle"
    DETECTING = "detecting"
    INSTALLING = "installing"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    CREATING = "creating"
    DELETING = "deleting"
    AUTHORIZING = "authorizing"
    REFRESHING = "refreshing"


class LogLevel(str, Enum):
    INFO = "INFO"
    OK = "OK"
    WARN = "WARN"
    ERROR = "ERROR"
    CMD = "CMD"


@dataclass
class LogEntry:
    level: LogLevel
    text: str


@dataclass
class Capabilities:
    http_host_header: bool = False
    edge_ip_version: bool = False
    protocol: bool = False
    probed: bool = False
    error: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "http_host_header": self.http_host_header,
            "edge_ip_version": self.edge_ip_version,
            "protocol": self.protocol,
            "probed": self.probed,
            "error": self.error,
        }


@dataclass
class BinaryStatus:
    found: bool = False
    path: str = ""
    version: str = ""
    capabilities: Capabilities = field(default_factory=Capabilities)
    error: str = ""
    latest_version: str = ""  # 官方最新版本（未查询到则为空）
    update_error: str = ""  # 最新版本查询失败原因

    @property
    def label(self) -> str:
        if not self.found:
            return "未检测到 cloudflared"
        version = self.version or "版本未知"
        return f"已检测到 · {version}"

    @property
    def update_available(self) -> bool:
        """已安装且官方版本更新时为 True。"""
        if not self.found or not self.version or not self.latest_version:
            return False
        from .version import is_newer

        return is_newer(self.latest_version, self.version)


@dataclass
class TunnelRecord:
    name: str
    uuid: str
    domain: str
    local_port: int
    zone_id: str = ""
    cname_target: str = ""
    service_installed: bool = False
    created_at: str = ""

    @property
    def cf_target(self) -> str:
        return f"{self.uuid}.cfargotunnel.com"

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "uuid": self.uuid,
            "domain": self.domain,
            "local_port": self.local_port,
            "zone_id": self.zone_id,
            "cname_target": self.cname_target or self.cf_target,
            "service_installed": self.service_installed,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TunnelRecord":
        return cls(
            name=str(data.get("name", "")),
            uuid=str(data.get("uuid", "")),
            domain=str(data.get("domain", "")),
            local_port=int(data.get("local_port", 0) or 0),
            zone_id=str(data.get("zone_id", "")),
            cname_target=str(data.get("cname_target", "")),
            service_installed=bool(data.get("service_installed", False)),
            created_at=str(data.get("created_at", "")),
        )


@dataclass
class ZoneInfo:
    id: str
    name: str
    status: str = "active"


@dataclass
class DnsRecord:
    id: str
    type: str
    name: str
    content: str
    proxied: bool = False
