"""cloudflared 仓库镜像回归测试（v1.5.0）。

用户反馈：「始终没法更新 cloudflare 网关」。

根因两层：
  1. `_download_binary` 直接 requests.get(github.com)，从不走加速通道 ——
     直连在国内被 TLS 拦截，所以「一键更新网关」永远失败（实测确认）。
  2. 即使走第三方加速前缀，那也不是可靠依赖。改为把官方二进制镜像到
     本仓库的 `cloudflared` Release，下载路径与程序自身更新完全一致。

本文件覆盖：通道改写、资产名映射、清单解析、SHA256/大小校验、
以及「校验不过必须删文件」这条硬约束。
"""

from __future__ import annotations

import hashlib
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cftunfun.core.platform_info import PlatformInfo
from cftunfun.infra.cloudflared_mirror import (
    MIRROR_MANIFEST,
    MIRROR_TAG,
    CloudflaredMirror,
    MirrorAsset,
    MirrorManifest,
    mirror_asset_name,
    official_asset_name,
)

WIN_X64 = PlatformInfo(os_name="windows", arch="x64", bits=64)
WIN_ARM = PlatformInfo(os_name="windows", arch="arm64", bits=64)
WIN_X86 = PlatformInfo(os_name="windows", arch="x86", bits=32)
LIN_X64 = PlatformInfo(os_name="linux", arch="x64", bits=64)
LIN_ARM = PlatformInfo(os_name="linux", arch="arm64", bits=64)
MAC_ARM = PlatformInfo(os_name="macos", arch="arm64", bits=64)
LIN_UNKNOWN = PlatformInfo(os_name="linux", arch="unknown", bits=32)


class TestAssetNameMapping(unittest.TestCase):
    def test_mirror_names(self):
        self.assertEqual(mirror_asset_name(WIN_X64), "cloudflared-windows-x64.exe")
        self.assertEqual(mirror_asset_name(WIN_ARM), "cloudflared-windows-arm64.exe")
        self.assertEqual(mirror_asset_name(WIN_X86), "cloudflared-windows-x86.exe")
        self.assertEqual(mirror_asset_name(LIN_X64), "cloudflared-linux-x64")
        self.assertEqual(mirror_asset_name(LIN_ARM), "cloudflared-linux-arm64")
        self.assertEqual(mirror_asset_name(MAC_ARM), "cloudflared-macos-arm64.tgz")
        self.assertEqual(mirror_asset_name(LIN_UNKNOWN), "", "未知架构无镜像资产")

    def test_official_names(self):
        self.assertEqual(official_asset_name(WIN_X64), "cloudflared-windows-amd64.exe")
        self.assertEqual(official_asset_name(LIN_ARM), "cloudflared-linux-arm64")
        self.assertEqual(official_asset_name(MAC_ARM), "cloudflared-darwin-arm64.tgz")

    def test_windows_arm64_uses_x64(self):
        """官方从未发布 windows-arm64；ARM 设备用 x64 版本（Win11 ARM 可仿真）。

        实测 2026.12.2 的资产只有 windows-386 与 windows-amd64。
        """
        self.assertEqual(official_asset_name(WIN_ARM), "cloudflared-windows-amd64.exe")

    def test_workflow_map_matches_code(self):
        """镜像 workflow 的 MAP 与代码映射表必须一致，否则下载 404。"""
        workflow = (
            Path(__file__).resolve().parent.parent
            / ".github" / "workflows" / "mirror-cloudflared.yml"
        ).read_text(encoding="utf-8")
        for info in (WIN_X64, WIN_ARM, WIN_X86, LIN_X64, LIN_ARM, MAC_ARM):
            name = mirror_asset_name(info)
            self.assertIn(name, workflow, f"workflow 缺少资产 {name}")


