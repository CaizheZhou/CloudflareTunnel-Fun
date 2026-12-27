"""本地测试 Web 服务与通知位置回归测试（v1.4.3）。

用户报告的三点：
  1. 「能力探测详情」弹窗内容被裁掉（结论段落看不到）；
  2. 提示条（InfoBar）堆在状态框上方，应改到右下角；
  3. 需要一个本地 Web 服务，供用户验证 cloudflare 穿透。

这里覆盖第 2、3 点的可自动化部分；第 1 点靠离屏渲染人工核对。
"""

from __future__ import annotations

import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path


class TestDemoServerLifecycle(unittest.TestCase):
    """DemoServer 起停、页面内容、访问记录。"""

    def test_start_stop_and_page(self):
        from cftunfun.services.demo_server import DemoServer

        server = DemoServer()
        info = server.start(0)
        try:
            self.assertGreater(info.port, 0)
            self.assertTrue(info.url.startswith("http://127.0.0.1:"))
            self.assertTrue(server.running)
            body = urllib.request.urlopen(info.url, timeout=5).read().decode("utf-8")
            self.assertIn("隧道穿透成功", body)
            # 页面必须显示会话校验码，用户靠它确认访问的是本机这一份
            self.assertIn(info.token, body)
            self.assertGreaterEqual(len(server.state.snapshot()), 1)
        finally:
            server.stop()
        self.assertFalse(server.running)
        with self.assertRaises((urllib.error.URLError, OSError)):
            urllib.request.urlopen(info.url, timeout=2)

    def test_start_is_idempotent(self):
        from cftunfun.services.demo_server import DemoServer

        server = DemoServer()
        try:
            first = server.start(0)
            second = server.start(0)
            self.assertEqual(first.port, second.port)
            self.assertEqual(first.token, second.token)
        finally:
            server.stop()

    def test_fixed_port_bind(self):
        from cftunfun.services.demo_server import DemoServer, find_free_port

        port = find_free_port()
        server = DemoServer()
        try:
            info = server.start(port)
            self.assertEqual(info.port, port)
        finally:
            server.stop()

    def test_port_conflict_raises_runtime_error(self):
        from cftunfun.services.demo_server import DemoServer, find_free_port

        port = find_free_port()
        holder = DemoServer()
        holder.start(port)
        other = DemoServer()
        try:
            with self.assertRaises(RuntimeError):
                other.start(port)
        finally:
            other.stop()
            holder.stop()

    def test_hits_recorded_with_host_header(self):
        from cftunfun.services.demo_server import DemoServer

        server = DemoServer()
        try:
            info = server.start(0)
            req = urllib.request.Request(info.url, headers={"Host": "demo.trycloudflare.com"})
            urllib.request.urlopen(req, timeout=5).read()
            hits = server.state.snapshot()
            self.assertTrue(hits)
            self.assertEqual(hits[-1].host_header, "demo.trycloudflare.com")
            self.assertEqual(hits[-1].method, "GET")
        finally:
            server.stop()

    def test_clear_hits(self):
        from cftunfun.services.demo_server import DemoServer

        server = DemoServer()
        try:
            info = server.start(0)
            urllib.request.urlopen(info.url, timeout=5).read()
            self.assertTrue(server.state.snapshot())
            server.state.clear()
            self.assertEqual(server.state.snapshot(), [])
        finally:
            server.stop()

    def test_binds_loopback_only(self):
        """必须只监听 127.0.0.1：暴露到局域网会让演示页面成为内网入口。"""
        from cftunfun.services.demo_server import DemoServer

        server = DemoServer()
        try:
            server.start(0)
            self.assertEqual(server._httpd.server_address[0], "127.0.0.1")
        finally:
            server.stop()

    def test_concurrent_requests(self):
        from cftunfun.services.demo_server import DemoServer

        server = DemoServer()
        try:
            info = server.start(0)
            errors: list[Exception] = []

            def hit() -> None:
                try:
                    urllib.request.urlopen(info.url, timeout=5).read()
                except Exception as exc:  # noqa: BLE001 - 测试里汇总所有异常
                    errors.append(exc)

            threads = [threading.Thread(target=hit) for _ in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)
            self.assertEqual(errors, [])
            self.assertGreaterEqual(len(server.state.snapshot()), 8)
        finally:
            server.stop()


