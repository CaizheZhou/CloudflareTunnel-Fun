"""首页 / 引导页回归测试（v1.5.11）。

用户需求：「做一个软件的首页吧，就是引导页啥的。」

首页承担三件事：

1. **一句话结论** —— 用户打开就知道「现在能不能用」，不用翻日志；
2. **三步引导** —— 准备本地服务 → 建立隧道 → 验证穿透，每步按钮直接跳页；
3. **状态总览** —— cloudflared / 快速隧道 / 命名隧道 / 账号凭据四行徽章。

关键约束（实测踩过的坑）：

- 首页必须排在导航第一位；
- 结论色随状态变化（缺 cloudflared = 红，就绪/运行 = 绿）；
- 徽章列不能写死宽度，否则「已安装 · 2026.12.2」被截断；
- 1400×980 下首页内容必须一屏放下（滚动内容高 ≤ 视口高）。

**为什么布局用例要按平台跳过**：offscreen 平台没有字体（QFontDatabase 报
「Cannot find font directory」），文字度量完全失真——同一套布局在 offscreen
下量出 650px、在真实 Windows 下是 636px，且视口只有 436px（真实窗口 636px），
布局断言在 offscreen 下必然假失败。所以一屏放下这类断言只在有真实字体的
平台上跑，其余用例仍走 offscreen 以适配 CI 的无显示环境。
"""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CFTUNFUN_NO_WARMUP", "1")


def _has_real_fonts() -> bool:
    """offscreen 平台没有字体，文字度量不可信；只有真实平台才做像素级断言。"""
    return os.environ.get("QT_QPA_PLATFORM", "offscreen") != "offscreen"


class _Base(unittest.TestCase):
    """每个用例类共享一个 MainWindow：建窗口本身要 3~7 秒，逐例重建会拖到 100 秒。

    隔离靠临时 PlatformPaths + 用例间重置状态，不碰真实 ~/.cftunfun。
    """

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.core.single_instance import SingleInstance
        from cftunfun.services.context import AppContext
        from cftunfun.ui.main_window import MainWindow
        from cftunfun.ui.startup_dialogs import ensure_fluent_theme

        cls.app = QApplication.instance() or QApplication([])
        ensure_fluent_theme()
        cls.root = Path(tempfile.mkdtemp())
        cls.ctx = AppContext(PlatformPaths(cls.root))
        cls.win = MainWindow(cls.ctx, SingleInstance())
        cls.win.resize(1400, 980)
        cls.win.show()
        for _ in range(14):
            cls.app.processEvents()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.ctx.quick_process = None
            cls.ctx.named_process = None
            cls.win._force_exit = True
            cls.win.close()
            cls.win.deleteLater()
            cls.ctx.shutdown()
        except Exception:
            pass
        shutil.rmtree(cls.root, ignore_errors=True)

    def setUp(self):
        from cftunfun.core.models import BinaryStatus, Capabilities

        # 用例间重置：状态被上一个用例改过就会互相干扰
        self.ctx.quick_process = None
        self.ctx.named_process = None
        self.ctx.quick_url = ""
        self.ctx.binary_status = BinaryStatus(found=False)
        self.ctx.config.clear_api_token()
        self.win.home_tab.on_navigate = self.win._navigate_by_key
        self.win.switchTo(self.win.home_tab)
        self._pump(6)
        self.BinaryStatus = BinaryStatus
        self.Capabilities = Capabilities

    def tearDown(self):
        self.ctx.quick_process = None
        self.ctx.named_process = None
        self.win.home_tab.refresh_status()

    def _pump(self, times: int = 14) -> None:
        for _ in range(times):
            self.app.processEvents()

    def _installed(self) -> None:
        st = self.BinaryStatus(found=True, version="2026.12.2", path=r"C:\cloudflared.exe")
        st.capabilities = self.Capabilities(
            http_host_header=True, edge_ip_version=True, protocol=True, probed=True
        )
        self.ctx.binary_status = st

    def _running_proc(self):
        class _FakeProc:
            pid = 1
            running = True

            def stop(self):
                pass

        return _FakeProc()


