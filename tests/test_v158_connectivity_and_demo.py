"""启动连通性检测 + 本地测试服务一键入口（v1.5.8）。

用户两条要求：

1. 「我要的本地测试 Web 服务呢？就是在本地启动一个 web 网页，然后可以供
   用户测试 cloudflare 穿透。」
   —— 服务早就存在（DemoServer），但入口在「快速隧道」页里，而且要按顺序
   点三个按钮（启动 → 填入端口 → 本机打开）。现在加「一键启动并填入端口」。

2. 「再加一个连通性测试，打开软件需要先进行的，测试能否连接到 cloudflare
   服务之类的」。
   —— 新增 ConnectivityService：DNS / Cloudflare 服务 / 隧道边缘节点 /
   更新通道，四项并发；启动时跑，只在失败时弹窗。
"""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# 测试里绝不真跑通道预热（会把整套测试从 30s 拖到超时）
os.environ.setdefault("CFTUNFUN_NO_WARMUP", "1")


class TestConnectivityService(unittest.TestCase):
    def _svc(self):
        from cftunfun.services.connectivity_service import run_connectivity_check

        return run_connectivity_check

    def test_returns_all_four_items(self):
        """四项必须都返回，一项失败不能掩盖其它项的真实状态。"""
        from cftunfun.services import connectivity_service as cs

        with mock.patch.object(cs, "_check_dns", lambda: cs.CheckItem("dns", "域名解析", "ok", "ok")), \
             mock.patch.object(cs, "_check_api", lambda: cs.CheckItem("api", "Cloudflare 服务", "ok", "ok")), \
             mock.patch.object(cs, "_check_edge", lambda: cs.CheckItem("edge", "隧道边缘节点", "fail", "443 不通")), \
             mock.patch.object(cs, "_check_github", lambda: cs.CheckItem("github", "更新通道", "ok", "镜像")):
            result = cs.run_connectivity_check()

        keys = [i.key for i in result.items]
        self.assertEqual(keys, ["dns", "api", "edge", "github"])
        self.assertFalse(result.all_ok)
        self.assertTrue(result.any_fail)
        self.assertEqual([i.key for i in result.failed], ["edge"])

    def test_item_exception_isolated(self):
        """单项抛异常不能中断整次检测——用户最需要知道哪项挂了。"""
        from cftunfun.services import connectivity_service as cs

        def boom():
            raise RuntimeError("模拟检测崩溃")

        with mock.patch.object(cs, "_check_dns", boom), \
             mock.patch.object(cs, "_check_api", lambda: cs.CheckItem("api", "Cloudflare 服务", "ok", "ok")), \
             mock.patch.object(cs, "_check_edge", lambda: cs.CheckItem("edge", "隧道边缘节点", "ok", "ok")), \
             mock.patch.object(cs, "_check_github", lambda: cs.CheckItem("github", "更新通道", "ok", "ok")):
            result = cs.run_connectivity_check()

        dns = next(i for i in result.items if i.key == "dns")
        self.assertEqual(dns.status, "fail")
        self.assertIn("检测异常", dns.detail)
        # 其它三项仍然正常
        self.assertEqual(len([i for i in result.items if i.status == "ok"]), 3)

    def test_summary_mentions_failed_items(self):
        from cftunfun.services.connectivity_service import (
            CheckItem,
            ConnectivityResult,
        )

        result = ConnectivityResult(
            items=[
                CheckItem("dns", "域名解析", "ok", "ok"),
                CheckItem("edge", "隧道边缘节点", "fail", "443 不通"),
            ]
        )
        self.assertIn("隧道边缘节点", result.summary())
        self.assertIn("失败", result.summary())

    def test_dns_detects_hijack(self):
        """解析到 127.x 说明被劫持，不能当成正常。"""
        from cftunfun.services import connectivity_service as cs

        with mock.patch("socket.gethostbyname", return_value="127.0.0.1"):
            item = cs._check_dns()
        self.assertEqual(item.status, "fail")
        self.assertIn("劫持", item.detail)

    def test_dns_ok_when_resolves_public_ip(self):
        from cftunfun.services import connectivity_service as cs

        with mock.patch("socket.gethostbyname", return_value="104.16.230.132"):
            item = cs._check_dns()
        self.assertEqual(item.status, "ok")

    def test_api_uses_unauth_trace_endpoint(self):
        """探针必须用无需鉴权的地址：/tokens/verify 不带 token 会回 400，
        用它判断连通性会把「没填 token」误报成「连不上」。"""
        from cftunfun.services import connectivity_service as cs

        self.assertIn("cdn-cgi/trace", cs.TRACE_URL)

    def test_edge_uses_real_tunnel_domains(self):
        """argotunnel.com 裸域没有解析记录，必须用 regionN.v2 子域。"""
        from cftunfun.services import connectivity_service as cs

        for host in cs.EDGE_HOSTS:
            self.assertIn(".v2.argotunnel.com", host)


