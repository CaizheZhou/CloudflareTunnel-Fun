"""隧道管理按钮状态跟随运行状态（v1.5.3）。

用户反馈：「管理本地隧道的那里，已经启动了则没法再点击启动按钮。已经关闭了
没法再点击关闭按钮」——意思是按钮要跟随真实状态，而不是点了没反应。

三个真实缺陷：
  1. `running_name()` 只看 `named_process is not None`，不看进程是否还活着。
     cloudflared 崩溃退出后句柄仍在，界面永远显示「运行中」、启动按钮永久
     禁用，「停止」点下去 `proc.stop()` 立刻返回——状态卡死。
  2. 选中的隧道已在运行时，「启动」仍可点击，但 `start_local` 发现同名直接
     `return`，用户看到的是「点了没反应」。
  3. 表格重建会清掉用户的选择，每次都弹回第一行。
"""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock


class _FakeProc:
    """可控存活的假进程句柄。"""

    pid = 1234

    def __init__(self, *, running: bool = True) -> None:
        self.running = running
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True
        self.running = False


def _ctx(root: Path):
    from cftunfun.core.platform_paths import PlatformPaths
    from cftunfun.services.context import AppContext

    return AppContext(PlatformPaths(root))


def _record(name: str = "t1"):
    from cftunfun.core.models import TunnelRecord

    return TunnelRecord(
        name=name,
        uuid="11111111-1111-1111-1111-111111111111",
        domain="demo.example.com",
        local_port=8080,
        zone_id="z" * 32,
        created_at="2026-12-27",
    )


class _Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.ctx = _ctx(self.root)
        self.mgr = self.ctx.services.manager

    def tearDown(self):
        try:
            self.ctx.shutdown()
        except Exception:
            pass
        shutil.rmtree(self.root, ignore_errors=True)


class TestRunningNameChecksLiveness(_Base):
    """核心回归：进程死了，状态必须立刻归零。"""

    def test_alive_process_reports_name(self):
        self.ctx.named_process = _FakeProc(running=True)
        self.ctx.named_tunnel_name = "t1"
        self.assertEqual(self.mgr.running_name(), "t1")

    def test_dead_process_reports_empty(self):
        """cloudflared 崩溃后句柄仍在，但不能再报「运行中」。"""
        self.ctx.named_process = _FakeProc(running=False)
        self.ctx.named_tunnel_name = "t1"
        self.assertEqual(self.mgr.running_name(), "", "进程已死时必须报未运行")

    def test_dead_process_clears_state(self):
        self.ctx.named_process = _FakeProc(running=False)
        self.ctx.named_tunnel_name = "t1"
        self.mgr.running_name()
        self.assertIsNone(self.ctx.named_process, "死进程的句柄必须清掉")
        self.assertEqual(self.ctx.named_tunnel_name, "")

    def test_dead_process_notifies_listener(self):
        calls: list[int] = []
        self.mgr.on_running_changed = lambda: calls.append(1)
        self.ctx.named_process = _FakeProc(running=False)
        self.ctx.named_tunnel_name = "t1"
        self.mgr.running_name()
        self.assertEqual(calls, [1], "状态变化必须通知界面刷新")

    def test_no_process_reports_empty(self):
        self.assertEqual(self.mgr.running_name(), "")


class TestStartWithDeadHandle(_Base):
    """句柄还在但进程已死时，启动不能被误判为「已在运行」。"""

    def _patch(self, proc):
        return (
            mock.patch.object(self.ctx, "require_binary", return_value="cloudflared"),
            mock.patch.object(self.ctx.cli, "write_config"),
            mock.patch.object(self.ctx.cli, "run_named_tunnel", return_value=proc),
        )

    def test_restart_after_crash_actually_starts(self):
        """上次的 cloudflared 已崩溃 → 再次启动必须真的拉起新进程。"""
        self.ctx.named_process = _FakeProc(running=False)
        self.ctx.named_tunnel_name = "t1"
        new_proc = _FakeProc(running=True)
        p1, p2, p3 = self._patch(new_proc)
        with p1, p2, p3 as run:
            name = self.mgr.start_local(_record("t1"))
        self.assertEqual(name, "t1")
        self.assertTrue(run.called, "进程已死时必须真的重新启动，而不是静默返回")
        self.assertIs(self.ctx.named_process, new_proc)

    def test_switching_tunnel_stops_previous(self):
        old = _FakeProc(running=True)
        self.ctx.named_process = old
        self.ctx.named_tunnel_name = "old"
        p1, p2, p3 = self._patch(_FakeProc(running=True))
        with p1, p2, p3:
            self.mgr.start_local(_record("new"))
        self.assertTrue(old.stopped, "切换隧道前必须停掉旧的")
        self.assertEqual(self.ctx.named_tunnel_name, "new")


class TestStopOnlyWhenRunning(_Base):
    def test_stop_dead_process_returns_empty(self):
        self.ctx.named_process = _FakeProc(running=False)
        self.ctx.named_tunnel_name = "t1"
        self.assertEqual(self.mgr.stop_local(), "", "没有活着的进程时不应报告停止成功")

    def test_stop_alive_process_works(self):
        proc = _FakeProc(running=True)
        self.ctx.named_process = proc
        self.ctx.named_tunnel_name = "t1"
        self.assertEqual(self.mgr.stop_local(), "t1")
        self.assertTrue(proc.stopped)
        self.assertIsNone(self.ctx.named_process)


class TestExitWatcher(_Base):
    """进程自行退出时，读到输出行要顺手清理状态并通知界面。"""

    def test_watcher_clears_state_when_process_died(self):
        proc = _FakeProc(running=True)
        self.ctx.named_process = proc
        self.ctx.named_tunnel_name = "t1"
        calls: list[int] = []
        self.mgr.on_running_changed = lambda: calls.append(1)

        handler = self.mgr._watch_exit("t1")
        handler("INF 连接已建立")  # 还活着 → 不清理
        self.assertEqual(self.ctx.named_tunnel_name, "t1")
        self.assertEqual(calls, [])

        proc.running = False  # 进程崩了，下一行输出触发清理
        handler("ERR 认证失败")
        self.assertIsNone(self.ctx.named_process)
        self.assertEqual(self.ctx.named_tunnel_name, "")
        self.assertEqual(calls, [1], "退出后必须通知界面")

    def test_watcher_ignores_other_tunnel(self):
        """已被别的隧道取代时，旧监听器不能误清新隧道。"""
        self.ctx.named_process = _FakeProc(running=False)
        self.ctx.named_tunnel_name = "new"
        self.mgr._watch_exit("old")("bye")
        self.assertEqual(self.ctx.named_tunnel_name, "new", "不得误清新隧道的状态")


if __name__ == "__main__":
    unittest.main()
