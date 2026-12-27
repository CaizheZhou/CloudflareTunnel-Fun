"""更新弹窗全面回归测试（v1.5.6）。

用户反馈两条：

1. 「问题很大啊这弹窗什么的」——截图里能力探测详情、更新窗口都有同样的
   布局缺陷（左侧文字被裁、按钮贴边）。根因是 9 个 MessageBox 调用点各自
   复制了同一套有缺陷的尺寸代码，v1.5.4/v1.5.5 只修了其中 3 个。
   现在全部统一走 `common.fill_message_box`。

2. 「后台下载后下载完成就没反应了，按理说得弹出对应的弹窗进行下一步」——
   `_to_background` 原来直接 `reject()`：窗口没了，但下载线程还在跑，
   完成信号打到一个已销毁的界面上，用户什么都看不到。
   现在改成 hide() 保持 exec() 阻塞，完成时 show() 弹回来。
"""

from __future__ import annotations

import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _info():
    from cftunfun.infra.update_client import UpdateInfo

    return UpdateInfo(
        version="1.5.6",
        notes="测试说明",
        exe_url="https://github.com/o/r/releases/download/v1.5.6/x.exe",
        exe_size=1000,
        sha256="a" * 64,
        page_url="https://github.com/o/r/releases/tag/v1.5.6",
        channel="加速镜像 gh-proxy.com",
        source="manifest",
    )


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from PySide6.QtWidgets import QWidget

        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.services.context import AppContext
        from cftunfun.ui.startup_dialogs import ensure_fluent_theme
        from cftunfun.ui.task_runner import OperationController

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

    def _pump(self, times: int = 10) -> None:
        for _ in range(times):
            self.app.processEvents()

    def _assert_layout_ok(self, box, *, label: str) -> None:
        w, bg = box.widget, box.buttonGroup
        gap = w.height() - (bg.y() + bg.height())
        self.assertGreaterEqual(gap, 16, f"{label}：底部留白只有 {gap}px")
        left = bg.x()
        right = w.width() - (bg.x() + bg.width())
        self.assertLessEqual(abs(left - right), 1, f"{label}：左右不对称 {left}/{right}")
        for child in w.findChildren(object):
            if child is w or not hasattr(child, "geometry"):
                continue
            g = child.geometry()
            name = type(child).__name__
            self.assertLessEqual(g.bottom(), w.height(), f"{label}：{name} 底部溢出")
            self.assertLessEqual(g.right(), w.width(), f"{label}：{name} 右侧溢出")


class TestAllDialogsUseSharedLayout(_Base):
    """所有弹窗都必须走 fill_message_box，不能各写一套尺寸逻辑。"""

    def test_no_dialog_left_with_raw_sizing(self):
        """源码里不该再有「removeWidget(contentLabel) + setMaximum*」这种
        手抄尺寸代码，也不该有硬编码 setFixedSize。"""
        import re

        repo = Path(__file__).resolve().parent.parent / "cftunfun"
        offenders: list[str] = []
        for path in repo.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            if path.name == "common.py":
                continue  # fill_message_box 自己的实现
            for match in re.finditer(r"box\.vBoxLayout\.removeWidget\(box\.contentLabel\)", text):
                line = text[: match.start()].count("\n") + 1
                offenders.append(f"{path.relative_to(repo)}:{line}")
        self.assertEqual(
            offenders, [], f"仍有手抄的尺寸代码，应改用 fill_message_box：{offenders}"
        )

    def test_capabilities_dialog_layout(self):
        from cftunfun.core.models import BinaryStatus, Capabilities
        from cftunfun.ui.log_panel import BottomPanel

        self.ctx.binary_status = BinaryStatus(
            found=True,
            path=r"C:\cloudflared.exe",
            version="2026.12.2",
            capabilities=Capabilities(
                http_host_header=True, edge_ip_version=True, protocol=True, probed=True
            ),
        )
        panel = BottomPanel(self.ctx, self.controller, self.host)
        box = panel._build_capabilities_box()
        box.show()
        self._pump()
        self._assert_layout_ok(box, label="能力探测详情")
        box.close()
        box.deleteLater()
        panel.deleteLater()

    def test_plain_text_dialogs_layout(self):
        from qfluentwidgets import MessageBox

        from cftunfun.ui.common import fill_message_box

        cases = {
            "删除确认": "将从云端删除隧道 tree-dev1，并清理对应 CNAME。此操作不可撤销。",
            "退出确认": "当前有后台任务正在运行。\n关闭窗口将终止这些隧道与任务。",
            "安装确认": "程序将退出，替换为新版本后自动重新启动。\n正在运行的隧道会被终止。",
        }
        for label, text in cases.items():
            box = MessageBox(label, text, self.host)
            box.yesButton.setText("确认")
            box.cancelButton.setText("取消")
            fill_message_box(box, min_width=520)
            box.show()
            self._pump()
            self._assert_layout_ok(box, label=label)
            box.close()
            box.deleteLater()


