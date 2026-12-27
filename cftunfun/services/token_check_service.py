"""API Token 权限检测（FR-12 增强）。

## 为什么只能实测

Cloudflare 有两个端点，但只有一个能用：

| 端点 | 作用 | 能否判断权限 |
| --- | --- | --- |
| `GET /user/tokens/verify` | 校验 Token 是否有效、未过期、未吊销 | 否，且不需要任何权限 |
| `GET /user/tokens` | 读取 Token 声明的 policies（权限组） | 需要 `User API Tokens:Read`，普通 Token 拿不到（实测 403 code 9109） |

所以本程序按本程序实际会调用的端点逐个实测：

| 权限 | 实测端点 | 用途 |
| --- | --- | --- |
| Zone:Read | `GET /zones` | 域名识别（命名隧道 / 隧道管理） |
| DNS:Edit | `GET /zones/<id>/dns_records` | 创建与删除代理 CNAME |
| Cloudflare Tunnel:Edit | `GET /accounts/<id>/cfd_tunnel` | 创建命名隧道 |

账号 ID 从 `/zones` 响应的 `account.id` 取——`/accounts` 需要 Account:Read，
而多数用户配 Token 时不会勾它，直接查 `/accounts` 会把「没勾 Account:Read」
误报成「没有隧道权限」。

只读探测无法证明写权限（DNS:Edit 的 Edit 部分），这一点在界面上明说。
"""

from __future__ import annotations

import threading

from ..core.models import ScopeCheck, TokenCheckResult, ZoneInfo
from ..infra.cloudflare_api import CloudflareApi, CloudflareApiError
from .context import AppContext

# 创建 Token 时该勾选的权限，与上面的实测项一一对应
REQUIRED_SCOPES = ("Zone:Read", "DNS:Edit", "Cloudflare Tunnel:Edit")

TOKEN_CREATE_URL = "https://dash.cloudflare.com/profile/api-tokens"


class TokenCheckService:
    def __init__(self, ctx: AppContext) -> None:
        self.ctx = ctx
        self.api: CloudflareApi = ctx.api

    def check(self, raw_token: str, cancel: threading.Event | None = None) -> TokenCheckResult:
        """检测 Token 有效性与三项权限。任何一项失败都写进结果，不抛异常。

        网络/有效性层面的硬失败（Token 无效、超时）会抛 CloudflareApiError，
        由调用方展示；单项权限不足属于正常结论，记录在 checks 里。
        """
        from ..core.secret_masker import masker
        from ..core.validators import validate_token

        token = validate_token(raw_token)
        masker.register(token)
        cancel = cancel or self.ctx.global_cancel
        result = TokenCheckResult()

        valid, status, token_id = self.api.verify_token(token, cancel=cancel)
        result.token_valid = valid
        result.token_status = status
        result.token_id = token_id
        self.ctx.log_bus.ok(f"Token 有效（status={status or '未知'}）")

        checks = [
            ScopeCheck(
                key="zone_read",
                label="Zone:Read",
                purpose="域名识别：列出账号下的 Zone 以匹配域名归属",
            ),
            ScopeCheck(
                key="dns_edit",
                label="DNS:Edit",
                purpose="代理 CNAME：创建 / 删除 <UUID>.cfargotunnel.com 解析",
            ),
            ScopeCheck(
                key="tunnel_edit",
                label="Cloudflare Tunnel:Edit",
                purpose="命名隧道：创建与管理 cloudflared 隧道",
            ),
        ]
        result.checks = checks

        # ---- Zone:Read ----
        zones: list[ZoneInfo] = []
        try:
            zones = self.api.list_zones(token, cancel=cancel)
            checks[0].ok = True
            result.zone_count = len(zones)
        except CloudflareApiError as exc:
            checks[0].ok = False
            checks[0].detail = masker.mask(str(exc))

        if not checks[0].ok:
            # 拿不到 Zone 列表，后续两项无从探测；如实说明原因，不伪装成「没权限」
            blocked = "缺少 Zone:Read 或没有可访问的域名，无法继续探测"
            for item in checks[1:]:
                item.ok = False
                item.detail = blocked
            result.account_count = 0
            self.ctx.log_bus.warn("Token 检测：Zone:Read 未通过，跳过后续权限探测")
            return result

        # ---- DNS:Edit ----
        if zones:
            zone = zones[0]
            ok, code, detail = self.api.probe_capability(
                token, f"/zones/{zone.id}/dns_records?per_page=1", cancel=cancel
            )
            checks[1].ok = ok
            checks[1].detail = detail if not ok else f"已用 {zone.name} 验证"
        else:
            checks[1].ok = False
            checks[1].detail = "账号下没有可用 Zone，无法探测"

        # ---- Cloudflare Tunnel:Edit ----
        account_ids = sorted({z.account_id for z in zones if z.account_id})
        result.account_count = len(account_ids)
        if account_ids:
            ok, code, detail = self.api.probe_capability(
                token,
                f"/accounts/{account_ids[0]}/cfd_tunnel?per_page=1",
                cancel=cancel,
            )
            checks[2].ok = ok
            checks[2].detail = detail if not ok else f"已用账号 {account_ids[0][:8]}… 验证"
        else:
            checks[2].ok = False
            checks[2].detail = "未能从 Zone 信息中取得账号 ID，无法探测"

        missing = [c.label for c in checks if not c.ok]
        if missing:
            self.ctx.log_bus.warn("Token 检测：缺少 " + "、".join(missing))
        else:
            self.ctx.log_bus.ok("Token 检测：三项权限全部具备")
        return result


def required_scope_lines() -> list[tuple[str, str]]:
    """创建 Token 页面上的勾选清单：(权限名, 为什么要它)。"""
    return [
        ("Zone · Read", "识别域名归属哪个 Zone"),
        ("Zone · DNS · Edit", "创建与删除代理 CNAME 解析"),
        ("Account · Cloudflare Tunnel · Edit", "创建与管理命名隧道"),
    ]
