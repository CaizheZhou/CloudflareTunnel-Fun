"""Cloudflare REST API v4：强制 HTTPS + 默认证书校验 + 错误归一化（4.5 / 7.8）。"""

from __future__ import annotations

import threading
import time
from typing import Any

import requests

from ..core.log_bus import LogBus
from ..core.models import DnsRecord, ZoneInfo
from ..core.secret_masker import masker

BASE_URL = "https://api.cloudflare.com/client/v4"
CONNECT_TIMEOUT = 5.0
READ_TIMEOUT = 15.0
REQUIRED_SCOPES = "Zone:Read、DNS:Edit、Cloudflare Tunnel:Edit"


class CloudflareApiError(RuntimeError):
    def __init__(self, message: str, status: int = 0, codes: list[str] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.codes = codes or []


class CloudflareApi:
    def __init__(self, log_bus: LogBus, session: requests.Session | None = None) -> None:
        self.log_bus = log_bus
        self.session = session or requests.Session()
        # 不设置 verify=False，不注册 ServerCertificateCustomValidationCallback

    def _request(
        self,
        method: str,
        path: str,
        token: str,
        *,
        params: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
        cancel: threading.Event | None = None,
    ) -> dict[str, Any]:
        if cancel is not None and cancel.is_set():
            raise CloudflareApiError("操作已取消")
        masker.register(token)
        url = BASE_URL + path
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        try:
            response = self.session.request(
                method,
                url,
                headers=headers,
                params=params,
                json=payload,
                timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
            )
        except requests.exceptions.Timeout as exc:
            self.log_bus.error(f"Cloudflare API 请求超时：{method} {path}（写操作结果未知，请人工核查）")
            raise CloudflareApiError("网络超时，请稍后重试；若已执行写操作请人工核查结果") from exc
        except requests.exceptions.RequestException as exc:
            msg = masker.mask(str(exc))
            self.log_bus.error(f"Cloudflare API 网络错误：{msg}")
            raise CloudflareApiError(f"网络请求失败：{msg}") from exc

        status = response.status_code
        try:
            body = response.json()
        except ValueError:
            body = {}
        errors = body.get("errors", []) if isinstance(body, dict) else []
        error_codes = [str(e.get("code", "")) for e in errors if isinstance(e, dict)]
        error_messages = [str(e.get("message", "")) for e in errors if isinstance(e, dict)]

        if status == 429:
            retry_after = response.headers.get("Retry-After", "")
            self.log_bus.warn(f"Cloudflare API 限流 429，Retry-After={retry_after}")
            suffix = f"（请 {retry_after} 秒后重试）" if retry_after.isdigit() else "（请稍后重试）"
            raise CloudflareApiError("触发 Cloudflare API 限流" + suffix, status, error_codes)

        if status >= 500:
            raise CloudflareApiError("Cloudflare 服务暂时不可用，请稍后重试（不自动重复写操作）", status, error_codes)

        if not response.ok or (isinstance(body, dict) and body.get("success") is False):
            detail = "；".join(m for m in error_messages if m)
            if status == 401:
                reason = "API Token 无效或缺失，请到「账号与凭据」页重新配置"
            elif status == 403:
                reason = f"权限不足或域名非本账号托管；Token 需具备 {REQUIRED_SCOPES}"
            elif status == 404:
                reason = "Zone 或 DNS 记录不存在"
            else:
                reason = "Cloudflare API 拒绝请求"
            full = f"{reason}" + (f"：{detail}" if detail else "")
            self.log_bus.error(f"Cloudflare API 失败 {status} {method} {path}：{full}")
            raise CloudflareApiError(full, status, error_codes)

        if not isinstance(body, dict):
            raise CloudflareApiError("Cloudflare API 返回格式异常", status)
        return body

    def list_zones(
        self,
        token: str,
        *,
        name: str | None = None,
        cancel: threading.Event | None = None,
    ) -> list[ZoneInfo]:
        params: dict[str, Any] = {"status": "active", "page": 1, "per_page": 50}
        if name:
            params["name"] = name
        zones: list[ZoneInfo] = []
        for page in range(1, 11):
            params["page"] = page
            body = self._request("GET", "/zones", token, params=params, cancel=cancel)
            result = body.get("result", [])
            if not isinstance(result, list):
                break
            for item in result:
                if isinstance(item, dict) and item.get("id"):
                    zones.append(
                        ZoneInfo(
                            id=str(item["id"]),
                            name=str(item.get("name", "")).lower(),
                            status=str(item.get("status", "active")),
                        )
                    )
            info = body.get("result_info", {}) if isinstance(body.get("result_info"), dict) else {}
            total_pages = int(info.get("total_pages", 1) or 1)
            if page >= total_pages or not result:
                break
            time.sleep(0.05)
        return zones

    def list_dns_records(
        self,
        token: str,
        zone_id: str,
        domain: str,
        *,
        record_type: str = "CNAME",
        cancel: threading.Event | None = None,
    ) -> list[DnsRecord]:
        body = self._request(
            "GET",
            f"/zones/{zone_id}/dns_records",
            token,
            params={"type": record_type, "name": domain, "per_page": 100},
            cancel=cancel,
        )
        result = body.get("result", [])
        records: list[DnsRecord] = []
        if isinstance(result, list):
            for item in result:
                if isinstance(item, dict) and item.get("id"):
                    records.append(
                        DnsRecord(
                            id=str(item["id"]),
                            type=str(item.get("type", "")).upper(),
                            name=str(item.get("name", "")).rstrip(".").lower(),
                            content=str(item.get("content", "")).rstrip(".").lower(),
                            proxied=bool(item.get("proxied", False)),
                        )
                    )
        return records

    def create_proxied_cname(
        self,
        token: str,
        zone_id: str,
        domain: str,
        content: str,
        *,
        cancel: threading.Event | None = None,
    ) -> DnsRecord:
        body = self._request(
            "POST",
            f"/zones/{zone_id}/dns_records",
            token,
            payload={"type": "CNAME", "name": domain, "content": content, "proxied": True},
            cancel=cancel,
        )
        item = body.get("result", {}) if isinstance(body.get("result"), dict) else {}
        return DnsRecord(
            id=str(item.get("id", "")),
            type=str(item.get("type", "CNAME")),
            name=str(item.get("name", domain)),
            content=str(item.get("content", content)),
            proxied=bool(item.get("proxied", True)),
        )

    def delete_dns_record(
        self,
        token: str,
        zone_id: str,
        record_id: str,
        *,
        cancel: threading.Event | None = None,
    ) -> None:
        self._request("DELETE", f"/zones/{zone_id}/dns_records/{record_id}", token, cancel=cancel)


def exact_cname_matches(records: list[DnsRecord], domain: str, uuid: str) -> list[DnsRecord]:
    """严格精确匹配：type == CNAME、name == domain、content == <UUID>.cfargotunnel.com（FR-20）。"""
    target = f"{uuid.lower()}.cfargotunnel.com"
    norm_domain = domain.rstrip(".").lower()
    return [
        r
        for r in records
        if r.type == "CNAME"
        and r.name.rstrip(".").lower() == norm_domain
        and r.content.rstrip(".").lower() == target
    ]
