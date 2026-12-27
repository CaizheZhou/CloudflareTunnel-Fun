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
                    account = item.get("account")
                    zones.append(
                        ZoneInfo(
                            id=str(item["id"]),
                            name=str(item.get("name", "")).lower(),
                            status=str(item.get("status", "active")),
                            account_id=str(account.get("id", "")) if isinstance(account, dict) else "",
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

    # ---------- Token 检测 ----------
    def verify_token(
        self, token: str, *, cancel: threading.Event | None = None
    ) -> tuple[bool, str, str]:
        """校验 Token 是否有效，返回 (是否有效, status, token_id)。

        /user/tokens/verify 不需要任何权限即可调用，它只回答「Token 是否还活着」，
        不会告诉你它能做什么——权限必须另行实测（见 probe_capability）。
        这里不走 _request：_request 把 401/403 包装成权限提示，而此处 401
        本身就是「Token 无效」这个结论。
        """
        if cancel is not None and cancel.is_set():
            raise CloudflareApiError("操作已取消")
        masker.register(token)
        try:
            response = self.session.get(
                BASE_URL + "/user/tokens/verify",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
            )
        except requests.exceptions.Timeout as exc:
            raise CloudflareApiError("网络超时，无法校验 Token，请稍后重试") from exc
        except requests.exceptions.RequestException as exc:
            raise CloudflareApiError(f"网络请求失败：{masker.mask(str(exc))}") from exc

        try:
            body = response.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        if response.status_code == 200 and body.get("success"):
            result = body.get("result") if isinstance(body.get("result"), dict) else {}
            return True, str(result.get("status", "")), str(result.get("id", ""))
        messages = [
            str(e.get("message", "")) for e in body.get("errors", []) if isinstance(e, dict)
        ]
        detail = "；".join(m for m in messages if m) or f"HTTP {response.status_code}"
        raise CloudflareApiError(f"Token 无效或已失效：{detail}", response.status_code)

    def probe_capability(
        self,
        token: str,
        path: str,
        *,
        cancel: threading.Event | None = None,
    ) -> tuple[bool, int, str]:
        """对某个只读端点发一次请求，用状态码判断权限是否具备。

        返回 (是否具备权限, 状态码, 失败说明)。403 = 权限不足；其它非 2xx
        归为「暂时无法确认」，也算不具备——避免把限流/网络抖动误报成有权限。
        """
        if cancel is not None and cancel.is_set():
            raise CloudflareApiError("操作已取消")
        masker.register(token)
        try:
            response = self.session.get(
                BASE_URL + path,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
            )
        except requests.exceptions.Timeout:
            return False, 0, "请求超时，无法确认权限"
        except requests.exceptions.RequestException as exc:
            return False, 0, f"网络错误：{masker.mask(str(exc))}"

        if 200 <= response.status_code < 300:
            return True, response.status_code, ""
        try:
            body = response.json()
        except ValueError:
            body = {}
        codes = [
            str(e.get("code", "")) for e in (body.get("errors", []) or []) if isinstance(e, dict)
        ]
        if response.status_code == 403:
            joined = "/".join(c for c in codes if c)
            return False, 403, "权限不足" + (f"（code {joined}）" if joined else "")
        if response.status_code == 429:
            return False, 429, "触发限流，请稍后重试"
        return False, response.status_code, f"暂时无法确认（HTTP {response.status_code}）"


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
