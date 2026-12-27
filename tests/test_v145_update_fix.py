"""自动更新检查回归测试（v1.4.5）。

用户报告：日志出现
    [ERROR] 结果处理异常：'UpdateCheckResult' object has no attribute 'info'
且更新对话框不弹出。

根因：UpdateCheckResult 的字段叫 `latest`，而 update_dialog.py 三处读取
`result.info`。这个错配从 v1.3.0 引入自动更新时就存在，一直没被发现，因为
OperationController 只把回调异常写进日志——界面表现为「点了没反应」。

这里做两件事：
  1. 断言 UpdateCheckResult 的字段名与 UI 实际读取的字段一致；
  2. 用真跑一次 UpdatePanel.check 的方式覆盖整条回调路径，而不是只看源码文本。
"""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from cftunfun.core.models import OpState
from cftunfun.services.update_service import UpdateCheckResult


class TestUpdateCheckResultFields(unittest.TestCase):
    def test_field_is_named_latest(self):
        fields = set(UpdateCheckResult.__dataclass_fields__)
        self.assertEqual(fields, {"current", "latest", "update_available", "route", "packaged"})
        self.assertNotIn("info", fields, "UI 曾读取 result.info，该字段并不存在")


class TestUpdateDialogReadsRightField(unittest.TestCase):
    """源码层面：update_dialog.py 不得再出现 result.info。"""

    @staticmethod
    def _source() -> str:
        path = Path(__file__).resolve().parent.parent / "cftunfun" / "ui" / "update_dialog.py"
        return path.read_text(encoding="utf-8")

    def test_no_result_info_access(self):
        source = self._source()
        self.assertNotIn("result.info", source, "UpdateCheckResult 没有 info 字段")
        self.assertIn("result.latest", source)

    def test_open_dialog_uses_latest(self):
        source = self._source()
        start = source.index("def _open_dialog")
        end = source.index("class _ProgressBridge")
        block = source[start:end]
        self.assertIn("info = result.latest", block)
        self.assertNotIn("result.info", block)


def _fake_result(latest_version: str, *, available: bool):
    """构造 UpdateCheckResult 替身，彻底不碰网络。

    原用例只 mock 了 current_version，check() 仍会真实探测通道并拉取
    GitHub Release；网络抖动或限流时用例会间歇失败（实测出现过一次）。
    """
    from cftunfun.infra.net_probe import ProbeResult, RouteChoice
    from cftunfun.infra.update_client import UpdateInfo

    direct = ProbeResult(name="直连", ok=True, latency=0.5)
    mirror = ProbeResult(name="gh-proxy.com", ok=True, latency=0.8, prefix="https://gh-proxy.com/")
    route = RouteChoice(direct=direct, mirror=mirror, use_mirror=False, reason="", probes=[direct])
    info = UpdateInfo(
        version=latest_version,
        notes="",
        exe_url="",
        exe_size=0,
        sha256="0" * 64,
        page_url="",
        channel="直连",
        source="manifest",
    )
    return UpdateCheckResult(
        current="1.0.0",
        latest=info,
        update_available=available,
        route=route,
        packaged=False,
    )


class TestUpdatePanelCallbackPath(unittest.TestCase):
    """真跑 check()，覆盖 work → on_success → _open_dialog 全链路。"""

    @classmethod
    def setUpClass(cls):
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _panel(self, controller):
        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.services.context import AppContext
        from cftunfun.ui.update_dialog import UpdatePanel

        ctx = AppContext(PlatformPaths())
        return UpdatePanel(ctx, controller), ctx

    def _sync_controller(self):
        """同步 controller：work 立即返回，on_success 同步执行，异常向上抛。"""

        from PySide6.QtCore import QObject, Signal

        class _Ctrl(QObject):
            stateChanged = Signal(object)
            rejected = Signal(object)
            callback_failed = Signal(str)

            def __init__(self):
                super().__init__()
                self.raised: list[BaseException] = []

            def run(self, state, func, *, on_success=None, on_error=None):
                try:
                    result = func(None)
                except Exception as exc:  # noqa: BLE001
                    if on_error:
                        on_error(str(exc))
                    return True
                if on_success:
                    try:
                        on_success(result)
                    except Exception as exc:  # noqa: BLE001
                        self.raised.append(exc)
                return True

        return _Ctrl()

    def test_update_available_opens_dialog_without_attribute_error(self):
        ctrl = self._sync_controller()
        panel, ctx = self._panel(ctrl)
        try:
            opened: list[str] = []
            with mock.patch.object(
                type(panel), "_open_dialog", lambda self, r: opened.append(r.latest.version)
            ), mock.patch.object(
                ctx.services.update, "check", lambda **kw: _fake_result("9.9.9", available=True)
            ):
                panel.check(silent=True)
                for _ in range(4):
                    self.app.processEvents()
            self.assertEqual(ctrl.raised, [], f"回调抛异常：{ctrl.raised}")
            self.assertEqual(len(opened), 1, "发现新版本时必须弹出更新对话框")
        finally:
            ctx.shutdown()

    def test_no_update_shows_latest(self):
        ctrl = self._sync_controller()
        panel, ctx = self._panel(ctrl)
        try:
            with mock.patch.object(
                ctx.services.update, "check", lambda **kw: _fake_result("1.0.0", available=False)
            ):
                panel.check(silent=True)
                for _ in range(4):
                    self.app.processEvents()
            self.assertEqual(ctrl.raised, [])
            self.assertIn("已是最新版本", panel.status.text())
        finally:
            ctx.shutdown()


class TestCallbackFailureIsVisible(unittest.TestCase):
    """回调崩了必须可见，否则界面表现为「点了没反应」。"""

    @staticmethod
    def _source() -> str:
        path = Path(__file__).resolve().parent.parent / "cftunfun" / "ui" / "task_runner.py"
        return path.read_text(encoding="utf-8")

    def test_signal_emitted_on_callback_error(self):
        source = self._source()
        self.assertIn("callback_failed", source)
        start = source.index("if on_success:")
        end = source.index("thread.succeeded.connect")
        block = source[start:end]
        self.assertIn("self.callback_failed.emit", block)

    def test_main_window_surfaces_it(self):
        path = Path(__file__).resolve().parent.parent / "cftunfun" / "ui" / "main_window.py"
        source = path.read_text(encoding="utf-8")
        self.assertIn("self.controller.callback_failed.connect", source)
        self.assertIn("def _on_callback_failed", source)

    def test_controller_emits_on_broken_callback(self):
        import time

        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.services.context import AppContext
        from cftunfun.ui.task_runner import OperationController

        ctx = AppContext(PlatformPaths())
        ctrl = OperationController(ctx)
        messages: list[str] = []
        ctrl.callback_failed.connect(messages.append)
        try:
            ctrl.run(
                OpState.REFRESHING,
                lambda cancel: "ok",
                on_success=lambda r: (_ for _ in ()).throw(AttributeError("boom")),
            )
            # 工作线程跑完后信号要跨线程投递回主线程，固定次数的 processEvents
            # 在慢机器上会漏；用截止时间轮询
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline and not messages:
                app.processEvents()
                time.sleep(0.02)
            self.assertTrue(messages, "回调异常未发出 callback_failed")
            self.assertIn("界面更新失败", messages[0])
            self.assertIn("boom", messages[0])
        finally:
            ctrl.shutdown(timeout_ms=2000)
            ctx.shutdown()


if __name__ == "__main__":
    unittest.main()
