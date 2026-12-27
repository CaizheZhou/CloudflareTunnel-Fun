"""本轮新增功能的单元测试（独立文件，避免与 test_cftunfun.py 的 heredoc 冲突）。"""

from __future__ import annotations

import inspect
import tempfile
import unittest
from pathlib import Path


class TestFailureDiagnosis(unittest.TestCase):
    """cloudflared 失败诊断：429 不能误报为端口问题（用户实测踩到的 bug）。"""

    def test_429_is_rate_limit_not_port(self):
        from cftunfun.core.failure_diagnosis import diagnose

        log = (
            "INF Requesting new quick Tunnel on trycloudflare.com...\n"
            "ERR quick tunnel provisioning failed with status 429"
        )
        result = diagnose(log, port=8880)
        self.assertIsNotNone(result)
        self.assertIn("429", result.title)
        self.assertIn("限流", result.title)
        # 关键断言：不能把 429 说成端口问题
        self.assertNotIn("端口", result.title)
        self.assertIn("命名隧道", result.detail)

    def test_port_problem_detected_from_dial_error(self):
        from cftunfun.core.failure_diagnosis import diagnose

        result = diagnose("ERR dial tcp 127.0.0.1:8880: connect: connection refused", port=8880)
        self.assertIsNotNone(result)
        self.assertIn("源站", result.title)

    def test_unknown_error_returns_none(self):
        from cftunfun.core.failure_diagnosis import diagnose

        self.assertIsNone(diagnose("completely unknown failure", port=8880))

    def test_timeout_and_tls_patterns(self):
        from cftunfun.core.failure_diagnosis import diagnose

        self.assertIn("超时", diagnose("ERR i/o timeout").title)
        self.assertIn("TLS", diagnose("ERR tls handshake failed").title)


class TestPlatformInfo(unittest.TestCase):
    def test_current_platform_detected(self):
        from cftunfun.core import platform_info

        info = platform_info.current()
        self.assertIn(info.os_name, ("windows", "macos", "linux"))
        self.assertIn(
            info.arch,
            (platform_info.ARCH_X64, platform_info.ARCH_ARM64, platform_info.ARCH_X86),
        )
        self.assertIn(info.bits, (32, 64))

    def test_cloudflared_arch_mapping(self):
        from cftunfun.core.platform_info import ARCH_ARM64, ARCH_X64, ARCH_X86, PlatformInfo

        self.assertEqual(PlatformInfo("windows", ARCH_X64, 64).cloudflared_arch, "amd64")
        self.assertEqual(PlatformInfo("windows", ARCH_ARM64, 64).cloudflared_arch, "arm64")
        self.assertEqual(PlatformInfo("windows", ARCH_X86, 32).cloudflared_arch, "386")
        self.assertEqual(PlatformInfo("linux", ARCH_ARM64, 64).cloudflared_arch, "arm64")

    def test_asset_name_matches_platform(self):
        from cftunfun.core import platform_info
        from cftunfun.infra.update_client import asset_name_for_platform

        info = platform_info.current()
        name = asset_name_for_platform()
        if info.os_name == "windows":
            self.assertTrue(name.startswith("cftunfun-windows-"))
            self.assertTrue(name.endswith(".exe"))
        elif info.os_name == "macos":
            self.assertEqual(name, "cftunfun-macos-universal")
        else:
            self.assertTrue(name.startswith("cftunfun-linux-"))


class TestMultiPlatformAssets(unittest.TestCase):
    def test_manifest_picks_platform_asset(self):
        from cftunfun.core import platform_info
        from cftunfun.infra.update_client import _pick_asset

        info = platform_info.current()
        wanted = {
            "windows": f"cftunfun-windows-{info.arch}.exe",
            "macos": "cftunfun-macos-universal",
            "linux": f"cftunfun-linux-{info.arch}",
        }[info.os_name]
        assets = {
            wanted: {"size": 10, "sha256": "a" * 64, "url": "https://github.com/x"},
            "cftunfun.exe": {"size": 20, "sha256": "b" * 64, "url": "https://github.com/y"},
        }
        name, item = _pick_asset(assets)
        self.assertEqual(name, wanted)
        self.assertEqual(item["size"], 10)

    def test_manifest_falls_back_to_generic_name(self):
        from cftunfun.infra.update_client import EXE_NAME, _pick_asset

        assets = {EXE_NAME: {"size": 20, "sha256": "b" * 64, "url": "https://github.com/y"}}
        name, item = _pick_asset(assets)
        self.assertEqual(name, EXE_NAME)
        self.assertIsNotNone(item)