class TestHomeTabBasics(_Base):
    """首页存在、排第一、刷新不炸。"""

    def test_home_is_first_nav_item(self):
        """首页必须是导航栏第一项，用户打开软件第一眼看到它。"""
        self.assertTrue(hasattr(self.win, "home_tab"), "主窗口应有 home_tab")
        sw = self.win.stackedWidget
        self.assertGreaterEqual(sw.count(), 1, "应至少注册一个页面")
        first = sw.widget(0)
        self.assertIs(first, self.win.home_tab, f"导航第一项应为首页，实际：{type(first).__name__}")

    def test_object_name_and_timer(self):
        tab = self.win.home_tab
        self.assertEqual(tab.objectName(), "homeInterface")
        self.assertTrue(tab._timer.isActive(), "首页状态轮询定时器应处于运行状态")

    def test_navigate_callback_optional(self):
        """on_navigate 未注入时点按钮不应抛异常。"""
        tab = self.win.home_tab
        tab.on_navigate = None
        tab._go("quick")  # 不应抛


class TestHomeStatusStates(_Base):
    """三种状态下的结论文案与颜色。"""

    def test_no_binary_is_danger(self):
        """全新用户：cloudflared 未安装 → 红色结论 + 徽章「未安装」。"""
        from cftunfun.ui.common import DANGER

        tab = self.win.home_tab
        self.ctx.binary_status = self.BinaryStatus(found=False)
        tab.refresh_status()
        self.assertIn("cloudflared", tab.headline.text())
        self.assertIn(DANGER, tab.headline.styleSheet())
        self.assertEqual(tab.pill_binary.label.text(), "未安装")

    def test_installed_not_running_is_ready(self):
        from cftunfun.ui.common import SUCCESS

        tab = self.win.home_tab
        self._installed()
        tab.refresh_status()
        self.assertIn("已就绪", tab.headline.text())
        self.assertIn(SUCCESS, tab.headline.styleSheet())
        self.assertIn("2026.12.2", tab.pill_binary.label.text())

    def test_quick_running_shows_url(self):
        from cftunfun.ui.common import SUCCESS

        tab = self.win.home_tab
        self._installed()
        self.ctx.quick_url = "https://example-tunnel-abc.trycloudflare.com"
        self.ctx.quick_process = self._running_proc()
        tab.refresh_status()
        self.assertIn("已在运行", tab.headline.text())
        self.assertIn(SUCCESS, tab.headline.styleSheet())
        self.assertEqual(tab.pill_quick.label.text(), "运行中")
        self.assertIn("trycloudflare.com", tab.quick_url_label.text())

    def test_named_running_counts(self):
        tab = self.win.home_tab
        self._installed()
        manager = self.ctx.services.manager
        original = manager.running_name
        manager.running_name = lambda: "demo"
        try:
            tab.refresh_status()
            self.assertIn("运行中 · demo", tab.pill_named.label.text())
        finally:
            manager.running_name = original

    def test_credentials_partial(self):
        tab = self.win.home_tab
        # 只有 API Token，没有 cert.pem → 提示缺 cert.pem
        self.ctx.config.set_api_token("tok")
        tab.refresh_status()
        self.assertIn("cert.pem", tab.pill_cred.label.text())

    def test_badge_column_aligned(self):
        """四个徽章宽度必须一致（列对齐），且不能截断最长的文案。

        依赖真实字体度量，offscreen 下跳过（见模块 docstring）。
        """
        if not _has_real_fonts():
            self.skipTest("offscreen 无字体，布局度量不可信")
        from cftunfun.ui.common import StatusPill

        tab = self.win.home_tab
        self._installed()
        tab.refresh_status()
        self._pump()
        pills = tab.findChildren(StatusPill)
        self.assertEqual(len(pills), 4)
        widths = {p.width() for p in pills}
        self.assertEqual(len(widths), 1, f"徽章宽度不一致：{widths}")
        longest = max(p.sizeHint().width() for p in pills)
        self.assertGreaterEqual(next(iter(widths)), longest, "徽章列宽小于最长文案宽度")


