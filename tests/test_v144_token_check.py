"""API Token 权限检测与创建引导回归测试（v1.4.4）。

用户需求：
  1. 账号页填 Token 处加一个按钮，一键跳转到创建页面并显示说明；
  2. 检测填写的 Token 权限是否齐全。

第 2 点的关键设计约束（实测得出，见 token_check_service 模块注释）：
Cloudflare 的 /user/tokens 需要 User API Tokens:Read 才能读到 Token 声明的
policies，普通 Token 拿不到（实测 403 code 9109）。所以权限只能按端点实测，
且账号 ID 必须从 /zones 响应的 account.id 取，不能用 /accounts
（多数用户不勾 Account:Read，那会把「没勾 Account:Read」误报成「没有隧道权限」）。
"""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from cftunfun.core.models import ScopeCheck, TokenCheckResult, ZoneInfo


class _FakeApi:
    """/zones 与两个探测端点的可控替身。"""

    def __init__(self, *, zones=None, zone_ok=True, dns_ok=True, tunnel_ok=True, tunnel_code=403):
        self._zones = zones if zones is not None else [ZoneInfo("z1", "example.com", "active", "acct1")]
        self._zone_ok = zone_ok
        self._dns_ok = dns_ok
        self._tunnel_ok = tunnel_ok
        self._tunnel_code = tunnel_code
        self.probed: list[str] = []

    def verify_token(self, token, *, cancel=None):
        return True, "active", "tokid123"

    def list_zones(self, token, *, name=None, cancel=None):
        from cftunfun.infra.cloudflare_api import CloudflareApiError

        if not self._zone_ok:
            raise CloudflareApiError("权限不足（code 9109）", 403)
        return self._zones

    def probe_capability(self, token, path, *, cancel=None):
        self.probed.append(path)
        if "/dns_records" in path:
            return (True, 200, "") if self._dns_ok else (False, 403, "权限不足（code 9109）")
        if self._tunnel_ok:
            return True, 200, ""
        # 与真实实现一致：429 报限流，其余 403 报权限不足
        if self._tunnel_code == 429:
            return False, 429, "触发限流，请稍后重试"
        return False, self._tunnel_code, "权限不足（code 10000）"


def _service(api: _FakeApi):
    from cftunfun.services.token_check_service import TokenCheckService

    ctx = mock.Mock()
    ctx.global_cancel = mock.Mock()
    ctx.api = api
    ctx.log_bus = mock.Mock()
    return TokenCheckService(ctx)


class TestAllScopesPresent(unittest.TestCase):
    def test_all_ok(self):
        api = _FakeApi()
        result = _service(api).check("tok-abcdef123456")
        self.assertTrue(result.token_valid)
        self.assertTrue(result.all_ok)
        self.assertEqual(result.missing, [])
        self.assertEqual([c.label for c in result.checks], ["Zone:Read", "DNS:Edit", "Cloudflare Tunnel:Edit"])
        self.assertEqual(result.zone_count, 1)

    def test_tunnel_probed_with_account_id_from_zone(self):
        """/accounts 需要 Account:Read；账号 ID 必须取自 /zones 的 account.id。"""
        api = _FakeApi()
        _service(api).check("tok-abcdef123456")
        tunnel_paths = [p for p in api.probed if "cfd_tunnel" in p]
        self.assertEqual(len(tunnel_paths), 1)
        self.assertIn("/accounts/acct1/cfd_tunnel", tunnel_paths[0])


class TestMissingScopes(unittest.TestCase):
    def test_tunnel_scope_missing(self):
        api = _FakeApi(tunnel_ok=False)
        result = _service(api).check("tok-abcdef123456")
        self.assertFalse(result.all_ok)
        self.assertEqual([c.label for c in result.missing], ["Cloudflare Tunnel:Edit"])
        self.assertIn("权限不足", result.missing[0].detail)

    def test_dns_scope_missing(self):
        api = _FakeApi(dns_ok=False)
        result = _service(api).check("tok-abcdef123456")
        self.assertEqual([c.label for c in result.missing], ["DNS:Edit"])

    def test_zone_denied_skips_remaining_probes(self):
        """拿不到 Zone 列表时不能继续探测——否则会把「没域名」当成「没隧道权限」。"""
        api = _FakeApi(zone_ok=False)
        result = _service(api).check("tok-abcdef123456")
        self.assertEqual(api.probed, [])
        self.assertEqual(len(result.missing), 3)
        for item in result.checks[1:]:
            self.assertIn("无法继续探测", item.detail)

    def test_no_zone_marks_dns_and_tunnel_unverified(self):
        api = _FakeApi(zones=[])
        result = _service(api).check("tok-abcdef123456")
        self.assertTrue(result.checks[0].ok)
        self.assertFalse(result.checks[1].ok)
        self.assertFalse(result.checks[2].ok)
        self.assertEqual(api.probed, [])

    def test_rate_limit_is_not_success(self):
        """429 不能被当成「有权限」，否则用户会以为配置好了。"""
        api = _FakeApi(tunnel_ok=False, tunnel_code=429)
        result = _service(api).check("tok-abcdef123456")
        self.assertFalse(result.checks[2].ok)
        self.assertIn("限流", result.checks[2].detail)


