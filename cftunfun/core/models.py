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
    # 该 Zone 所属账号；/accounts 需要 Account:Read，而 /zones 响应里直接带着
    # account.id，所以从这里取——探测 Cloudflare Tunnel 权限时要用它拼路径
    account_id: str = ""


@dataclass
class DnsRecord:
    id: str
    type: str
    name: str
    content: str
    proxied: bool = False


@dataclass
class ScopeCheck:
    """单项 Token 权限的实测结果。

    Cloudflare 的 /user/tokens 需要 User API Tokens:Read 才能读取 Token 声明的
    policies，普通 Token 拿不到（实测返回 403 code 9109）。所以权限只能实测：
    对目标资源发一个只读请求，看 200 / 403 区分。
    """

    key: str  # zone_read / dns_edit / tunnel_edit
    label: str  # 展示名，如 "Zone:Read"
    purpose: str  # 该权限在本程序里用于什么
    ok: bool = False
    detail: str = ""  # 失败原因（已脱敏）


@dataclass
class TokenCheckResult:
    """Token 检测汇总。"""

    token_valid: bool = False
    token_status: str = ""  # /user/tokens/verify 返回的 status，如 active
    token_id: str = ""
    error: str = ""
    checks: list[ScopeCheck] = field(default_factory=list)
    zone_count: int = 0
    account_count: int = 0

    @property
    def all_ok(self) -> bool:
        return self.token_valid and all(c.ok for c in self.checks)

    @property
    def missing(self) -> list[ScopeCheck]:
        return [c for c in self.checks if not c.ok]

