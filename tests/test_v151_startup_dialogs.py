"""启动阶段对话框风格一致性回归测试（v1.5.1）。

用户反馈：单实例冲突框是 Windows 系统灰白样式，跟 Fluent 主界面完全不是
一套外观。

两个成因：
  1. 用的是原生 QMessageBox（系统样式），不是 qfluentwidgets 的 MessageBox；
  2. 该对话框出现在 MainWindow 创建之前，此时主题还没套用，
     即使换成 Fluent 控件也会用默认配色。
"""

from __future__ import annotations

import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MAIN = REPO / "main.py"


class TestNoNativeMessageBox(unittest.TestCase):
    """main.py 不得再出现原生 QMessageBox 调用。"""

    def test_no_qmessagebox_usage(self):
        text = MAIN.read_text(encoding="utf-8")
        code_lines = [
            line
            for line in text.splitlines()
            if "QMessageBox" in line and not line.lstrip().startswith("#")
        ]
        # 只允许注释里提到它（解释为什么换掉）
        self.assertEqual(code_lines, [], f"仍有原生 QMessageBox：{code_lines}")

    def test_uses_fluent_dialogs(self):
        text = MAIN.read_text(encoding="utf-8")
        self.assertIn("fluent_message_box", text)
        self.assertIn("ensure_fluent_theme", text)

    def test_theme_applied_before_single_instance_check(self):
        """主题必须在单实例检查之前套用，否则冲突框配色是默认主题。"""
        text = MAIN.read_text(encoding="utf-8")
        theme_at = text.index("ensure_fluent_theme()")
        instance_at = text.index("instance = SingleInstance()")
        self.assertLess(theme_at, instance_at, "主题套用必须在单实例检查之前")


class TestConflictDialogChoices(unittest.TestCase):
    """仍是「重启接管 / 退出」两个选择，不提供多开。"""

    def test_two_choices_present(self):
        text = MAIN.read_text(encoding="utf-8")
        self.assertIn("重启当前实例", text)
        self.assertIn("退出", text)

    def test_no_keep_both_option(self):
        """不提供多开：检查的是可点击选项，而不是解释性文字。

        docstring 里明确写着「不提供保留两者」——那是说明，不是按钮。
        只看 fluent_message_box 调用的实参。
        """
        text = MAIN.read_text(encoding="utf-8")
        start = text.index("box = fluent_message_box(")
        end = text.index("accepted = box.exec()", start)
        call = text[start:end]
        self.assertIn('yes_text="重启当前实例"', call)
        self.assertIn('cancel_text="退出"', call)
        self.assertNotIn("保留两者", call)

    def test_accepted_means_take_over(self):
        text = MAIN.read_text(encoding="utf-8")
        self.assertIn("if accepted:", text)
        self.assertIn("instance.take_over()", text)


class TestShortenPath(unittest.TestCase):
    def test_keeps_drive_and_filename(self):
        from cftunfun.ui.startup_dialogs import shorten_path

        raw = (
            r"G:\AppMaker\CloudflareTunnelGUI\appppppppppppppppppppppp\142"
            r"\cftunfun-windows-x64.exe"
        )
        out = shorten_path(raw)
        self.assertLessEqual(len(out), 72)
        self.assertTrue(out.startswith("G:\\"), "必须保留盘符")
        self.assertTrue(out.endswith("cftunfun-windows-x64.exe"), "必须保留文件名")
        self.assertIn("…", out)

    def test_short_path_unchanged(self):
        from cftunfun.ui.startup_dialogs import shorten_path

        short = r"C:\cftunfun.exe"
        self.assertEqual(shorten_path(short), short)


class TestFluentMessageBoxRuntime(unittest.TestCase):
    """真构造一次对话框，验证类型、按钮文案与不溢出。"""

    @classmethod
    def setUpClass(cls):
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _make(self, *, long_content: bool = False):
        from cftunfun.ui.startup_dialogs import (
            ensure_fluent_theme,
            fluent_message_box,
            shorten_path,
        )

        ensure_fluent_theme()
        raw = r"G:\AppMaker\CloudflareTunnelGUI\a" + "p" * 40 + r"\142\cftunfun-windows-x64.exe"
        path = shorten_path(raw) if long_content else r"C:\cftunfun.exe"
        body = (
            "当前已有实例运行。\n\n实例名称：ASUS-97444\n进程 PID：97444\n"
            f"程序路径：{path}\n程序版本：1.4.2\n\n"
            "本程序只允许运行一个实例。\n"
            "· 重启当前实例 —— 结束正在运行的实例，由本实例接管\n"
            "· 退出 —— 唤起已运行的窗口后关闭本实例"
        )
        box = fluent_message_box(
            "CftunFun 已在运行", body, yes_text="重启当前实例", cancel_text="退出"
        )
        # 每个用例都必须关掉它：MaskDialogBase 在 showEvent 里起一个淡入
        # QPropertyAnimation + QGraphicsOpacityEffect，留着不关的话多个
        # 弹窗叠在一起，discover 模式下跑完这批用例后事件循环会卡死
        # （单独跑这个文件却正常，所以之前一直没暴露）。
        self.addCleanup(self._dispose, box)
        return box

    def _dispose(self, box) -> None:
        try:
            box.close()
            box.deleteLater()
        except RuntimeError:
            pass
        # 推进几帧，让 close 的淡出动画和 deleteLater 真正完成
        for _ in range(3):
            self.app.processEvents()

    def test_is_fluent_messagebox_not_native(self):
        from qfluentwidgets import MessageBox

        box = self._make()
        self.assertIsInstance(box, MessageBox, "必须是 Fluent MessageBox")
        self.assertNotIn("QMessageBox", type(box).__mro__[0].__name__)

    def test_button_labels(self):
        box = self._make()
        self.assertEqual(box.yesButton.text(), "重启当前实例")
        self.assertEqual(box.cancelButton.text(), "退出")
        self.assertTrue(box.cancelButton.isVisibleTo(box))

    def test_works_without_parent_window(self):
        """启动早期没有主窗口；MessageBox 需要非 None 的 parent，封装要兜住。"""
        box = self._make()  # 不传 parent
        self.assertIsNotNone(box.parent())
        box.show()
        for _ in range(6):
            self.app.processEvents()
        self.assertGreater(box.widget.width(), 200)

    def test_content_and_buttons_inside_widget(self):
        box = self._make(long_content=True)
        box.show()
        for _ in range(8):
            self.app.processEvents()
        w = box.widget
        self.assertLessEqual(
            box.contentLabel.y() + box.contentLabel.height(), w.height(), "内容溢出"
        )
        self.assertLessEqual(
            box.yesButton.y() + box.yesButton.height(), w.height(), "按钮溢出"
        )

    def test_width_capped(self):
        """很长的路径不能把弹窗撑到屏幕外。"""
        box = self._make(long_content=True)
        box.show()
        for _ in range(8):
            self.app.processEvents()
        self.assertLessEqual(box.widget.width(), 560, "弹窗过宽")


if __name__ == "__main__":
    unittest.main()