class TestManifestParsing(unittest.TestCase):
    def _resp(self, status: int, payload):
        resp = mock.Mock()
        resp.status_code = status
        resp.json.return_value = payload
        resp.close = mock.Mock()
        return resp

    def test_parses_assets_and_urls(self):
        payload = {
            "version": "2026.12.2",
            "upstream_tag": "2026.12.2",
            "assets": {
                "cloudflared-windows-x64.exe": {"size": 56006800, "sha256": "a" * 64},
            },
        }
        mirror = CloudflaredMirror()
        with mock.patch("requests.get", return_value=self._resp(200, payload)):
            manifest = mirror.fetch()
        self.assertEqual(manifest.version, "2026.12.2")
        asset = manifest.assets["cloudflared-windows-x64.exe"]
        self.assertEqual(asset.size, 56006800)
        self.assertEqual(asset.sha256, "a" * 64)
        # URL 固定按 tag 拼，避免 latest/download 的 CDN 缓存
        self.assertIn(f"/releases/download/{MIRROR_TAG}/", asset.url)
        self.assertTrue(asset.url.endswith("cloudflared-windows-x64.exe"))

    def test_404_returns_empty_manifest(self):
        mirror = CloudflaredMirror()
        with mock.patch("requests.get", return_value=self._resp(404, {})):
            manifest = mirror.fetch()
        self.assertEqual(manifest.assets, {})

    def test_bad_json_returns_empty(self):
        resp = mock.Mock()
        resp.status_code = 200
        resp.json.side_effect = ValueError("bad")
        resp.close = mock.Mock()
        mirror = CloudflaredMirror()
        with mock.patch("requests.get", return_value=resp):
            manifest = mirror.fetch()
        self.assertEqual(manifest.version, "")

    def test_network_error_returns_empty(self):
        import requests

        mirror = CloudflaredMirror()
        with mock.patch("requests.get", side_effect=requests.exceptions.SSLError("boom")):
            manifest = mirror.fetch()
        self.assertEqual(manifest.assets, {})


class TestPickFallsBackToOfficial(unittest.TestCase):
    def test_uses_mirror_when_available(self):
        mirror = CloudflaredMirror()
        manifest = MirrorManifest(
            version="2026.12.2",
            assets={
                "cloudflared-windows-x64.exe": MirrorAsset(
                    name="cloudflared-windows-x64.exe",
                    url="https://github.com/o/r/releases/download/cloudflared/x.exe",
                    size=56006800,
                    sha256="b" * 64,
                )
            },
        )
        with mock.patch.object(mirror, "fetch", return_value=manifest):
            asset = mirror.pick(WIN_X64)
        self.assertEqual(asset.source, "mirror")
        self.assertEqual(asset.size, 56006800)

    def test_win_arm64_prefers_x64_mirror_asset(self):
        manifest = MirrorManifest(
            version="2026.12.2",
            assets={
                "cloudflared-windows-x64.exe": MirrorAsset(
                    name="cloudflared-windows-x64.exe",
                    url="https://github.com/o/r/releases/download/cloudflared/x.exe",
                    size=56006800,
                )
            },
        )
        self.assertIs(manifest.get(WIN_ARM).name, "cloudflared-windows-x64.exe")

    def test_falls_back_when_asset_missing(self):
        """镜像里没有当前平台的资产时回退官方，不能让用户装不上。"""
        mirror = CloudflaredMirror()
        with mock.patch.object(mirror, "fetch", return_value=MirrorManifest()):
            asset = mirror.pick(LIN_UNKNOWN)
        self.assertEqual(asset.source, "official")
        self.assertIn("cloudflare/cloudflared/releases/latest/download/", asset.url)