class TestInvalidToken(unittest.TestCase):
    def test_invalid_token_raises(self):
        from cftunfun.infra.cloudflare_api import CloudflareApiError

        api = _FakeApi()

        def boom(token, *, cancel=None):
            raise CloudflareApiError("Token 无效或已失效：Invalid API Token", 401)

        api.verify_token = boom
        with self.assertRaises(CloudflareApiError):
            _service(api).check("tok-abcdef123456")

    def test_empty_token_rejected(self):
        from cftunfun.core.validators import ValidationError

        with self.assertRaises(ValidationError):
            _service(_FakeApi()).check("   ")


class TestProbeCapabilityStatusCode(unittest.TestCase):
    """probe_capability 的状态码判定：只有 2xx 算具备。"""

    def _api(self, status: int, payload: dict | None = None):
        from cftunfun.infra.cloudflare_api import CloudflareApi

        api = CloudflareApi(mock.Mock())
        response = mock.Mock()
        response.status_code = status
        response.json.return_value = payload or {}
        api.session = mock.Mock()
        api.session.get.return_value = response
        return api

    def test_200_is_ok(self):
        ok, code, detail = self._api(200, {"success": True}).probe_capability("tok-abcdef", "/zones")
        self.assertTrue(ok)
        self.assertEqual(code, 200)
        self.assertEqual(detail, "")

    def test_403_reports_code(self):
        api = self._api(403, {"errors": [{"code": 9109, "message": "Unauthorized"}]})
        ok, code, detail = api.probe_capability("tok-abcdef", "/zones")
        self.assertFalse(ok)
        self.assertEqual(code, 403)
        self.assertIn("权限不足", detail)
        self.assertIn("9109", detail)

    def test_429_not_ok(self):
        ok, code, _ = self._api(429).probe_capability("tok-abcdef", "/zones")
        self.assertFalse(ok)
        self.assertEqual(code, 429)

    def test_network_error_not_ok(self):
        import requests

        from cftunfun.infra.cloudflare_api import CloudflareApi

        api = CloudflareApi(mock.Mock())
        api.session = mock.Mock()
        api.session.get.side_effect = requests.exceptions.ConnectionError("boom")
        ok, code, detail = api.probe_capability("tok-abcdef", "/zones")
        self.assertFalse(ok)
        self.assertEqual(code, 0)
        self.assertIn("网络", detail)


class TestVerifyTokenErrors(unittest.TestCase):
    def test_401_reports_invalid_token(self):
        from cftunfun.infra.cloudflare_api import CloudflareApi, CloudflareApiError

        api = CloudflareApi(mock.Mock())
        response = mock.Mock()
        response.status_code = 401
        response.json.return_value = {"success": False, "errors": [{"code": 1000, "message": "Invalid API Token"}]}
        api.session = mock.Mock()
        api.session.get.return_value = response
        with self.assertRaises(CloudflareApiError) as ctx:
            api.verify_token("{{SECRET_8h4nt2fx}}")
        self.assertIn("Token 无效", str(ctx.exception))

    def test_active_token(self):
        from cftunfun.infra.cloudflare_api import CloudflareApi

        api = CloudflareApi(mock.Mock())
        response = mock.Mock()
        response.status_code = 200
        response.json.return_value = {"success": True, "result": {"id": "abc", "status": "active"}}
        api.session = mock.Mock()
        api.session.get.return_value = response
        valid, status, token_id = api.verify_token("{{SECRET_8h4nt2fx}}")
        self.assertTrue(valid)
        self.assertEqual(status, "active")
        self.assertEqual(token_id, "abc")


class TestZoneCarriesAccountId(unittest.TestCase):
    def test_list_zones_reads_account_id(self):
        from cftunfun.infra.cloudflare_api import CloudflareApi

        api = CloudflareApi(mock.Mock())
        response = mock.Mock()
        response.status_code = 200
        response.ok = True
        response.json.return_value = {
            "success": True,
            "result": [
                {"id": "z1", "name": "Example.COM", "status": "active", "account": {"id": "acct9", "name": "A"}}
            ],
            "result_info": {"total_pages": 1},
        }
        api.session = mock.Mock()
        api.session.request.return_value = response
        zones = api.list_zones("tok-abcdef")
        self.assertEqual(len(zones), 1)
        self.assertEqual(zones[0].account_id, "acct9")
        self.assertEqual(zones[0].name, "example.com")


