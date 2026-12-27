"""CLI 授权与 API Token 双凭据管理（FR-10 ~ FR-12）。"""

from __future__ import annotations

import threading

from ..core.config_store import ConfigCorruptedError
from ..core.secret_masker import masker
from ..core.validators import validate_token
from .context import AppContext


class AuthService:
    def __init__(self, ctx: AppContext) -> None:
        self.ctx = ctx

    @property
    def authorized(self) -> bool:
        return self.ctx.paths.cert_path.is_file()

    @property
    def token_configured(self) -> bool:
        try:
            return bool(self.ctx.config.api_token)
        except ConfigCorruptedError:
            return False

    def login(self, cancel: threading.Event | None = None) -> bool:
        binary = self.ctx.require_binary()
        token = cancel or self.ctx.global_cancel
        result = self.ctx.cli.login(binary, cancel=token)
        if result.cancelled:
            raise RuntimeError("授权已取消")
        if result.timed_out:
            raise RuntimeError("授权等待超时，请重新执行并完成浏览器授权")
        self.ctx.log_bus.info(result.text or "cloudflared tunnel login 已结束")
        if not self.authorized:
            raise RuntimeError("授权未完成：未检测到 ~/.cloudflared/cert.pem，请确认已在浏览器中完成授权")
        self.ctx.log_bus.ok("已检测到 cert.pem，CLI 授权状态：已授权")
        return True

    def save_token(self, raw_token: str) -> None:
        token = validate_token(raw_token)
        masker.register(token)
        self.ctx.config.set_api_token(token)
        self.ctx.log_bus.ok("API Token 已保存（不回显明文）")

    def clear_token(self) -> None:
        self.ctx.config.clear_api_token()
        self.ctx.log_bus.info("已清除本地 API Token")