class TestHomeNavigation(_Base):
    """快捷入口跳转必须落到正确的页面。"""

    def test_navigate_to_every_tab(self):
        from cftunfun.ui.tabs.account_tab import AccountTab
        from cftunfun.ui.tabs.named_tunnel_tab import NamedTunnelTab
        from cftunfun.ui.tabs.quick_tunnel_tab import QuickTunnelTab
        from cftunfun.ui.tabs.tunnel_manager_tab import TunnelManagerTab

        expected = {
            "quick": QuickTunnelTab,
            "named": NamedTunnelTab,
            "account": AccountTab,
            "manager": TunnelManagerTab,
        }
        for key, cls in expected.items():
            self.win.home_tab._go(key)
            self._pump(8)
            current = self.win.stackedWidget.currentWidget()
            self.assertIsInstance(current, cls, f"key={key} 没跳到 {cls.__name__}")

    def test_unknown_key_is_noop(self):
        self.win.home_tab._go("does-not-exist")
        self._pump(4)
        # 不应崩溃，且仍停在首页
        self.assertIs(self.win.stackedWidget.currentWidget(), self.win.home_tab)


class TestHomeLayoutFit(_Base):
    """1400×980 下首页必须一屏放下，不能把「常用入口」挤出可视区。

    依赖真实字体度量，offscreen 下跳过（见模块 docstring）。
    """

    @unittest.skipUnless(_has_real_fonts(), "offscreen 无字体，布局度量不可信")
    def test_fits_in_one_screen_at_1400x980(self):
        from PySide6.QtWidgets import QScrollArea

        tab = self.win.home_tab
        self._installed()
        tab.refresh_status()
        self._pump()
        scroll = tab.findChild(QScrollArea)
        self.assertIsNotNone(scroll, "首页应包在滚动区内")
        content = scroll.widget()
        self.assertIsNotNone(content)
        self.assertLessEqual(
            content.height(),
            scroll.viewport().height(),
            f"首页内容高 {content.height()} > 可视区高 {scroll.viewport().height()}，需要滚动",
        )

    @unittest.skipUnless(_has_real_fonts(), "offscreen 无字体，布局度量不可信")
    def test_shortcuts_row_visible(self):
        """常用入口那一行必须完整落在可视区内。"""
        from PySide6.QtWidgets import QScrollArea

        tab = self.win.home_tab
        self._pump()
        scroll = tab.findChild(QScrollArea)
        content = scroll.widget()
        last = None
        lay = content.layout()
        for i in range(lay.count()):
            w = lay.itemAt(i).widget()
            if w is not None and type(w).__name__ == "QWidget":
                last = w
        self.assertIsNotNone(last, "应存在快捷入口行")
        bottom = last.y() + last.height()
        self.assertLessEqual(
            bottom,
            scroll.viewport().height(),
            f"快捷入口底部 {bottom} 超出可视区 {scroll.viewport().height()}",
        )


class TestHomeTheme(_Base):
    """主题切换后首页卡片样式必须重刷。"""

    def test_refresh_theme_runs(self):
        tab = self.win.home_tab
        for mode in ("light", "dark", "light"):
            self.win.theme.apply(mode, notify=True)
            self._pump(8)
            tab.refresh_theme()
            self.assertTrue(tab.pill_binary.label.text(), "刷新后徽章不应为空")

    def test_main_window_theme_change_calls_home(self):
        """主窗口切换主题时要刷新首页（含 refresh_theme）。"""
        called = {"n": 0}
        tab = self.win.home_tab
        original = tab.refresh_theme

        def spy():
            called["n"] += 1
            original()

        tab.refresh_theme = spy
        self.win.theme.apply("light", notify=True)
        self._pump(8)
        self.assertGreaterEqual(called["n"], 1, "主题切换未触发首页 refresh_theme")


if __name__ == "__main__":
    unittest.main()