class TestCreateGuide(unittest.TestCase):
    """创建入口：按钮存在、URL 正确、清单与实测项一一对应。"""

    @staticmethod
    def _source() -> str:
        path = Path(__file__).resolve().parent.parent / "cftunfun" / "ui" / "tabs" / "account_tab.py"
        return path.read_text(encoding="utf-8")

    def test_create_button_wired(self):
        source = self._source()
        self.assertIn('PushButton(FluentIcon.LINK, "创建 Token"', source)
        self.assertIn("_show_create_guide", source)

    def test_guide_opens_dashboard_url(self):
        from cftunfun.services.token_check_service import TOKEN_CREATE_URL

        self.assertEqual(TOKEN_CREATE_URL, "https://dash.cloudflare.com/profile/api-tokens")
        self.assertIn("QDesktopServices.openUrl(QUrl(TOKEN_CREATE_URL))", self._source())

    def test_scope_list_matches_three_probes(self):
        from cftunfun.services.token_check_service import REQUIRED_SCOPES, required_scope_lines

        lines = required_scope_lines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(len(REQUIRED_SCOPES), 3)
        # 展示名里必须能认出三项权限
        joined = " ".join(scope for scope, _why in lines)
        self.assertIn("Zone · Read", joined)
        self.assertIn("DNS · Edit", joined)
        self.assertIn("Cloudflare Tunnel · Edit", joined)


class TestCheckButtonStates(unittest.TestCase):
    def test_check_button_declared(self):
        source = TestCreateGuide._source()
        self.assertIn('PushButton(FluentIcon.SYNC, "检测权限"', source)
        self.assertIn("self.check_btn.setEnabled(not busy and self._has_token())", source)

    def test_result_applied_to_table(self):
        source = TestCreateGuide._source()
        self.assertIn("def _apply_check_result", source)
        self.assertIn("三项权限全部具备", source)

    def test_button_enablement_is_shared_helper(self):
        """回归：启动检测占用操作锁时按钮被禁用，结束后必须能恢复。

        v1.4.1 的「检查更新」曾因禁用条件写在不同地方、恢复路径漏掉一处而永久卡死。
        这里要求 refresh / _on_state / 输入框变化 三条路径都走同一个判定。
        """
        source = TestCreateGuide._source()
        self.assertIn("def _has_token", source)
        self.assertIn("self.token_edit.textChanged.connect(self._sync_token_buttons)", source)
        self.assertEqual(
            source.count("self.check_btn.setEnabled("),
            3,
            "refresh / _on_state / _sync_token_buttons 三处都必须重算按钮状态",
        )


class TestCheckButtonRuntime(unittest.TestCase):
    """真跑一次控件，确认按钮随状态与输入内容正确切换。"""

    @classmethod
    def setUpClass(cls):
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _tab(self):
        from PySide6.QtCore import QObject, Signal

        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.services.context import AppContext
        from cftunfun.ui.tabs.account_tab import AccountTab

        class _Sig(QObject):
            credentials_changed = Signal()

        class _Ctrl(QObject):
            stateChanged = Signal(object)

            def run(self, *a, **k):
                return True

        ctx = AppContext(PlatformPaths())
        return AccountTab(ctx, _Ctrl(), _Sig()), ctx

    def test_idle_enables_check_when_token_present(self):
        from cftunfun.core.models import OpState

        tab, ctx = self._tab()
        try:
            tab._on_state(OpState.IDLE)
            expected = tab._has_token()
            self.assertEqual(tab.check_btn.isEnabled(), expected)
        finally:
            ctx.shutdown()

    def test_busy_disables_check(self):
        from cftunfun.core.models import OpState

        tab, ctx = self._tab()
        try:
            tab._on_state(OpState.REFRESHING)
            self.assertFalse(tab.check_btn.isEnabled())
            self.assertEqual(tab.check_btn.text(), "检测中…")
            tab._on_state(OpState.IDLE)
            self.assertEqual(tab.check_btn.text(), "检测权限")
            self.assertEqual(tab.check_btn.isEnabled(), tab._has_token())
        finally:
            ctx.shutdown()

    def test_typing_token_enables_check(self):
        tab, ctx = self._tab()
        try:
            # 用 mock 假装「本地没有已保存的 Token」，绝不触碰真实配置文件
            with mock.patch.object(
                type(ctx.config), "api_token", new_callable=mock.PropertyMock
            ) as prop:
                prop.return_value = ""
                tab.token_edit.setText("")
                tab._sync_token_buttons("")
                self.assertFalse(tab.check_btn.isEnabled(), "无 Token 时不应可检测")
                tab.token_edit.setText("{{SECRET_5mnq7v2k}}")
                self.assertTrue(tab.check_btn.isEnabled(), "粘上 Token 后应可立即检测")
        finally:
            ctx.shutdown()


class TestTokenNotLeaked(unittest.TestCase):
    """检测失败时不能把 Token 明文带进界面或日志。"""

    def test_token_masked_in_detail(self):
        from cftunfun.core.secret_masker import masker

        token = "{{SECRET_7k3nq9vw}}"
        masker.register(token)
        self.assertNotIn(token, masker.mask(f"请求失败：Bearer {token}"))


if __name__ == "__main__":
    unittest.main()
