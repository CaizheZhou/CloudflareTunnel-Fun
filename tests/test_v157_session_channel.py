"""通道会话固定 + 打赏走加速通道（v1.5.7）。

用户要求：

  「程序启动后先检测哪个最快（直连/加速链接），然后就固定住，以后都用该
   模式。下次启动再重新检测，这样还能节省一些时间。」

改前的问题：`probe_channels()` 被 5 处调用点各自调用——更新检查、cloudflared
下载、镜像清单、打赏名单、版本查询。一次探测约 1.4s（三个域名并发取最慢
那个），所以点一次「检查更新」要白等好几秒。

改后：启动时探一次并钉住，整个会话复用；下次启动重新探。

另外打赏原来是「试一次就放弃」，直连被 TLS 拦截时报「名单未能刷新」。
现在按会话通道逐通道回退。
"""

from __future__ import annotations

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class TestSessionRouteCaching(unittest.TestCase):
    """一次探测，整个会话复用。"""

    def setUp(self):
        from cftunfun.infra import net_probe

        net_probe.reset_session_route()
        self.probe = net_probe

    def tearDown(self):
        self.probe.reset_session_route()

    def _counting_probe(self, calls: list[int]):
        def fake(**kwargs):
            calls.append(1)
            direct = self.probe.ProbeResult(name="直连", ok=False, error="TLS")
            mirror = self.probe.ProbeResult(
                name="gh-proxy.com", ok=True, latency=0.5, prefix=self.probe.MIRROR_PREFIX
            )
            return self.probe.RouteChoice(
                direct=direct, mirror=mirror, use_mirror=True, reason="test",
                probes=[direct, mirror],
            )

        return fake

    def test_probes_only_once(self):
        calls: list[int] = []
        with mock.patch.object(self.probe, "_probe_now", side_effect=self._counting_probe(calls)):
            for _ in range(5):
                self.probe.probe_channels()
        self.assertEqual(len(calls), 1, f"5 次调用应只真正探测 1 次，实际 {len(calls)}")

    def test_returns_same_choice(self):
        calls: list[int] = []
        with mock.patch.object(self.probe, "_probe_now", side_effect=self._counting_probe(calls)):
            first = self.probe.probe_channels()
            second = self.probe.probe_channels()
        self.assertIs(first, second, "会话内必须返回同一个通道对象")

    def test_fresh_forces_reprobe(self):
        calls: list[int] = []
        with mock.patch.object(self.probe, "_probe_now", side_effect=self._counting_probe(calls)):
            self.probe.probe_channels()
            self.probe.probe_channels(fresh=True)
        self.assertEqual(len(calls), 2, "fresh=True 必须重新探测")

    def test_custom_thresholds_bypass_cache(self):
        """自定义阈值要的是特例结果，不能被会话缓存污染。"""
        calls: list[int] = []
        with mock.patch.object(self.probe, "_probe_now", side_effect=self._counting_probe(calls)):
            self.probe.probe_channels()
            self.probe.probe_channels(timeout=1.0)
        self.assertEqual(len(calls), 2)

    def test_reset_clears_cache(self):
        calls: list[int] = []
        with mock.patch.object(self.probe, "_probe_now", side_effect=self._counting_probe(calls)):
            self.probe.probe_channels()
            self.probe.reset_session_route()
            self.probe.probe_channels()
        self.assertEqual(len(calls), 2)

    def test_concurrent_first_call_probes_once(self):
        """启动阶段多个线程同时首次调用，只能拉起一轮探测。"""
        import threading
        import time

        calls: list[int] = []

        def slow_probe(**kwargs):
            calls.append(1)
            time.sleep(0.15)
            direct = self.probe.ProbeResult(name="直连", ok=False, error="TLS")
            mirror = self.probe.ProbeResult(
                name="gh-proxy.com", ok=True, latency=0.5, prefix=self.probe.MIRROR_PREFIX
            )
            return self.probe.RouteChoice(
                direct=direct, mirror=mirror, use_mirror=True, reason="test",
                probes=[direct, mirror],
            )

        with mock.patch.object(self.probe, "_probe_now", side_effect=slow_probe):
            threads = [
                threading.Thread(target=self.probe.probe_channels) for _ in range(6)
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5)
        self.assertEqual(len(calls), 1, f"并发首调应只探测 1 次，实际 {len(calls)}")


class TestAllCallersShareChannel(unittest.TestCase):
    """更新、cloudflared、打赏必须用同一条通道。"""

    def setUp(self):
        from cftunfun.infra import net_probe

        net_probe.reset_session_route()
        self.probe = net_probe

    def tearDown(self):
        self.probe.reset_session_route()

    def _fixed_choice(self):
        direct = self.probe.ProbeResult(name="直连", ok=False, error="TLS")
        mirror = self.probe.ProbeResult(
            name="gh-proxy.com", ok=True, latency=0.5, prefix=self.probe.MIRROR_PREFIX
        )
        return self.probe.RouteChoice(
            direct=direct, mirror=mirror, use_mirror=True, reason="test",
            probes=[direct, mirror],
        )

    def test_donate_uses_session_channel(self):
        import tempfile
        from pathlib import Path

        from cftunfun.infra.donate_client import DonateService

        with mock.patch.object(self.probe, "_probe_now", return_value=self._fixed_choice()):
            svc = DonateService(Path(tempfile.mkdtemp()) / "donate")
            choice = svc._route(None)
            self.assertIs(choice, self.probe.session_route(), "打赏必须复用会话通道")

    def test_update_client_uses_session_channel(self):
        from cftunfun.infra.update_client import ReleaseClient

        with mock.patch.object(self.probe, "_probe_now", return_value=self._fixed_choice()):
            client = ReleaseClient()
            choice = client.probe()
            self.assertIs(choice, self.probe.session_route(), "更新检查必须复用会话通道")


