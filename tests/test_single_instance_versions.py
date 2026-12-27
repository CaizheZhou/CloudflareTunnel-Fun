"""单实例跨版本兼容测试。

历史版本用过不同的锁路径与套接字名，混跑时必须都能被检测到：
  v1.1.x  → %TEMP%/cftunfun-app.lock（无套接字）
  v1.2-3  → ~/.cftunfun/app.lock + cftunfun-single-instance
  v1.4.0+ → ~/.cftunfun/app-<用户>.lock + ...-<用户>
"""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock


class TestLockPathsCoverAllVersions(unittest.TestCase):
    def test_includes_tempdir_path_for_v11(self):
        from cftunfun.core import single_instance

        names = [p.name for p in single_instance.lock_paths()]
        self.assertIn("cftunfun-app.lock", names, "缺少 v1.1.x 的临时目录锁路径")

    def test_includes_legacy_app_lock(self):
        from cftunfun.core import single_instance

        names = [p.name for p in single_instance.lock_paths()]
        self.assertIn("app.lock", names, "缺少 v1.2~v1.3 的 app.lock 路径")

    def test_current_version_path_first(self):
        from cftunfun.core import single_instance

        first = single_instance.lock_path()
        self.assertEqual(first, single_instance.lock_paths()[0])
        self.assertIn(".cftunfun", str(first))

    def test_paths_are_unique(self):
        from cftunfun.core import single_instance

        paths = [str(p).lower() for p in single_instance.lock_paths()]
        self.assertEqual(len(paths), len(set(paths)), "锁路径列表含重复项")


class TestSocketNamesCoverAllVersions(unittest.TestCase):
    def test_includes_legacy_unsuffixed_name(self):
        from cftunfun.core import single_instance

        names = single_instance.socket_names()
        self.assertIn("cftunfun-single-instance", names, "缺少旧版无后缀套接字名")

    def test_current_name_first(self):
        from cftunfun.core import single_instance

        names = single_instance.socket_names()
        self.assertEqual(names[0], single_instance.socket_name())
        self.assertTrue(names[0].startswith("cftunfun-single-instance"))

    def test_names_are_unique(self):
        from cftunfun.core import single_instance

        names = single_instance.socket_names()
        self.assertEqual(len(names), len(set(names)))


class TestMultiPathAcquire(unittest.TestCase):
    """隔离 HOME/TEMP 后验证：任一历史路径被占用都算「已有实例」。"""

    def test_busy_legacy_path_blocks_acquire(self):
        from cftunfun.core import single_instance
        from PySide6.QtCore import QLockFile

        root = Path(tempfile.mkdtemp())
        with mock.patch.object(
            single_instance, "lock_paths", lambda: [root / "app-xtest.lock", root / "app.lock"]
        ):
            # 模拟旧版占住 app.lock
            busy = QLockFile(str(root / "app.lock"))
            busy.setStaleLockTime(30000)
            self.assertTrue(busy.tryLock(0), "前置条件：应能占用模拟锁")
            try:
                inst = single_instance.SingleInstance()
                with mock.patch.object(inst, "request_activation", lambda: True):
                    self.assertFalse(
                        inst.acquire(), "旧版锁被占用时新版必须拒绝启动"
                    )
            finally:
                busy.unlock()
                shutil.rmtree(root, ignore_errors=True)

    def test_free_paths_allow_acquire(self):
        from cftunfun.core import single_instance

        root = Path(tempfile.mkdtemp())
        with mock.patch.object(
            single_instance, "lock_paths", lambda: [root / "a.lock", root / "b.lock"]
        ), mock.patch.object(
            single_instance, "socket_names", lambda: [f"cftunfun-test-{root.name}"]
        ):
            inst = single_instance.SingleInstance()
            try:
                self.assertTrue(inst.acquire())
                self.assertTrue(inst.is_primary)
            finally:
                inst.release()
                shutil.rmtree(root, ignore_errors=True)


class TestNoMultiInstanceOption(unittest.TestCase):
    """单实例是明确约束：冲突对话框不得提供「保留两者」。

    直接读 main.py 源码而不是 import——入口模块会加载 PySide6 与 Qt 插件，
    Linux CI 缺 libEGL 时 import 会失败，但这条约束是纯文本事实。
    """

    @staticmethod
    def _main_source() -> str:
        main_path = Path(__file__).resolve().parent.parent / "main.py"
        text = main_path.read_text(encoding="utf-8")
        start = text.index("def _resolve_conflict")
        end = text.index("def main()", start)
        return text[start:end]

    def test_main_has_no_multi_instance_button(self):
        source = self._main_source()
        self.assertNotIn("multi_btn", source)
        self.assertNotIn('addButton("保留两者"', source)
        # 冲突框只有一个「重启当前实例」主按钮 + 一个「退出」，不提供多开。
        # 对话框已从原生 QMessageBox 换成 Fluent MessageBox（与主界面样式一致），
        # 所以检查 fluent_message_box 的实参，而不是 addButton 调用次数。
        self.assertEqual(source.count("yes_text="), 1, "冲突框应只有一个主按钮")
        self.assertEqual(source.count("cancel_text="), 1, "冲突框应只有一个退出按钮")

    def test_conflict_dialog_has_two_choices(self):
        source = self._main_source()
        self.assertIn("重启当前实例", source)
        self.assertIn("退出", source)


if __name__ == "__main__":
    unittest.main()
