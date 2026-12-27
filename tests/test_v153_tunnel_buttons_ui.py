"""隧道管理按钮状态跟随运行状态（UI 层，v1.5.3）。

用户原话：「管理本地隧道的那里，已经启动了则没法再点击启动按钮。已经关闭了
没法再点击关闭按钮」——按钮要跟随真实状态，不能点了没反应。

这里的断言直接落在按钮的 enabled / text 上，因为那才是用户看到的东西。
"""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class _FakeProc:
    pid = 1234

    def __init__(self, *, running: bool = True) -> None:
        self.running = running
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True
        self.running = False


def _record(name: str = "t1", port: int = 8080):
    from cftunfun.core.models import TunnelRecord

    return TunnelRecord(
        name=name,
        uuid=f"{abs(hash(name)):08x}-1111-1111-1111-111111111111",
        domain=f"{name}.example.com",
        local_port=port,
        zone_id="z" * 32,
        created_at="2026-12-27",
    )


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.services.context import AppContext
        from cftunfun.ui.signals import AppSignals
        from cftunfun.ui.tabs.tunnel_manager_tab import TunnelManagerTab
        from cftunfun.ui.task_runner import OperationController

        self.root = Path(tempfile.mkdtemp())
        self.ctx = AppContext(PlatformPaths(self.root))
        # 写入两条记录，才能测「切换隧道」这类场景
        self.ctx.config.add_tunnel(_record("t1", 8080))
        self.ctx.config.add_tunnel(_record("t2", 9090))
        self.controller = OperationController(self.ctx)
        self.signals = AppSignals()
        self.tab = TunnelManagerTab(self.ctx, self.controller, self.signals)
        self.mgr = self.ctx.services.manager

    def tearDown(self):
        try:
            self.tab.deleteLater()
            self.ctx.shutdown()
        except Exception:
            pass
        shutil.rmtree(self.root, ignore_errors=True)

    def _select(self, name: str) -> None:
        """在表格里选中指定隧道名的那一行。"""
        for row in range(self.tab.local_table.rowCount()):
            item = self.tab.local_table.item(row, 0)
            if item is not None and item.text() == name:
                self.tab.local_table.selectRow(row)
                self.tab._on_local_selected(row, 0)
                return
        self.fail(f"表格里没有 {name}")

    def _pump(self) -> None:
        for _ in range(4):
            self.app.processEvents()


class TestNotRunning(_Base):
    def test_start_enabled_stop_disabled(self):
        self._select("t1")
        self.assertTrue(self.tab.start_btn.isEnabled(), "未运行时应可启动")
        self.assertFalse(self.tab.stop_btn.isEnabled(), "未运行时应禁用停止")
        self.assertEqual(self.tab.start_btn.text(), "启动")

    def test_edit_enabled(self):
        self._select("t1")
        self.assertTrue(self.tab.edit_btn.isEnabled())

    def test_no_selection_all_disabled(self):
        self.tab._selected_record = None
        self.tab._sync_local_buttons()
        self.assertFalse(self.tab.start_btn.isEnabled())
        self.assertFalse(self.tab.stop_btn.isEnabled())
        self.assertFalse(self.tab.edit_btn.isEnabled())


class TestSelectedIsRunning(_Base):
    """核心：选中项正在运行时，启动必须禁用且文案说明原因。"""

    def test_start_disabled_and_labelled(self):
        self.ctx.named_process = _FakeProc(running=True)
        self.ctx.named_tunnel_name = "t1"
        self._select("t1")
        self.assertFalse(self.tab.start_btn.isEnabled(), "运行中不应允许再点启动")
        self.assertEqual(self.tab.start_btn.text(), "运行中")
        self.assertIn("先「停止」再「启动」", self.tab.start_btn.toolTip())

    def test_stop_enabled(self):
        self.ctx.named_process = _FakeProc(running=True)
        self.ctx.named_tunnel_name = "t1"
        self._select("t1")
        self.assertTrue(self.tab.stop_btn.isEnabled(), "运行中应可停止")

    def test_edit_still_allowed(self):
        """运行中也允许编辑，改完由日志提示需重启生效。"""
        self.ctx.named_process = _FakeProc(running=True)
        self.ctx.named_tunnel_name = "t1"
        self._select("t1")
        self.assertTrue(self.tab.edit_btn.isEnabled())

    def test_other_tunnel_not_running_can_start(self):
        """t1 在跑，但选中 t2 时 t2 是可启动的（会先停掉 t1）。"""
        self.ctx.named_process = _FakeProc(running=True)
        self.ctx.named_tunnel_name = "t1"
        self._select("t2")
        self.assertTrue(self.tab.start_btn.isEnabled(), "选中未运行的隧道应可启动")
        self.assertFalse(self.tab.stop_btn.isEnabled(), "停止只对正在运行的那条有效")

    def test_status_column_shows_running(self):
        self.ctx.named_process = _FakeProc(running=True)
        self.ctx.named_tunnel_name = "t1"
        self.tab._render_local()
        for row in range(self.tab.local_table.rowCount()):
            name = self.tab.local_table.item(row, 0).text()
            status = self.tab.local_table.item(row, 5).text()
            if name == "t1":
                self.assertEqual(status, "● 运行中")
            else:
                self.assertEqual(status, "未运行")


