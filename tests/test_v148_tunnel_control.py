"""隧道管理本机控制回归测试（v1.4.8）。

用户反馈：「隧道管理那里为啥不能管理本机的隧道，就是进行开启编辑等的操作」
—— 原来该页只能看列表和删除，无法启动/停止/编辑。

同时覆盖两个弹窗定位问题：MaskDialogBase 会把自己缩放到 parent 的尺寸，
传 self（标签页）就会把遮罩与对话框挤在页面区域内，必须传顶层窗口。
"""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cftunfun.core.models import TunnelRecord


class _FakeProc:
    pid = 4321

    def __init__(self) -> None:
        self.stopped = False
        # 服务层现在用 running 判断进程是否还活着（cloudflared 可能自行退出）
        self.running = True

    def stop(self) -> None:
        self.stopped = True
        self.running = False


def _ctx(root: Path):
    from cftunfun.core.platform_paths import PlatformPaths
    from cftunfun.services.context import AppContext

    return AppContext(PlatformPaths(root))


class TestStartLocal(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.ctx = _ctx(self.root)
        self.mgr = self.ctx.services.manager
        self.rec = TunnelRecord(
            name="t1", uuid="a" * 32, domain="dev.example.com", local_port=8088
        )
        self.ctx.config.add_tunnel(self.rec)

    def tearDown(self):
        self.ctx.shutdown()
        shutil.rmtree(self.root, ignore_errors=True)

    def _patch(self, proc):
        return (
            mock.patch.object(self.ctx, "require_binary", return_value="cloudflared"),
            mock.patch.object(self.ctx.cli, "write_config"),
            mock.patch.object(self.ctx.cli, "run_named_tunnel", return_value=proc),
        )

    def test_start_sets_state_and_writes_config(self):
        proc = _FakeProc()
        p1, p2, p3 = self._patch(proc)
        with p1, p2 as write_config, p3:
            name = self.mgr.start_local(self.rec)
        self.assertEqual(name, "t1")
        self.assertEqual(self.mgr.running_name(), "t1")
        self.assertIs(self.ctx.named_process, proc)
        # 启动前必须按记录重写 config.yml，否则 cloudflared 用的是旧配置
        write_config.assert_called_once_with(self.rec.uuid, self.rec.domain, self.rec.local_port)

    def test_starting_another_stops_previous(self):
        """两条命名隧道共用同一个 config.yml，同时跑必然互相踩。"""
        first, second = _FakeProc(), _FakeProc()
        other = TunnelRecord(name="t2", uuid="b" * 32, domain="api.example.com", local_port=9000)
        self.ctx.config.add_tunnel(other)
        p1, p2, p3 = self._patch(first)
        with p1, p2, p3:
            self.mgr.start_local(self.rec)
        p1, p2, p3 = self._patch(second)
        with p1, p2, p3:
            self.mgr.start_local(other)
        self.assertTrue(first.stopped, "启动新隧道前必须停掉旧的")
        self.assertEqual(self.mgr.running_name(), "t2")

    def test_start_same_tunnel_is_noop(self):
        proc = _FakeProc()
        p1, p2, p3 = self._patch(proc)
        with p1, p2, p3:
            self.mgr.start_local(self.rec)
            self.mgr.start_local(self.rec)
        self.assertFalse(proc.stopped, "重复启动同一条不应停掉自己")

    def test_missing_uuid_rejected(self):
        bad = TunnelRecord(name="x", uuid="", domain="d.example.com", local_port=80)
        with mock.patch.object(self.ctx, "require_binary", return_value="cloudflared"):
            with self.assertRaises(RuntimeError):
                self.mgr.start_local(bad)


class TestStopLocal(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.ctx = _ctx(self.root)
        self.mgr = self.ctx.services.manager

    def tearDown(self):
        self.ctx.shutdown()
        shutil.rmtree(self.root, ignore_errors=True)

    def test_stop_clears_state(self):
        proc = _FakeProc()
        self.ctx.named_process = proc
        self.ctx.named_tunnel_name = "t1"
        stopped = self.mgr.stop_local()
        self.assertEqual(stopped, "t1")
        self.assertTrue(proc.stopped)
        self.assertIsNone(self.ctx.named_process)
        self.assertEqual(self.mgr.running_name(), "")

    def test_stop_when_idle_returns_empty(self):
        self.assertEqual(self.mgr.stop_local(), "")
        self.assertEqual(self.mgr.running_name(), "")


class TestUpdateLocal(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.ctx = _ctx(self.root)
        self.mgr = self.ctx.services.manager
        self.rec = TunnelRecord(
            name="t1", uuid="a" * 32, domain="dev.example.com", local_port=8088
        )
        self.ctx.config.add_tunnel(self.rec)

    def tearDown(self):
        self.ctx.shutdown()
        shutil.rmtree(self.root, ignore_errors=True)

    def test_update_persists_and_rewrites_config(self):
        with mock.patch.object(self.ctx.cli, "write_config") as write_config:
            updated = self.mgr.update_local(
                self.rec.uuid, domain="new.example.com", local_port=9999, host_header="localhost:8088"
            )
        self.assertEqual(updated.domain, "new.example.com")
        self.assertEqual(updated.local_port, 9999)
        self.assertEqual(self.ctx.config.find_tunnel_by_uuid(self.rec.uuid).domain, "new.example.com")
        write_config.assert_called_once_with(
            self.rec.uuid, "new.example.com", 9999, "localhost:8088"
        )

    def test_update_unknown_uuid_raises(self):
        with self.assertRaises(RuntimeError):
            self.mgr.update_local("f" * 32, domain="x.example.com", local_port=80)

    def test_update_warns_when_running(self):
        """正在运行的隧道改配置后不重启就不会生效，必须提示。"""
        self.ctx.named_process = _FakeProc()
        self.ctx.named_tunnel_name = "t1"
        with mock.patch.object(self.ctx.cli, "write_config"):
            self.mgr.update_local(self.rec.uuid, domain="n.example.com", local_port=1234)
        warns = [e.text for e in self.ctx.log_bus.snapshot() if e.level.value == "WARN"]
        self.assertTrue(any("需要停止后重新启动" in w for w in warns), warns)


class TestManagerUiSource(unittest.TestCase):
    """UI 层结构：按钮存在、状态列存在、弹窗父控件是顶层窗口。"""

    @staticmethod
    def _source() -> str:
        path = (
            Path(__file__).resolve().parent.parent
            / "cftunfun" / "ui" / "tabs" / "tunnel_manager_tab.py"
        )
        return path.read_text(encoding="utf-8")

    def test_control_buttons_exist(self):
        source = self._source()
        for label in ('"启动"', '"停止"', '"编辑"'):
            self.assertIn(label, source)
        for handler in ("_start_local", "_stop_local", "_edit_local"):
            self.assertIn(f"def {handler}", source)

    def test_status_column(self):
        source = self._source()
        self.assertIn('"运行状态"', source)
        self.assertIn("● 运行中", source)

    def test_all_dialogs_parent_to_window(self):
        """MaskDialogBase 按 parent 尺寸铺遮罩；传 self 会挤在标签页里。"""
        source = self._source()
        for line in source.splitlines():
            if "MessageBox(" in line and "self" in line:
                self.assertIn(
                    "self.window()",
                    line,
                    f"弹窗必须以顶层窗口为父控件：{line.strip()}",
                )

    def test_button_state_uses_shared_predicate(self):
        source = self._source()
        self.assertIn("def _sync_local_buttons", source)
        # 三处 setEnabled 都集中在这个方法里
        self.assertGreaterEqual(source.count("self.start_btn.setEnabled"), 1)
        self.assertIn("running_name = self.ctx.services.manager.running_name()", source)


class TestDialogParentsAreWindows(unittest.TestCase):
    """真跑一次：对话框父控件必须是 MainWindow，而不是标签页/底部面板。"""

    @classmethod
    def setUpClass(cls):
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        # 这些用例会真的构造 MainWindow，而它的启动流程包含通道预热与
        # 连通性检测——两者都走网络，检测失败还会 exec() 一个模态框。
        # 不关掉的话 discover 模式会卡死在那个 exec() 上（实测如此）。
        os.environ["CFTUNFUN_NO_WARMUP"] = "1"
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_capability_dialog_centres_on_window(self):
        from cftunfun.core.models import BinaryStatus
        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.core.single_instance import SingleInstance
        from cftunfun.services.context import AppContext
        from cftunfun.ui.main_window import MainWindow

        root = Path(tempfile.mkdtemp())
        ctx = AppContext(PlatformPaths(root))

        class _Caps:
            http_host_header = True
            edge_ip_version = True
            protocol = True
            probed = True
            error = ""

        status = BinaryStatus()
        status.found = True
        status.version = "2026.10.3"
        status.path = r"C:\cloudflared.exe"
        status.capabilities = _Caps()
        ctx.binary_status = status

        win = MainWindow(ctx, SingleInstance())
        win.resize(1200, 900)
        win.show()
        try:
            for _ in range(6):
                self.app.processEvents()
            box = win.bottom_panel._build_capabilities_box()
            box.show()
            for _ in range(6):
                self.app.processEvents()
            self.assertIs(box.parent(), win, "能力探测弹窗的父控件必须是主窗口")
            self.assertGreaterEqual(
                box.height(), win.height() - 4, "遮罩应铺满整个窗口，而不是底部面板"
            )
            box.close()
        finally:
            ctx.shutdown()

    def test_manager_dialogs_parent_to_window(self):
        from cftunfun.core.models import TunnelRecord as TR
        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.core.single_instance import SingleInstance
        from cftunfun.services.context import AppContext
        from cftunfun.ui.main_window import MainWindow

        root = Path(tempfile.mkdtemp())
        ctx = AppContext(PlatformPaths(root))
        ctx.config.add_tunnel(
            TR(name="d", uuid="c" * 32, domain="d.example.com", local_port=8088)
        )
        win = MainWindow(ctx, SingleInstance())
        win.show()
        try:
            for _ in range(6):
                self.app.processEvents()
            tab = win.manager_tab
            tab._render_local()
            tab._on_local_selected(0, 0)
            box = tab._build_edit_box(tab._selected_record)
            box.show()
            for _ in range(6):
                self.app.processEvents()
            self.assertIs(box.parent(), win, "编辑弹窗的父控件必须是主窗口")
            box.close()
        finally:
            ctx.shutdown()


if __name__ == "__main__":
    unittest.main()