class TestThemeSetting(unittest.TestCase):
    def test_theme_enum_defaults_to_system(self):
        from cftunfun.core.app_settings import AppSettings

        with tempfile.TemporaryDirectory() as tmp:
            settings = AppSettings(Path(tmp) / "settings.json")
            self.assertEqual(settings.get("theme"), "system")

    def test_invalid_theme_falls_back(self):
        from cftunfun.core.app_settings import AppSettings

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text('{"theme": "rainbow"}', encoding="utf-8")
            self.assertEqual(AppSettings(path).get("theme"), "system")

    def test_valid_theme_persists(self):
        from cftunfun.core.app_settings import AppSettings

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            settings = AppSettings(path)
            settings.set("theme", "light")
            self.assertEqual(AppSettings(path).get("theme"), "light")


class TestPortMemory(unittest.TestCase):
    def test_last_port_defaults_to_zero(self):
        from cftunfun.core.app_settings import AppSettings

        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(AppSettings(Path(tmp) / "s.json").get("last_port"), 0)

    def test_last_port_accepts_zero_and_valid_range(self):
        from cftunfun.core.app_settings import AppSettings

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "s.json"
            settings = AppSettings(path)
            settings.set("last_port", 8880)
            self.assertEqual(AppSettings(path).get("last_port"), 8880)
            settings.set("last_port", 0)
            self.assertEqual(AppSettings(path).get("last_port"), 0)
            # 越界回退默认（0）
            settings.set("last_port", 70000)
            self.assertEqual(AppSettings(path).get("last_port"), 0)

    def test_remember_last_inputs_default_on(self):
        from cftunfun.core.app_settings import AppSettings

        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(AppSettings(Path(tmp) / "s.json").get("remember_last_inputs"))


class TestAutostartMinimizeSetting(unittest.TestCase):
    def test_default_on(self):
        from cftunfun.core.app_settings import AppSettings

        with tempfile.TemporaryDirectory() as tmp:
            settings = AppSettings(Path(tmp) / "s.json")
            self.assertTrue(settings.get("autostart_minimize_to_tray"))

    def test_can_be_turned_off(self):
        from cftunfun.core.app_settings import AppSettings

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "s.json"
            AppSettings(path).set("autostart_minimize_to_tray", False)
            self.assertFalse(AppSettings(path).get("autostart_minimize_to_tray"))


class TestDonateParsing(unittest.TestCase):
    def test_parse_sponsors(self):
        from cftunfun.infra.donate_client import _parse_sponsors

        data = {
            "updated": "2026-12-27",
            "sponsors": [
                {"name": "张三", "amount": "¥50", "message": "好用", "date": "2026-12-01"},
                {"name": "匿名", "amount": "¥20"},
                {"name": "", "amount": "¥10"},  # 无名字应被丢弃
            ],
        }
        sponsors = _parse_sponsors(data)
        self.assertEqual(len(sponsors), 2)
        self.assertEqual(sponsors[0].name, "张三")
        self.assertEqual(sponsors[1].name, "匿名")

    def test_parse_garbage_returns_empty(self):
        from cftunfun.infra.donate_client import _parse_sponsors

        self.assertEqual(_parse_sponsors(None), [])
        self.assertEqual(_parse_sponsors({"sponsors": "not-a-list"}), [])


class TestSingleInstanceRegressions(unittest.TestCase):
    def test_socket_name_is_user_scoped(self):
        """回归：socket 名必须按用户区分，否则多用户/多配置目录互相抢占。"""
        from cftunfun.core.single_instance import SOCKET_NAME, socket_name

        name = socket_name()
        self.assertTrue(name.startswith(SOCKET_NAME))
        self.assertGreater(len(name), len(SOCKET_NAME))

    def test_stale_lock_time_is_not_zero(self):
        """回归：setStaleLockTime(0) 会让陈旧锁永久阻塞启动。"""
        from cftunfun.core import single_instance

        source = inspect.getsource(single_instance)
        self.assertNotIn("setStaleLockTime(0)", source)
        self.assertGreater(single_instance.STALE_LOCK_SECONDS, 0)

    def test_instance_name_contains_pid(self):
        import os

        from cftunfun.core.single_instance import instance_name

        self.assertIn(str(os.getpid()), instance_name())