class TestProcessDiedSilently(_Base):
    """cloudflared 自己崩了：界面必须回到「可启动」而不是卡在运行中。"""

    def test_dead_process_restores_start_button(self):
        proc = _FakeProc(running=True)
        self.ctx.named_process = proc
        self.ctx.named_tunnel_name = "t1"
        self._select("t1")
        self.assertFalse(self.tab.start_btn.isEnabled())

        proc.running = False  # 进程崩了
        self.tab._sync_local_buttons()

        self.assertTrue(self.tab.start_btn.isEnabled(), "进程已死时启动必须恢复可用")
        self.assertEqual(self.tab.start_btn.text(), "启动")
        self.assertFalse(self.tab.stop_btn.isEnabled(), "没有活进程时可停止必须禁用")
        self.assertIsNone(self.ctx.named_process, "死进程句柄应被清理")

    def test_callback_refreshes_view(self):
        """服务层回调接到 tab 上，状态变化会刷新表格与按钮。

        回调走 Qt 信号而不是直接调方法：`_watch_exit` 在后台 stdout 线程里
        执行，直接改 QTableWidget 属于跨线程操作 GUI。信号会自动排队到 GUI
        线程，所以 emit 之后要 processEvents 才看得到效果。
        """
        proc = _FakeProc(running=True)
        self.ctx.named_process = proc
        self.ctx.named_tunnel_name = "t1"
        self._select("t1")
        self.assertFalse(self.tab.start_btn.isEnabled())

        proc.running = False
        self.mgr._watch_exit("t1")("ERR 认证失败")
        self._pump()
        self.assertTrue(self.tab.start_btn.isEnabled(), "回调后按钮应恢复")

    def test_callback_is_qt_signal_not_direct_call(self):
        """回调必须是信号 emit：后台线程直接改表格会崩。"""
        self.assertEqual(
            self.mgr.on_running_changed,
            self.tab.running_changed_signal.emit,
            "必须接 Signal.emit 才能把刷新排队到 GUI 线程",
        )

    def test_stop_dead_process_keeps_view_consistent(self):
        proc = _FakeProc(running=True)
        self.ctx.named_process = proc
        self.ctx.named_tunnel_name = "t1"
        self._select("t1")
        proc.running = False
        # 停止一个已经死掉的进程：不应报告成功，且按钮回到可启动
        self.assertEqual(self.mgr.stop_local(), "")
        self.tab._sync_local_buttons()
        self.assertTrue(self.tab.start_btn.isEnabled())


class TestSelectionPreserved(_Base):
    def test_selection_survives_rerender(self):
        """刷新表格不能把用户的选择弹回第一行。"""
        self._select("t2")
        self.assertEqual(self.tab._selected_record.name, "t2")
        self.tab._render_local()
        self.assertIsNotNone(self.tab._selected_record)
        self.assertEqual(self.tab._selected_record.name, "t2", "重渲染后应保持原选择")

    def test_falls_back_to_first_when_record_gone(self):
        self._select("t2")
        # remove_tunnel 按 uuid 删，不是按名字
        self.ctx.config.remove_tunnel(self.tab._selected_record.uuid)
        self.tab._render_local()
        self.assertIsNotNone(self.tab._selected_record, "记录消失时应退回第一行而不是留空")
        self.assertEqual(self.tab._selected_record.name, "t1")


if __name__ == "__main__":
    unittest.main()