class TestDemoServerRegistered(unittest.TestCase):
    def test_service_bundle_exposes_demo(self):
        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.services.context import AppContext

        ctx = AppContext(PlatformPaths())
        try:
            self.assertTrue(hasattr(ctx.services, "demo"))
            self.assertFalse(ctx.services.demo.running)
        finally:
            ctx.shutdown()

    def test_context_shutdown_stops_demo(self):
        """关窗后端口必须释放，否则下次启动会占着端口不放。"""
        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.services.context import AppContext

        ctx = AppContext(PlatformPaths())
        ctx.services.demo.start(0)
        self.assertTrue(ctx.services.demo.running)
        ctx.shutdown()
        self.assertFalse(ctx.services.demo.running)


class TestNotifyPosition(unittest.TestCase):
    """提示条要出现在窗口右下角，而不是压在底部状态框上方。"""

    @staticmethod
    def _source() -> str:
        path = Path(__file__).resolve().parent.parent / "cftunfun" / "ui" / "common.py"
        text = path.read_text(encoding="utf-8")
        start = text.index("def _overlay_parent")
        end = text.index("class SectionCard")
        return text[start:end]

    def test_all_helpers_use_bottom_right(self):
        source = self._source()
        self.assertEqual(source.count("InfoBarPosition.BOTTOM_RIGHT"), 4)
        self.assertNotIn("InfoBarPosition.TOP_RIGHT", source)

    def test_four_helpers_present(self):
        source = self._source()
        for name in ("notify_success", "notify_error", "notify_warning", "notify_info"):
            self.assertIn(f"def {name}", source)

    def test_parent_is_top_level_window(self):
        """回归：从 BottomPanel 弹提示时父控件只有几十像素高，提示条会被挤到状态条上方。"""
        source = self._source()
        self.assertIn("def _overlay_parent", source)
        self.assertIn(".window()", source)
        self.assertEqual(source.count("parent=_overlay_parent(parent)"), 4)
        self.assertNotIn("parent=parent)", source)


class TestNotifyActuallyLandsBottomRight(unittest.TestCase):
    """真跑一次 InfoBar，确认几何位置落在父窗口右下角。"""

    @classmethod
    def setUpClass(cls):
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_infobar_inside_window_bounds(self):
        from PySide6.QtWidgets import QVBoxLayout, QWidget

        from cftunfun.ui.common import notify_success

        window = QWidget()
        window.resize(1000, 700)
        layout = QVBoxLayout(window)
        # 模拟底部状态条：窗口底部一条很窄的子控件
        strip = QWidget(window)
        strip.setFixedHeight(60)
        layout.addStretch(1)
        layout.addWidget(strip)
        window.show()
        self.app.processEvents()

        notify_success(strip, "检测完成", "已检测到 cloudflared")
        for _ in range(6):
            self.app.processEvents()

        from qfluentwidgets import InfoBar

        bars = window.findChildren(InfoBar)
        self.assertTrue(bars, "InfoBar 未挂到窗口上")
        bar = bars[-1]
        self.assertIs(bar.parent(), window, "提示条父控件必须是顶层窗口")
        # 提示条在父控件内的几何：必须完整落在窗口里且位于下半部分。
        # 旧实现 parent=底部状态条（60px 高）时得到 y=-14，提示条顶部被挤出父控件，
        # 视觉上就是叠在状态框上方那一坨。
        geo = bar.geometry()
        parent = bar.parent()
        self.assertGreaterEqual(geo.y(), 0, "提示条顶部被挤出父控件")
        self.assertLessEqual(geo.y() + geo.height(), parent.height(), "提示条底部超出父控件")
        self.assertGreater(geo.y(), parent.height() * 0.5, "提示条不在窗口下半部分")
        self.assertGreater(geo.x(), parent.width() * 0.4, "提示条不在窗口右侧")
        window.close()


class TestCapabilityDialogLayout(unittest.TestCase):
    """能力探测详情弹窗：不得用固定像素尺寸裁掉内容。"""

    @staticmethod
    def _source() -> str:
        path = Path(__file__).resolve().parent.parent / "cftunfun" / "ui" / "log_panel.py"
        text = path.read_text(encoding="utf-8")
        start = text.index("def _build_capabilities_box")
        end = text.index("# ---------- 状态与命令 ----------")
        return text[start:end]

    def test_no_fixed_size(self):
        source = self._source()
        self.assertNotIn("setFixedSize(", source, "固定尺寸会让结论段落被裁掉")

    def test_table_columns_fixed_width(self):
        """参数名与状态列必须给足宽度，否则显示成 --http-host-…"""
        source = self._source()
        self.assertIn("setColumnWidth(0, 190)", source)
        self.assertIn("setColumnWidth(1, 92)", source)

    def test_advice_text_included(self):
        source = self._source()
        self.assertIn("结论", source)
        self.assertIn("impacts", source)


if __name__ == "__main__":
    unittest.main()
