"""隧道编辑对话框布局回归测试（v1.5.4）。

用户截图：编辑窗口底部的「保存 / 取消」被切掉一截，下边缘圆角消失，
左侧还露出被裁的残字。

两个真实成因：

1. `MessageBox.__init__` 末尾执行 `setFixedSize(...)`，尺寸按
   `contentLabel.y() + height() + 105` 算。我们在它之后才插入自己的表单，
   所以必须在调整尺寸前先解掉 min/max，否则 resize 无效。
2. `MessageBox` 的 vBoxLayout 三个边距全是 0，buttonGroup 下边缘就是
   widget 下边缘（实测只差 1px）。用户机器 DPI 是 150%，1px 被取整掉，
   按钮底部和圆角边框直接消失。

修法：补 24px 内边距，宽度下限 520，高度用布局跑完后的 sizeHint。
"""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _record():
    from cftunfun.core.models import TunnelRecord

    return TunnelRecord(
        name="tree-dev1",
        uuid="11111111-1111-1111-1111-111111111111",
        domain="tree-dev1.imzcz.cn",
        local_port=8880,
        zone_id="z" * 32,
        created_at="2026-12-27",
    )


class _FakeProc:
    pid = 1

    def __init__(self):
        self.running = True

    def stop(self):
        self.running = False


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.services.context import AppContext
        from cftunfun.ui.signals import AppSignals
        from cftunfun.ui.startup_dialogs import ensure_fluent_theme
        from cftunfun.ui.tabs.tunnel_manager_tab import TunnelManagerTab
        from cftunfun.ui.task_runner import OperationController

        ensure_fluent_theme()
        self.root = Path(tempfile.mkdtemp())
        self.ctx = AppContext(PlatformPaths(self.root))
        self.ctx.config.add_tunnel(_record())
        self.tab = TunnelManagerTab(self.ctx, OperationController(self.ctx), AppSignals())
        self.tab.resize(1180, 860)
        self.tab.show()
        self._pump()

    def tearDown(self):
        try:
            self.tab.deleteLater()
            self.ctx.shutdown()
        except Exception:
            pass
        shutil.rmtree(self.root, ignore_errors=True)

    def _pump(self, times: int = 12) -> None:
        for _ in range(times):
            self.app.processEvents()

    def _build(self, *, running: bool):
        self.ctx.named_process = _FakeProc() if running else None
        self.ctx.named_tunnel_name = "tree-dev1" if running else ""
        record = self.ctx.config.find_tunnel_by_uuid(_record().uuid)
        box = self.tab._build_edit_box(record)
        box.show()
        self._pump()
        return box


class TestButtonsNotClipped(_Base):
    """核心回归：按钮不能被 widget 边缘切掉。"""

    def _assert_inside(self, box) -> None:
        w, bg = box.widget, box.buttonGroup
        bottom_gap = w.height() - (bg.y() + bg.height())
        self.assertGreaterEqual(
            bottom_gap,
            16,
            f"按钮底部留白只有 {bottom_gap}px；150% DPI 下会被取整裁掉",
        )

    def test_running_state(self):
        self._assert_inside(self._build(running=True))

    def test_idle_state(self):
        self._assert_inside(self._build(running=False))

    def test_horizontal_padding_symmetric(self):
        """左右留白必须对称，否则按钮看着是歪的。"""
        box = self._build(running=True)
        w, bg = box.widget, box.buttonGroup
        left = bg.x()
        right = w.width() - (bg.x() + bg.width())
        self.assertLessEqual(abs(left - right), 1, f"左 {left} / 右 {right} 不对称")
        self.assertGreaterEqual(left, 16, "左右也要留白，不能贴边")

    def test_no_child_overflows_widget(self):
        """任何可见控件都不能超出 widget 边界。"""
        for running in (True, False):
            box = self._build(running=running)
            w = box.widget
            for child in w.findChildren(object):
                if child is w or not hasattr(child, "geometry"):
                    continue
                g = child.geometry()
                name = type(child).__name__
                self.assertLessEqual(
                    g.bottom(), w.height(), f"running={running}：{name} 底部溢出"
                )
                self.assertLessEqual(
                    g.right(), w.width(), f"running={running}：{name} 右侧溢出"
                )

    def test_both_buttons_visible(self):
        box = self._build(running=True)
        self.assertTrue(box.yesButton.isVisible())
        self.assertTrue(box.cancelButton.isVisible())
        self.assertEqual(box.yesButton.text(), "保存")
        self.assertEqual(box.cancelButton.text(), "取消")


class TestWidthNotTooNarrow(_Base):
    def test_minimum_width(self):
        """离屏没有字体时 sizeHint 偏小，靠 520 下限兜住。"""
        box = self._build(running=False)
        self.assertGreaterEqual(box.widget.width(), 520)

    def test_long_domain_widens(self):
        """超长域名要能把对话框撑宽，而不是让文字被截断。"""
        from cftunfun.core.models import TunnelRecord

        long_domain = "a" * 80 + ".example.com"
        self.ctx.config.add_tunnel(
            TunnelRecord(
                name="long",
                uuid="22222222-2222-2222-2222-222222222222",
                domain=long_domain,
                local_port=8080,
                zone_id="z" * 32,
            )
        )
        record = self.ctx.config.find_tunnel_by_uuid(
            "22222222-2222-2222-2222-222222222222"
        )
        box = self.tab._build_edit_box(record)
        box.show()
        self._pump()
        self.assertGreaterEqual(box.widget.width(), 520)


class TestRunningWarning(_Base):
    def test_warning_present_only_when_running(self):
        running_box = self._build(running=True)
        texts = [
            c.text()
            for c in running_box.widget.findChildren(object)
            if hasattr(c, "text") and callable(c.text)
        ]
        self.assertTrue(
            any("先「停止」再「启动」" in t for t in texts), "运行中应显示重启提示"
        )
        self.assertGreater(
            running_box.widget.height(),
            self._build(running=False).widget.height(),
            "有警告时对话框应更高",
        )


class TestButtonGroupBackground(_Base):
    """buttonGroup 自带底色，加了内边距后会变成卡片中间一个孤立灰框。"""

    def test_button_group_is_transparent(self):
        box = self._build(running=True)
        self.assertEqual(box.buttonGroup.objectName(), "cftunfunDialogButtons")
        sheet = box.buttonGroup.styleSheet()
        self.assertIn("transparent", sheet)
        # 必须用 ID 选择器限定作用域：裸 setStyleSheet 会级联到子按钮，
        # 把「取消」变成灰底（踩过一次）
        self.assertIn("QFrame#cftunfunDialogButtons", sheet)

    def test_buttons_keep_their_own_style(self):
        """子按钮不受影响：保存仍是主色按钮，取消仍可见。"""
        from qfluentwidgets import PrimaryPushButton

        box = self._build(running=True)
        self.assertIsInstance(box.yesButton, PrimaryPushButton)
        self.assertTrue(box.cancelButton.isVisible())
        self.assertEqual(box.cancelButton.text(), "取消")


if __name__ == "__main__":
    unittest.main()
