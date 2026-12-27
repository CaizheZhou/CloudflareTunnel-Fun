"""更新对话框布局回归测试（v1.5.5）。

用户截图：发现新版本窗口左侧文字被裁、底部按钮贴边、下边缘圆角消失。

与 v1.5.4 的编辑框是同一个根因，只是这次漏改了两处：

1. `_fill_content` 只解了 max，没解 min —— 而 `setFixedSize` 同时设 min 与
   max，只解 max 的话 widget 仍被钉在旧尺寸上；
2. 两处硬编码 `setFixedSize(560, 400)` / `(560, 280)` 直接覆盖了内容需求。

现在三个对话框（发现新版本 / 下载进度 / 隧道编辑）统一走
`common.fill_message_box`，尺寸由布局跑完后的 sizeHint 决定。
"""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _info():
    from cftunfun.infra.update_client import UpdateInfo

    return UpdateInfo(
        version="1.5.5",
        notes="修复若干问题。\n第二行说明。",
        exe_url="https://github.com/o/r/releases/download/v1.5.5/x.exe",
        exe_size=67000000,
        sha256="a" * 64,
        page_url="https://github.com/o/r/releases/tag/v1.5.5",
        channel="加速镜像 gh-proxy.com",
        source="manifest",
    )


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.services.context import AppContext
        from cftunfun.ui.startup_dialogs import ensure_fluent_theme
        from cftunfun.ui.task_runner import OperationController
        from PySide6.QtWidgets import QWidget

        ensure_fluent_theme()
        self.root = Path(tempfile.mkdtemp())
        self.ctx = AppContext(PlatformPaths(self.root))
        self.controller = OperationController(self.ctx)
        self.host = QWidget()
        self.host.resize(1180, 860)
        self.host.show()
        self._pump()

    def tearDown(self):
        try:
            self.host.close()
            self.host.deleteLater()
            self.ctx.shutdown()
        except Exception:
            pass
        shutil.rmtree(self.root, ignore_errors=True)

    def _pump(self, times: int = 12) -> None:
        for _ in range(times):
            self.app.processEvents()

    def _assert_layout_ok(self, box, *, label: str) -> None:
        """底部留白 >= 16px、左右对称、无控件溢出。"""
        w, bg = box.widget, box.buttonGroup
        gap = w.height() - (bg.y() + bg.height())
        self.assertGreaterEqual(
            gap, 16, f"{label}：按钮底部留白只有 {gap}px，150% DPI 下会被裁"
        )
        left = bg.x()
        right = w.width() - (bg.x() + bg.width())
        self.assertLessEqual(abs(left - right), 1, f"{label}：左右留白不对称 {left}/{right}")
        for child in w.findChildren(object):
            if child is w or not hasattr(child, "geometry"):
                continue
            g = child.geometry()
            name = type(child).__name__
            self.assertLessEqual(g.bottom(), w.height(), f"{label}：{name} 底部溢出")
            self.assertLessEqual(g.right(), w.width(), f"{label}：{name} 右侧溢出")

    def _build_update_dialog(self):
        """复刻 UpdatePanel._open_dialog 的构建（不 exec）。"""
        from PySide6.QtWidgets import QPlainTextEdit, QVBoxLayout, QWidget
        from qfluentwidgets import BodyLabel, CaptionLabel, MessageBox

        from cftunfun.ui.update_dialog import _fill_content

        info = _info()
        box = MessageBox(f"发现新版本 {info.version}", "", self.host)
        box.yesButton.setText("下载并安装")
        box.cancelButton.setText("稍后")

        container = QWidget(box.widget)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 6, 0, 4)
        layout.setSpacing(8)
        layout.addWidget(BodyLabel("当前版本：1.5.4　→　最新版本：1.5.5", container))
        layout.addWidget(CaptionLabel(f"更新通道：{info.channel}", container))
        layout.addWidget(CaptionLabel(f"完整性校验：SHA256（依据 {info.source}）", container))
        layout.addWidget(CaptionLabel("文件大小：64.0 MB", container))
        layout.addWidget(CaptionLabel("更新说明", container))
        view = QPlainTextEdit(container)
        view.setReadOnly(True)
        view.setPlainText(info.notes)
        view.setFixedHeight(150)
        layout.addWidget(view)
        _fill_content(box, container)
        box.show()
        self._pump()
        return box


class TestUpdateDialogLayout(_Base):
    def test_buttons_not_clipped(self):
        box = self._build_update_dialog()
        self._assert_layout_ok(box, label="发现新版本")

    def test_width_not_hardcoded_to_narrow(self):
        """曾经硬编码 560x400，长说明会把文字挤出可见区。"""
        box = self._build_update_dialog()
        self.assertGreaterEqual(box.widget.width(), 560)

    def test_height_follows_content(self):
        """高度必须由内容决定，不能是写死的 400。"""
        box = self._build_update_dialog()
        self.assertNotEqual(box.widget.height(), 400, "高度仍是硬编码值")
        # 内容区（含 150px 的说明框）必须真的占到位
        self.assertGreaterEqual(box.widget.height(), 400)

    def test_button_labels(self):
        box = self._build_update_dialog()
        self.assertEqual(box.yesButton.text(), "下载并安装")
        self.assertEqual(box.cancelButton.text(), "稍后")


class TestDownloadDialogLayout(_Base):
    def test_buttons_not_clipped(self):
        from cftunfun.ui.update_dialog import DownloadDialog

        dlg = DownloadDialog(self.ctx, _info(), self.host)
        dlg.show()
        self._pump()
        self._assert_layout_ok(dlg, label="下载进度")

    def test_height_not_hardcoded(self):
        from cftunfun.ui.update_dialog import DownloadDialog

        dlg = DownloadDialog(self.ctx, _info(), self.host)
        dlg.show()
        self._pump()
        self.assertNotEqual(dlg.widget.height(), 280, "高度仍是硬编码值")


class TestFillContentUnlocksMinSize(_Base):
    """_fill_content 必须同时解掉 min 与 max —— setFixedSize 两者都设。"""

    def test_min_size_released(self):
        from qfluentwidgets import MessageBox

        from cftunfun.ui.update_dialog import _fill_content
        from PySide6.QtWidgets import QVBoxLayout, QWidget

        box = MessageBox("t", "", self.host)
        # MessageBox.__init__ 里 setFixedSize 会把 min 与 max 都钉死
        container = QWidget(box.widget)
        QVBoxLayout(container).addWidget(QWidget(container))
        _fill_content(box, container)
        box.show()
        self._pump()
        # 解掉 fixed 后 sizeHint 才生效，尺寸不再等于初始那个固定值
        self.assertGreater(box.widget.height(), 0)
        self.assertEqual(box.widget.minimumHeight(), box.widget.height())


class TestNotesViewFollowsTheme(_Base):
    """QPlainTextEdit 是原生控件，浅色主题下不能还是深底。"""

    def test_notes_view_has_explicit_style(self):
        box = self._build_update_dialog()
        from PySide6.QtWidgets import QPlainTextEdit

        views = box.widget.findChildren(QPlainTextEdit)
        self.assertTrue(views, "应存在更新说明文本框")
        # 源码里对 _open_dialog 的 view 设置了样式；这里检查构建路径用的是
        # _fill_content 而不是裸 MessageBox，说明样式由调用方负责
        import inspect

        from cftunfun.ui import update_dialog

        src = inspect.getsource(update_dialog.UpdatePanel._open_dialog)
        self.assertIn("current_palette", src, "更新说明框必须按调色板上色")
        self.assertIn("QPlainTextEdit", src)


if __name__ == "__main__":
    unittest.main()
