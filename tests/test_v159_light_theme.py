"""浅色主题可读性回归测试（v1.5.9）。

用户反馈：「明亮主题的时候很多地方都字都看不到」。

根因在导航栏：

1. `NavigationInterface` 设了 `WA_TranslucentBackground`，`NavigationPanel`
   在 `paintEvent` 里先尝试画亚克力模糊；
2. `acrylicBrush.isAvailable()` 在远程桌面/虚拟机/旧驱动等环境返回 False，
   于是回落到 `super().paintEvent()` 普通绘制；
3. 但 qfluentwidgets 从没给这个面板应用过样式表，它的调色板 Window 是
   Qt 默认的 `#000000`——浅色主题下导航栏整片黑，深色导航文字完全看不见。

`FluentWindow.setMicaEffectEnabled(True)` 只处理窗口本身，不会连带设置
导航面板，所以这个问题在 Mica 正常的环境里也可能出现。

修法：`_apply_mica()` 里额外调用 `_style_navigation_panel()`，给面板、
它内部的 ScrollArea、viewport、scrollWidget 都设上跟随主题的实色底。
"""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CFTUNFUN_NO_WARMUP", "1")


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.core.single_instance import SingleInstance
        from cftunfun.services.context import AppContext
        from cftunfun.ui.main_window import MainWindow
        from cftunfun.ui.startup_dialogs import ensure_fluent_theme

        ensure_fluent_theme()
        self.root = Path(tempfile.mkdtemp())
        self.ctx = AppContext(PlatformPaths(self.root))
        self.win = MainWindow(self.ctx, SingleInstance())
        self.win.resize(1200, 860)
        self.win.show()
        self._pump()

    def tearDown(self):
        try:
            self.win.close()
            self.win.deleteLater()
            self.ctx.shutdown()
        except Exception:
            pass
        shutil.rmtree(self.root, ignore_errors=True)

    def _pump(self, times: int = 14) -> None:
        for _ in range(times):
            self.app.processEvents()

    def _nav_window_color(self) -> str:
        from PySide6.QtGui import QPalette

        panel = self.win.navigationInterface.panel
        return panel.palette().color(QPalette.ColorRole.Window).name()


class TestNavigationPanelFollowsTheme(_Base):
    """导航面板底色必须跟随主题，不能是 Qt 默认的黑色。"""

    def test_light_theme_panel_is_light(self):
        self.win.theme.apply("light", notify=True)
        self._pump()
        color = self._nav_window_color()
        self.assertNotEqual(color, "#000000", "浅色主题下导航面板仍是纯黑")
        # 亮度应明显偏高
        r, g, b = int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)
        self.assertGreater((r + g + b) / 3, 200, f"导航面板底色不够亮：{color}")

    def test_dark_theme_panel_is_dark(self):
        self.win.theme.apply("dark", notify=True)
        self._pump()
        color = self._nav_window_color()
        r, g, b = int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)
        self.assertLess((r + g + b) / 3, 80, f"深色主题下导航面板不够暗：{color}")

    def test_switching_back_and_forth(self):
        """来回切换主题，面板底色必须每次都对。"""
        for mode, expect_light in (("light", True), ("dark", False), ("light", True)):
            self.win.theme.apply(mode, notify=True)
            self._pump(10)
            color = self._nav_window_color()
            r, g, b = int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)
            avg = (r + g + b) / 3
            if expect_light:
                self.assertGreater(avg, 200, f"{mode} 后应为浅底，实际 {color}")
            else:
                self.assertLess(avg, 80, f"{mode} 后应为深底，实际 {color}")

    def test_scroll_area_background_set(self):
        """只改面板不够：内部 ScrollArea 的 viewport 也要设，否则导航项
        下方那片空区域仍是黑的（实测就是这里漏的）。"""
        self.win.theme.apply("light", notify=True)
        self._pump()
        panel = self.win.navigationInterface.panel
        scroll = getattr(panel, "scrollArea", None)
        self.assertIsNotNone(scroll, "导航面板应有 scrollArea")
        sheet = scroll.styleSheet()
        self.assertIn("background", sheet, "ScrollArea 必须显式设背景色")

    def test_window_fallback_background(self):
        """窗口自身也要有跟随主题的兜底底色，Mica 失效时不至于黑屏。"""
        self.win.theme.apply("light", notify=True)
        self._pump()
        sheet = self.win.styleSheet()
        self.assertIn("background", sheet)
        self.assertNotIn("background:transparent;}", sheet.split("}")[0])


class TestSourceGuards(unittest.TestCase):
    """源码层面的约束，防止以后有人把手抄颜色加回来。"""

    def test_apply_mica_styles_navigation_panel(self):
        import inspect

        from cftunfun.ui import main_window

        src = inspect.getsource(main_window.MainWindow._apply_mica)
        self.assertIn(
            "_style_navigation_panel",
            src,
            "_apply_mica 必须处理导航面板，否则 Mica 失效时导航栏是黑的",
        )

    def test_style_navigation_panel_covers_inner_widgets(self):
        import inspect

        from cftunfun.ui import main_window

        src = inspect.getsource(main_window.MainWindow._style_navigation_panel)
        for token in ("scrollArea", "scrollWidget", "viewport", "TitleBar"):
            self.assertIn(token, src, f"导航面板样式必须覆盖 {token}")


if __name__ == "__main__":
    unittest.main()