class TestDownloadUsesMirrorChannel(unittest.TestCase):
    """回归核心：下载必须走通道选择，不能直接打 github.com。

    不要断言「URL 里必须含 gh-proxy」——GitHub Actions 在海外，直连可用时
    通道探测会选直连，那个断言在 CI 上必然失败（这里踩过一次）。
    显式打桩探测结果，两个分支都覆盖。
    """

    URL = (
        "https://github.com/cloudflare/cloudflared/releases/latest/download/"
        "cloudflared-windows-amd64.exe"
    )

    def _cli(self, root: Path):
        from cftunfun.core.log_bus import LogBus
        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.infra.cloudflared_cli import CloudflaredCli
        from cftunfun.infra.process_runner import ProcessRunner

        bus = LogBus()
        return CloudflaredCli(ProcessRunner(bus), PlatformPaths(root), bus), bus

    def _choice(self, *, use_mirror: bool):
        from cftunfun.infra.net_probe import MIRROR_PREFIX, ProbeResult, RouteChoice

        # 直连始终标为「可用」：国内真实情况就是小请求（探测）能通、
        # 大文件下载被掐。回退逻辑正是为这个场景设计的。
        direct = ProbeResult(name="直连", ok=True, latency=0.1)
        mirror = ProbeResult(
            name="gh-proxy.com", ok=True, latency=0.5, prefix=MIRROR_PREFIX
        )
        return RouteChoice(
            direct=direct,
            mirror=mirror,
            use_mirror=use_mirror,
            reason="test",
            probes=[direct, mirror],
        )

    def _run_with_route(self, *, use_mirror: bool):
        from cftunfun.infra.net_probe import MIRROR_PREFIX

        root = Path(tempfile.mkdtemp())
        used: list[str] = []
        payload = b"MZ" + b"\x00" * 100
        try:
            cli, _bus = self._cli(root)
            target = root / "cloudflared.exe"

            def fake_stream(candidate, dest, cancel=None):
                used.append(candidate)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(payload)

            with mock.patch.object(cli, "_stream_to", side_effect=fake_stream),                  mock.patch(
                     "cftunfun.infra.net_probe.probe_channels",
                     return_value=self._choice(use_mirror=use_mirror),
                 ):
                cli._download_binary(self.URL, target)
            self.assertTrue(target.exists(), "下载应成功")
        finally:
            shutil.rmtree(root, ignore_errors=True)
        return used, MIRROR_PREFIX

    def test_prefers_mirror_when_probe_says_so(self):
        used, prefix = self._run_with_route(use_mirror=True)
        self.assertTrue(used, "没有发生下载")
        self.assertTrue(used[0].startswith(prefix), f"首选不是镜像：{used[0]}")

    def test_uses_direct_when_available(self):
        used, _prefix = self._run_with_route(use_mirror=False)
        self.assertTrue(used)
        self.assertEqual(used[0], self.URL, "直连可用时应先试直连")

    def test_first_channel_failure_falls_back(self):
        """首选通道失败必须换下一个通道，而不是直接放弃。"""
        from cftunfun.infra.process_runner import ProcessError

        root = Path(tempfile.mkdtemp())
        used: list[str] = []
        payload = b"MZok"
        try:
            cli, _bus = self._cli(root)
            target = root / "cloudflared.exe"

            def flaky_stream(candidate, dest, cancel=None):
                used.append(candidate)
                if len(used) == 1:
                    raise ProcessError("模拟首个通道失败")
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(payload)

            with mock.patch.object(cli, "_stream_to", side_effect=flaky_stream),                  mock.patch(
                     "cftunfun.infra.net_probe.probe_channels",
                     return_value=self._choice(use_mirror=True),
                 ):
                cli._download_binary(self.URL, target)
            self.assertGreaterEqual(len(used), 2, "首个通道失败后应重试其它通道")
            self.assertTrue(target.exists())
        finally:
            shutil.rmtree(root, ignore_errors=True)


class TestVerifyDownload(unittest.TestCase):
    def _cli(self, root: Path):
        from cftunfun.core.log_bus import LogBus
        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.infra.cloudflared_cli import CloudflaredCli
        from cftunfun.infra.process_runner import ProcessRunner

        bus = LogBus()
        return CloudflaredCli(ProcessRunner(bus), PlatformPaths(root), bus)

    def test_accepts_matching(self):
        root = Path(tempfile.mkdtemp())
        try:
            cli = self._cli(root)
            f = root / "bin"
            data = b"MZhello"
            f.write_bytes(data)
            digest = hashlib.sha256(data).hexdigest()
            cli._verify_download(f, len(data), digest)  # 不抛即通过
            self.assertTrue(f.exists())
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_rejects_wrong_sha_and_deletes_file(self):
        """校验失败必须删除文件——绝不能让坏二进制留在磁盘上。"""
        from cftunfun.infra.process_runner import ProcessError

        root = Path(tempfile.mkdtemp())
        try:
            cli = self._cli(root)
            f = root / "bin"
            f.write_bytes(b"MZhello")
            with self.assertRaises(ProcessError):
                cli._verify_download(f, 0, "0" * 64)
            self.assertFalse(f.exists(), "校验失败的文件必须删除")
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_rejects_wrong_size(self):
        from cftunfun.infra.process_runner import ProcessError

        root = Path(tempfile.mkdtemp())
        try:
            cli = self._cli(root)
            f = root / "bin"
            f.write_bytes(b"MZhello")
            with self.assertRaises(ProcessError):
                cli._verify_download(f, 99999, "")
            self.assertFalse(f.exists())
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_sha_compare_is_case_insensitive(self):
        root = Path(tempfile.mkdtemp())
        try:
            cli = self._cli(root)
            f = root / "bin"
            data = b"MZx"
            f.write_bytes(data)
            digest = hashlib.sha256(data).hexdigest().upper()
            cli._verify_download(f, len(data), digest)
            self.assertTrue(f.exists())
        finally:
            shutil.rmtree(root, ignore_errors=True)


class TestWorkflowExists(unittest.TestCase):
    def test_mirror_workflow_present(self):
        path = (
            Path(__file__).resolve().parent.parent
            / ".github" / "workflows" / "mirror-cloudflared.yml"
        )
        self.assertTrue(path.exists(), "缺少镜像 workflow")
        text = path.read_text(encoding="utf-8")
        self.assertIn(MIRROR_MANIFEST, text, "workflow 必须生成清单")
        self.assertIn("sha256sum", text, "workflow 必须计算哈希")
        self.assertIn("workflow_dispatch", text, "需要能手动触发")


if __name__ == "__main__":
    unittest.main()