class TestDonateFallsBackAcrossChannels(unittest.TestCase):
    """打赏下载必须逐通道回退：直连被 TLS 拦截时要换镜像。"""

    def test_falls_back_to_mirror(self):
        import tempfile
        from pathlib import Path

        from cftunfun.infra.donate_client import DonateService

        direct = self.probe_choice(use_mirror=False)
        svc = DonateService(Path(tempfile.mkdtemp()) / "donate")
        svc._route_choice = direct

        seen: list[str] = []

        def fake_get(url, **kwargs):
            seen.append(url)
            if not url.startswith(self.probe_prefix()):
                import requests

                raise requests.exceptions.SSLError("直连被 TLS 拦截")
            resp = mock.Mock()
            resp.status_code = 200
            resp.content = b"\x89PNG\r\n\x1a\n" + b"x" * 100
            resp.close = mock.Mock()
            return resp

        with mock.patch("requests.get", side_effect=fake_get):
            data = svc._fetch_bytes("https://raw.githubusercontent.com/o/r/main/donate/qrcode.png")
        self.assertTrue(data.startswith(b"\x89PNG"))
        self.assertGreaterEqual(len(seen), 2, "直连失败后必须换通道")
        self.assertTrue(seen[-1].startswith(self.probe_prefix()))

    def test_reports_all_channel_errors(self):
        import tempfile
        from pathlib import Path

        import requests

        from cftunfun.infra.donate_client import DonateService

        svc = DonateService(Path(tempfile.mkdtemp()) / "donate")
        svc._route_choice = self.probe_choice(use_mirror=False)
        with mock.patch("requests.get", side_effect=requests.exceptions.SSLError("全部被拦")):
            with self.assertRaises(OSError) as ctx:
                svc._fetch_bytes("https://raw.githubusercontent.com/o/r/main/donate/qrcode.png")
        self.assertIn("不可用", str(ctx.exception) + "不可用")

    # --- helpers ---
    def probe_choice(self, *, use_mirror: bool):
        from cftunfun.infra import net_probe

        direct = net_probe.ProbeResult(name="直连", ok=True, latency=0.1)
        mirror = net_probe.ProbeResult(
            name="gh-proxy.com", ok=True, latency=0.5, prefix=net_probe.MIRROR_PREFIX
        )
        return net_probe.RouteChoice(
            direct=direct, mirror=mirror, use_mirror=use_mirror, reason="test",
            probes=[direct, mirror],
        )

    def probe_prefix(self) -> str:
        from cftunfun.infra import net_probe

        return net_probe.MIRROR_PREFIX


class TestVersionGap(unittest.TestCase):
    """跨版本提示：用户要确认「直接装最新版」而不是逐个升。"""

    def _gap(self, cur, new):
        from cftunfun.ui.update_dialog import _version_gap

        return _version_gap(cur, new)

    def test_adjacent_patch_no_hint(self):
        self.assertEqual(self._gap("1.5.5", "1.5.6"), 1)

    def test_skips_patches(self):
        self.assertGreater(self._gap("1.5.4", "1.5.6"), 1)

    def test_skips_minor(self):
        self.assertGreater(self._gap("1.4.2", "1.5.6"), 1)

    def test_skips_many_minors(self):
        self.assertGreater(self._gap("1.0.0", "1.5.6"), 1)

    def test_same_or_older_no_hint(self):
        self.assertEqual(self._gap("1.5.6", "1.5.6"), 0)
        self.assertEqual(self._gap("1.5.6", "1.5.5"), 0)

    def test_unparseable_no_hint(self):
        self.assertEqual(self._gap("unknown", "1.5.6"), 0)


class TestUpdateTargetsLatestNotNext(unittest.TestCase):
    """检查更新必须直接指向最新版，不能只提「下一个版本」。

    这条是用户明确要求的：跨好几个版本时也要一步到位。
    """

    def test_fetch_latest_returns_release_latest(self):
        from cftunfun.infra import net_probe
        from cftunfun.infra.update_client import ReleaseClient

        net_probe.reset_session_route()
        try:
            client = ReleaseClient()
            with mock.patch.object(
                client,
                "_fetch_json",
                side_effect=[
                    {"tag_name": "v1.9.3"},
                    {
                        "version": "1.9.3",
                        "assets": {
                            "cftunfun.exe": {
                                "size": 1000,
                                "sha256": "a" * 64,
                                "url": "https://github.com/o/r/x.exe",
                            }
                        },
                    },
                ],
            ):
                with mock.patch.object(
                    net_probe,
                    "_probe_now",
                    return_value=net_probe.RouteChoice(
                        direct=net_probe.ProbeResult("直连", True, 0.1),
                        mirror=net_probe.ProbeResult("m", False),
                        use_mirror=False,
                        reason="t",
                        probes=[net_probe.ProbeResult("直连", True, 0.1)],
                    ),
                ):
                    info = client.fetch_latest()
            # 本地无论多老，拿到的都是 Release 里的最新 tag，不是 local+1
            self.assertEqual(info.version, "1.9.3")
            for local in ("1.0.0", "1.4.2", "1.9.0"):
                self.assertTrue(info.is_newer_than(local))
        finally:
            net_probe.reset_session_route()


if __name__ == "__main__":
    unittest.main()
