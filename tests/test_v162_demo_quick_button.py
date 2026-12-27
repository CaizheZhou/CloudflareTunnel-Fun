"""本地测试服务按钮状态回归测试（v1.5.13）。

用户反馈：「为啥启动了这个按钮还能点击啊」（指「一键启动并填入端口」）。

根因：`_demo_sync_buttons` 里写死了 `self.demo_quick_btn.setEnabled(True)`，
理由是「服务已在跑时它只补『填入端口 + 打开浏览器』」。但这个理由站不住：

- 服务运行时「填入本地端口」和「本机打开」两个按钮各自都能点，一键入口
  再点一次只会让人以为还能再启动一次服务；
- 界面上「启动测试服务」已经禁用了，一键按钮却还亮着，状态不一致。

修法：服务运行时一键按钮也禁用，和其它按钮保持同一套状态。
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
        self.win.resize(1400, 980)
        self.win.show()
        self._pump()

    def tearDown(self):
        try:
            self.ctx.quick_process = None
            self.ctx.named_process = None
            self.win._force_exit = True
            self.win.close()
            self.win.deleteLater()
            self.ctx.shutdown()
        except Exception:
            pass
        shutil.rmtree(self.root, ignore_errors=True)

    def _pump(self, times: int = 12) -> None:
        for _ in range(times):
            self.app.processEvents()

    def _demo_buttons(self):
        tab = self.win.quick_tab
        return (
            tab.demo_quick_btn,
            tab.demo_start_btn,
            tab.demo_stop_btn,
            tab.demo_fill_btn,
            tab.demo_open_btn,
        )


class TestDemoButtonStates(_Base):
    """服务未运行时一键按钮可点，运行后禁用，停止后恢复。"""

    def test_quick_enabled_before_start(self):
        quick, start, stop, fill, open_btn = self._demo_buttons()
        self.assertTrue(quick.isEnabled(), "服务未启动时一键按钮应可点击")
        self.assertTrue(start.isEnabled(), "服务未启动时「启动测试服务」应可点击")
        self.assertFalse(stop.isEnabled(), "服务未启动时「停止」应禁用")
        self.assertFalse(fill.isEnabled(), "服务未启动时「填入本地端口」应禁用")
        self.assertFalse(open_btn.isEnabled(), "服务未启动时「本机打开」应禁用")

    def test_quick_disabled_after_start(self):
        """核心用例：服务启动后一键按钮必须禁用。"""
        tab = self.win.quick_tab
        tab._demo_start()
        self._pump()
        self.assertTrue(self.ctx.services.demo.running, "服务应处于运行状态")
        self.assertFalse(
            tab.demo_quick_btn.isEnabled(),
            "服务已启动时「一键启动并填入端口」应禁用",
        )
        self.assertFalse(tab.demo_start_btn.isEnabled(), "启动后「启动测试服务」应禁用")
        self.assertTrue(tab.demo_stop_btn.isEnabled(), "启动后「停止」应可点击")

    def test_quick_reenabled_after_stop(self):
        tab = self.win.quick_tab
        tab._demo_start()
        self._pump()
        tab._demo_stop()
        self._pump()
        self.assertFalse(self.ctx.services.demo.running)
        self.assertTrue(tab.demo_quick_btn.isEnabled(), "停止后一键按钮应恢复可点击")
        self.assertTrue(tab.demo_start_btn.isEnabled(), "停止后「启动测试服务」应恢复可点击")
        self.assertFalse(tab.demo_stop_btn.isEnabled(), "停止后「停止」应禁用")

    def test_state_consistent_across_start_stop_cycles(self):
        """来回启停，每次按钮状态都要对。"""
        tab = self.win.quick_tab
        for _ in range(2):
            tab._demo_start()
            self._pump()
            self.assertFalse(tab.demo_quick_btn.isEnabled())
            tab._demo_stop()
            self._pump()
            self.assertTrue(tab.demo_quick_btn.isEnabled())


if __name__ == "__main__":
    unittest.main()
