"""统一日志/异常脱敏出口（FR-11 / FR-23 / 《安全与密钥规范》4.2 必须）。"""

from __future__ import annotations

import re

_BEARER_RE = re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9_\-.]+")
_AUTH_HEADER_RE = re.compile(r"(?i)(Authorization\s*[:=]\s*)[^\r\n]+")
_PEM_RE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----")
_CERT_RE = re.compile(r"-----BEGIN CERTIFICATE-----[\s\S]*?-----END CERTIFICATE-----")
_MASK = "***REDACTED***"


class SecretMasker:
    """持有当前会话中的敏感值并按统一规则脱敏。"""

    def __init__(self) -> None:
        self._secrets: set[str] = set()

    def register(self, secret: str | None) -> None:
        if secret:
            cleaned = secret.strip()
            if len(cleaned) >= 6:
                self._secrets.add(cleaned)

    def clear(self) -> None:
        self._secrets.clear()

    def mask(self, text: object) -> str:
        result = "" if text is None else str(text)
        result = _PEM_RE.sub(_MASK, result)
        result = _CERT_RE.sub(_MASK, result)
        result = _BEARER_RE.sub(r"\g<1>" + _MASK, result)
        result = _AUTH_HEADER_RE.sub(r"\g<1>" + _MASK, result)
        for secret in sorted(self._secrets, key=len, reverse=True):
            if secret in result:
                result = result.replace(secret, _MASK)
        # 兜底：疑似 API Token / PEM 内容片段（长度 >= 40 的连续 base64url 串）
        result = re.sub(r"(?i)(token[\"'\s:=]+)([A-Za-z0-9_\-]{40,})", r"\g<1>" + _MASK, result)
        return result


masker = SecretMasker()