class TestDetectDoesNotBlockGlobalLock(unittest.TestCase):
    """回归：detect 默认不查询最新版本。

    该查询要探测多个镜像（弱网下数秒），曾与本地检测共用全局操作锁，
    导致程序启动后 8 秒内「检查更新」等按钮不可用。
    """

    def test_detect_default_does_not_check_latest(self):
        from unittest import mock

        from cftunfun.core.models import BinaryStatus
        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.services.context import AppContext
        from cftunfun.services.installer_service import InstallerService

        with tempfile.TemporaryDirectory() as tmp:
            ctx = AppContext(PlatformPaths(Path(tmp)))
            service = InstallerService(ctx)
            called = {"latest": False}

            with mock.patch.object(
                ctx.cli, "detect", return_value=BinaryStatus(found=True, version="2026.10.3")
            ), mock.patch.object(
                ctx.cli,
                "fetch_latest_version",
                side_effect=lambda **kw: called.update(latest=True) or "2026.12.2",
            ):
                service.detect()
            self.assertFalse(
                called["latest"], "detect() 默认不应查询最新版本（会长时间占用全局锁）"
            )
            ctx.shutdown()  # 释放日志文件句柄，否则临时目录删不掉

    def test_check_latest_is_separate(self):
        from unittest import mock

        from cftunfun.core.models import BinaryStatus
        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.services.context import AppContext
        from cftunfun.services.installer_service import InstallerService

        with tempfile.TemporaryDirectory() as tmp:
            ctx = AppContext(PlatformPaths(Path(tmp)))
            ctx.binary_status = BinaryStatus(found=True, version="2026.10.3")
            service = InstallerService(ctx)
            with mock.patch.object(ctx.cli, "fetch_latest_version", return_value="2026.12.2"):
                service.check_latest()
            self.assertEqual(ctx.binary_status.latest_version, "2026.12.2")
            self.assertTrue(ctx.binary_status.update_available)
            ctx.shutdown()  # 释放日志文件句柄，否则临时目录删不掉


class TestControllerRejectionRecoversButtons(unittest.TestCase):
    """回归：controller 拒绝操作时必须发出信号，否则界面按钮永久禁用。"""

    def test_rejected_emits_signal(self):

        from cftunfun.core.models import OpState
        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.services.context import AppContext
        from cftunfun.ui.task_runner import OperationController

        with tempfile.TemporaryDirectory() as tmp:
            ctx = AppContext(PlatformPaths(Path(tmp)))
            controller = OperationController(ctx)
            received = []
            controller.rejected.connect(received.append)

            # 人为占用全局锁，模拟「启动检测正在进行」
            ctx.state_lock.acquire()
            try:
                started = controller.run(OpState.REFRESHING, lambda cancel: None)
            finally:
                ctx.state_lock.release()

            self.assertFalse(started)
            self.assertEqual(received, [OpState.REFRESHING])
            ctx.shutdown()  # 释放日志文件句柄，否则临时目录删不掉

    def test_rejection_also_resyncs_state(self):

        from cftunfun.core.models import OpState
        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.services.context import AppContext
        from cftunfun.ui.task_runner import OperationController

        with tempfile.TemporaryDirectory() as tmp:
            ctx = AppContext(PlatformPaths(Path(tmp)))
            controller = OperationController(ctx)
            states = []
            controller.stateChanged.connect(states.append)

            ctx.state_lock.acquire()
            try:
                controller.run(OpState.REFRESHING, lambda cancel: None)
            finally:
                ctx.state_lock.release()

            # 必须补发一次当前状态，让订阅 stateChanged 的页面重算按钮可用性
            self.assertTrue(states, "被拒绝时也应发出 stateChanged 以恢复界面")
            ctx.shutdown()  # 释放日志文件句柄，否则临时目录删不掉


if __name__ == "__main__":
    unittest.main()