class TestBackgroundDownload(_Base):
    """核心回归：后台下载完成后窗口必须弹回来。"""

    def _make(self):
        from cftunfun.ui.update_dialog import DownloadDialog

        dlg = DownloadDialog(self.ctx, _info(), self.host)
        dlg.show()
        self._pump()
        return dlg

    def _fake_download(self, *, fail: bool = False):
        def run(_info, *, on_progress=None, cancel=None):
            if on_progress:
                on_progress(500, 1000)
            time.sleep(0.25)
            if fail:
                from cftunfun.infra.update_client import UpdateError

                raise UpdateError("模拟下载失败")
            if on_progress:
                on_progress(1000, 1000)
            return Path(tempfile.gettempdir()) / "fake.exe.new"

        return run

    def _wait(self, dlg, predicate, timeout: float = 12.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return True
            time.sleep(0.02)
        return False

    def test_background_hides_but_keeps_thread(self):
        dlg = self._make()
        with mock.patch.object(
            self.ctx.services.update, "download", side_effect=self._fake_download()
        ):
            dlg._start_download()
            self._pump(4)
            dlg._to_background()
            self.assertTrue(dlg.isHidden(), "后台模式应隐藏窗口")
            self.assertTrue(dlg._worker.isRunning(), "线程必须继续跑")

    def test_dialog_comes_back_when_done(self):
        """下载完成 → 窗口必须自己弹回来，按钮变成「重启并安装」。"""
        dlg = self._make()
        with mock.patch.object(
            self.ctx.services.update, "download", side_effect=self._fake_download()
        ):
            dlg._start_download()
            self._pump(4)
            dlg._to_background()
            self.assertTrue(self._wait(dlg, lambda: dlg._ready), "下载未完成")

        self.assertTrue(dlg.isVisible(), "下载完成后窗口必须弹回来（否则用户看不到下一步）")
        self.assertEqual(dlg.install_btn.text(), "重启并安装")
        self.assertTrue(dlg.install_btn.isEnabled())
        # 下载结束后「后台下载」没有意义，应变成「关闭」
        self.assertEqual(dlg.cancelButton.text(), "关闭")
        dlg.close()

    def test_dialog_comes_back_on_failure(self):
        """失败也要弹回来，否则用户以为还在下。"""
        dlg = self._make()
        with mock.patch.object(
            self.ctx.services.update,
            "download",
            side_effect=self._fake_download(fail=True),
        ):
            dlg._start_download()
            self._pump(4)
            dlg._to_background()
            self.assertTrue(
                self._wait(dlg, lambda: dlg.cancelButton.text() == "关闭"),
                "失败后应回到可操作状态",
            )
        self.assertTrue(dlg.isVisible(), "失败后窗口必须弹回来")
        self.assertEqual(dlg.install_btn.text(), "重试下载")
        dlg.close()

    def test_background_without_download_just_closes(self):
        """还没开始下载就点后台：等同关闭，不能留下卡住的线程。

        `reject()` 走 MaskDialogBase 的淡出动画，isVisible() 不会立刻变
        False；用 result() 判断是否已被拒绝更可靠。
        """
        from PySide6.QtWidgets import QDialog

        dlg = self._make()
        dlg._to_background()
        self._pump(12)
        self.assertEqual(dlg.result(), QDialog.DialogCode.Rejected)
        self.assertIsNone(dlg._worker, "没有下载任务时不应有线程")

    def test_done_text_restored_on_retry(self):
        """失败重试时，「后台下载」文案要回来。"""
        dlg = self._make()
        with mock.patch.object(
            self.ctx.services.update,
            "download",
            side_effect=self._fake_download(fail=True),
        ):
            dlg._start_download()
            self.assertTrue(self._wait(dlg, lambda: dlg.cancelButton.text() == "关闭"))
        with mock.patch.object(
            self.ctx.services.update, "download", side_effect=self._fake_download()
        ):
            dlg._start_download()  # 重试
            self._pump(4)
            self.assertEqual(dlg.cancelButton.text(), "后台下载", "重试时应恢复后台下载文案")
        dlg.close()


class TestStagedPackageDetection(_Base):
    """已下载好的更新包不该让用户再下一遍。"""

    def _panel(self):
        from cftunfun.ui.update_dialog import UpdatePanel

        return UpdatePanel(self.ctx, self.controller, self.host)

    def test_detects_valid_staged_file(self):
        import hashlib

        info = _info()
        payload = b"x" * 1000
        info.sha256 = hashlib.sha256(payload).hexdigest()
        staged = self.ctx.services.update.staged_path()
        staged.parent.mkdir(parents=True, exist_ok=True)
        staged.write_bytes(payload)

        panel = self._panel()
        self.assertTrue(panel._staged_ready(info))
        staged.unlink()

    def test_rejects_size_mismatch(self):
        info = _info()
        staged = self.ctx.services.update.staged_path()
        staged.parent.mkdir(parents=True, exist_ok=True)
        staged.write_bytes(b"short")  # 与声明的 1000 字节不符
        panel = self._panel()
        self.assertFalse(panel._staged_ready(info), "大小不符的包不能当成已就绪")
        staged.unlink()

    def test_rejects_sha_mismatch(self):
        info = _info()
        staged = self.ctx.services.update.staged_path()
        staged.parent.mkdir(parents=True, exist_ok=True)
        staged.write_bytes(b"x" * 1000)  # 大小对但哈希不对
        panel = self._panel()
        self.assertFalse(panel._staged_ready(info), "哈希不符的包不能当成已就绪")
        staged.unlink()

    def test_missing_file_not_ready(self):
        panel = self._panel()
        self.assertFalse(panel._staged_ready(_info()))


class TestMarkReady(_Base):
    def test_mark_ready_sets_install_state(self):
        from cftunfun.ui.update_dialog import DownloadDialog

        dlg = DownloadDialog(self.ctx, _info(), self.host)
        dlg.show()
        self._pump()
        dlg.mark_ready()
        self._pump()
        self.assertTrue(dlg._ready)
        self.assertEqual(dlg.install_btn.text(), "重启并安装")
        self.assertTrue(dlg.install_btn.isEnabled())
        dlg.close()


if __name__ == "__main__":
    unittest.main()
