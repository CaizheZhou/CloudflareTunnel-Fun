"""打赏卡片空状态回归测试（v1.4.6）。

用户反馈：没有收款码时，界面显示了
    「请把收款码图片放到仓库 donate/qrcode.png」
这是给仓库维护者的操作提示，终端用户既看不懂也无法执行，不该出现在界面上。
"""

from __future__ import annotations

import unittest
from pathlib import Path


class TestDonateEmptyStateText(unittest.TestCase):
    @staticmethod
    def _source() -> str:
        path = Path(__file__).resolve().parent.parent / "cftunfun" / "ui" / "about_tab.py"
        return path.read_text(encoding="utf-8")

    def test_no_maintainer_hint_in_ui_text(self):
        source = self._source()
        start = source.index("def _apply_qr")
        end = source.index("def _apply_sponsors")
        block = source[start:end]
        # 只看 setText 的字面量，注释里可以提到路径
        for line in block.splitlines():
            if ".setText(" in line:
                self.assertNotIn("donate/qrcode.png", line, "维护者提示不应出现在界面上")
                self.assertNotIn("请把收款码图片放到仓库", line, "维护者提示不应出现在界面上")

    def test_empty_state_is_plain_status(self):
        source = self._source()
        self.assertIn('self._qr_label.setText("暂无收款码")', source)

    def test_runtime_empty_state(self):
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QObject, Signal
        from PySide6.QtWidgets import QApplication

        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.services.context import AppContext
        from cftunfun.ui.about_tab import AboutTab

        app = QApplication.instance() or QApplication([])

        class _Sig(QObject):
            credentials_changed = Signal()
            tray_hint = Signal(str, str)

        class _Ctrl(QObject):
            stateChanged = Signal(object)

            def run(self, *a, **k):
                return True

        ctx = AppContext(PlatformPaths())
        try:
            tab = AboutTab(ctx, _Ctrl(), _Sig())

            class _Info:
                qr_path = None
                has_sponsors = False
                error = ""
                sponsors: list = []

            tab._apply_qr(_Info())
            app.processEvents()
            text = tab._qr_label.text()
            self.assertEqual(text, "暂无收款码")
            self.assertNotIn("仓库", text)
            self.assertNotIn("qrcode.png", text)
        finally:
            ctx.shutdown()


if __name__ == "__main__":
    unittest.main()
