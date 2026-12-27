"""字段白名单校验与通用错误（零 UI 依赖，FR-07 / FR-13 / A-01~A-03）。"""

from __future__ import annotations

import ipaddress
import re

_TUNNEL_NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_HOST_RE = re.compile(
    r"^(?:(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)\.)*[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?::([0-9]{1,5}))?$",
    re.IGNORECASE,
)
_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_TRYCLOUDFLARE_RE = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")


class ValidationError(ValueError):
    """字段级校验失败。"""


def validate_port(value: object, *, default: int | None = None) -> int:
    raw = "" if value is None else str(value).strip()
    if not raw and default is not None:
        return default
    if not raw or not raw.isdigit():
        raise ValidationError("本地端口必须是 1–65535 的整数")
    port = int(raw)
    if not 1 <= port <= 65535:
        raise ValidationError("本地端口必须在 1–65535 之间")
    return port


def validate_host_header(value: object) -> str:
    """可选 HTTP Host 头：合法主机名（可带 :端口），禁止空白/控制字符/换行注入。"""
    raw = "" if value is None else str(value).strip()
    if not raw:
        return ""
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        raise ValidationError("Host 请求头不能包含空白、控制字符或换行")
    try:
        candidate = raw.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ValidationError("Host 请求头不是合法主机名") from exc
    match = _HOST_RE.fullmatch(candidate)
    if not match:
        raise ValidationError("Host 请求头格式非法，示例：localhost:8088 或 dev.example.com")
    if match.group(1) is not None:
        port = int(match.group(1))
        if not 1 <= port <= 65535:
            raise ValidationError("Host 请求头中的端口号必须在 1–65535 之间")
    return raw


def validate_tunnel_name(value: object) -> str:
    raw = "" if value is None else str(value).strip()
    if not raw:
        raise ValidationError("隧道名不能为空")
    if len(raw) > 63 or not _TUNNEL_NAME_RE.fullmatch(raw):
        raise ValidationError("隧道名仅允许小写字母、数字和连字符，且不能以连字符开头或结尾")
    return raw


def validate_fqdn(value: object) -> str:
    """合法 FQDN：不含协议、路径、空格，至少两级标签。"""
    raw = "" if value is None else str(value).strip()
    if not raw:
        raise ValidationError("完整域名不能为空")
    if any(ch.isspace() or ord(ch) < 0x20 for ch in raw):
        raise ValidationError("完整域名不能包含空白或控制字符")
    if "://" in raw or "/" in raw or "?" in raw or "#" in raw or "@" in raw:
        raise ValidationError("完整域名不能包含协议前缀、路径或用户部件")
    if raw.startswith(".") or raw.endswith("."):
        raise ValidationError("完整域名格式非法")
    try:
        ascii_domain = raw.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ValidationError("完整域名格式非法") from exc
    labels = ascii_domain.split(".")
    if len(labels) < 2 or any(not _LABEL_RE.fullmatch(label) for label in labels):
        raise ValidationError("完整域名格式非法，示例：dev.example.com")
    # 纯 IPv4 不是 FQDN
    try:
        ipaddress.IPv4Address(ascii_domain)
    except ValueError:
        pass
    else:
        raise ValidationError("完整域名不能是 IP 地址")
    return raw.rstrip(".").lower()


def validate_token(value: object) -> str:
    raw = "" if value is None else str(value).strip()
    if not raw:
        raise ValidationError("API Token 不能为空")
    if any(ch.isspace() or ord(ch) < 0x20 for ch in raw):
        raise ValidationError("API Token 不能包含空白或控制字符")
    return raw


def extract_uuid(text: str) -> str:
    match = _UUID_RE.search(text or "")
    if not match:
        raise ValidationError("未能从 cloudflared 输出中解析隧道 UUID")
    return match.group(0).lower()


def extract_quick_url(text: str) -> str | None:
    match = _TRYCLOUDFLARE_RE.search(text or "")
    return match.group(0) if match else None


def longest_zone_match(domain: str, zones: list[str]) -> str:
    """按最长后缀匹配托管 Zone（A-02）。"""
    normalized = domain.rstrip(".").lower()
    candidates = [
        z.rstrip(".").lower()
        for z in zones
        if z and normalized == z.rstrip(".").lower() or normalized.endswith("." + z.rstrip(".").lower())
    ]
    if not candidates:
        return ""
    return max(candidates, key=len)