class TestConnectivityWiring(unittest.TestCase):
    """服务挂载与启动流程接入。"""

    def test_service_on_bundle(self):
        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.services.context import AppContext

        root = Path(tempfile.mkdtemp())
        ctx = AppContext(PlatformPaths(root))
        try:
            self.assertTrue(hasattr(ctx.services, "connectivity"))
        finally:
            ctx.shutdown()
            shutil.rmtree(root, ignore_errors=True)

    def test_startup_setting_defaults_on(self):
        from cftunfun.core.app_settings import DEFAULTS

        self.assertIs(DEFAULTS.get("check_connectivity_on_startup"), True)

    def test_startup_check_honours_switch_and_test_env(self):
        """启动检测必须能被关掉，且在测试环境（CFTUNFUN_NO_WARMUP）跳过。

        后者是硬性要求：构造 MainWindow 的用例会触发 QTimer → 真的跑网络
        检测并 exec() 一个模态框，整个测试进程卡死在 exec() 上。
        """
        import inspect

        from cftunfun.ui import main_window

        src = inspect.getsource(main_window.MainWindow._startup_connectivity)
        self.assertIn("CFTUNFUN_NO_WARMUP", src)
        self.assertIn("check_connectivity_on_startup", src)

    def test_main_window_startup_is_delayed(self):
        """连通性检测不能 0ms 就触发，否则测试的 processEvents 会踩进去。"""
        import inspect

        from cftunfun.ui import main_window

        src = inspect.getsource(main_window.MainWindow._startup_detect)
        self.assertIn("_startup_connectivity", src)
        # 延迟值必须大于 0
        self.assertRegex(src, r"singleShot\(\s*[1-9]\d*,\s*self\._startup_connectivity")


class TestConnectivityDialogLayout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_layout_ok(self):
        from PySide6.QtWidgets import QWidget

        from cftunfun.services.connectivity_service import CheckItem, ConnectivityResult
        from cftunfun.ui.common import DANGER, SUCCESS, WARNING
        from cftunfun.ui.dialogs import build_connectivity_box

        host = QWidget()
        host.resize(1180, 860)
        host.show()
        result = ConnectivityResult(
            items=[
                CheckItem("dns", "域名解析", "ok", "3 个域名解析正常", 0.01),
                CheckItem("edge", "隧道边缘节点", "fail", "无法连接 443 端口", 6.0),
            ],
            elapsed=6.2,
        )
        box, _c = build_connectivity_box(host, result, DANGER, WARNING, SUCCESS)
        box.show()
        for _ in range(12):
            self.app.processEvents()

        w, bg = box.widget, box.buttonGroup
        self.assertGreaterEqual(w.height() - (bg.y() + bg.height()), 16, "按钮被裁")
        left = bg.x()
        right = w.width() - (bg.x() + bg.width())
        self.assertLessEqual(abs(left - right), 1, "左右不对称")
        box.close()
        box.deleteLater()


class TestDemoQuickStart(unittest.TestCase):
    """本地测试服务：一键把三步串起来。"""

    def test_quick_button_exists(self):
        import inspect

        from cftunfun.ui.tabs import quick_tunnel_tab

        src = inspect.getsource(quick_tunnel_tab.QuickTunnelTab)
        self.assertIn("demo_quick_btn", src)
        self.assertIn("_demo_quick_start", src)
        self.assertIn("一键启动并填入端口", src)

    def test_quick_start_fills_port_and_opens(self):
        """一键流程：启动服务 → 填端口 → 打开浏览器，三步都发生。"""
        import inspect

        from cftunfun.ui.tabs import quick_tunnel_tab

        src = inspect.getsource(quick_tunnel_tab.QuickTunnelTab._demo_quick_start)
        self.assertIn("_demo_start()", src)
        self.assertIn("port_edit.setText", src)
        self.assertIn("_demo_open_local()", src)

    def test_quick_start_idempotent(self):
        """服务已在跑时不重复启动，只补后两步。"""
        import inspect

        from cftunfun.ui.tabs import quick_tunnel_tab

        src = inspect.getsource(quick_tunnel_tab.QuickTunnelTab._demo_quick_start)
        self.assertIn("if not self.ctx.services.demo.running", src)

    def test_demo_server_serves_page(self):
        """真启动一次本地服务，确认能返回页面并记录命中。"""
        import urllib.request

        from cftunfun.services.demo_server import DemoServer

        srv = DemoServer()
        info = srv.start(port=0)
        try:
            self.assertTrue(srv.running)
            self.assertGreater(srv.port, 0)
            with urllib.request.urlopen(info.url, timeout=5) as response:
                body = response.read()
            self.assertEqual(response.status, 200)
            self.assertGreater(len(body), 500)
            # 会话校验码必须出现在页面里：这是判断穿透成功的凭据
            self.assertIn(info.token.encode(), body)
            hits = srv.state.snapshot()
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0].method, "GET")
        finally:
            srv.stop()
        self.assertFalse(srv.running)


if __name__ == "__main__":
    unittest.main()
