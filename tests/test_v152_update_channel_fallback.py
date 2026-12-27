"""自动更新下载通道回退回归测试（v1.5.2）。

用户反馈：「自动更新还是不行啊，你能不能测试好在发布」。

根因不是 `UpdateCheckResult.info` 那个属性名（v1.4.5 已修），而是**下载端
没有通道回退**：

  * `probe_channels()` 探测的是 `api.github.com/zen`（几十字节），
    国内环境直连能通过，于是选「直连」；
  * 但同一个直连在拉 67MB 的 Release 资产时被 RST（实测 10054）；
  * 旧的 `download()` 只拼一次 URL、试一次就整单报错，用户永远装不上。

修复：`RouteChoice.candidates()` 给出按优先级排列的通道列表，
`ReleaseClient.download()` / `fetch_latest()` 逐通道重试；校验类错误
（ChecksumError）不重试——换通道只会拿到同样错的内容。
"""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

from cftunfun.infra.net_probe import MIRROR_PREFIXES, ProbeResult, RouteChoice
from cftunfun.infra.update_client import (
    ChecksumError,
    asset_name_for_platform,
    ReleaseClient,
    UpdateError,
    UpdateInfo,
)


def _probe(name: str, ok: bool, prefix: str = "", latency: float = 0.5) -> ProbeResult:
    return ProbeResult(name=name, ok=ok, latency=latency, prefix=prefix)


def _choice(*, direct_ok: bool = True, mirrors: tuple[tuple[str, bool], ...] | None = None) -> RouteChoice:
    """构造通道选择：默认「直连通过、镜像也通过」，即国内常见的误判组合。"""
    if mirrors is None:
        mirrors = ((MIRROR_PREFIXES[0], True), (MIRROR_PREFIXES[1], True))
    direct = _probe("直连", direct_ok)
    mirror_results = [_probe(p.split("//", 1)[-1].strip("/"), ok, p) for p, ok in mirrors]
    ok_mirrors = [m for m in mirror_results if m.ok]
    chosen = ok_mirrors[0] if ok_mirrors else mirror_results[0]
    probes = [direct, *mirror_results]
    # 直连可用 → use_mirror=False，这正是踩坑的那个分支
    return RouteChoice(
        direct=direct,
        mirror=chosen,
        use_mirror=not direct_ok and bool(ok_mirrors),
        reason="test",
        probes=probes,
    )


class TestCandidatesOrder(unittest.TestCase):
    def test_direct_first_when_direct_ok(self):
        """直连通过时直连排第一，但镜像必须留在列表里作为回退。"""
        names = [c[0] for c in _choice().candidates()]
        self.assertIn("GitHub 直连", names)
        self.assertEqual(names[0], "GitHub 直连")
        self.assertGreaterEqual(len(names), 2, "直连通过时也必须保留镜像回退")

    def test_mirror_first_when_direct_down(self):
        cands = _choice(direct_ok=False).candidates()
        self.assertTrue(cands[0][1], "直连不可用时应首选镜像")
        self.assertNotIn(
            "GitHub 直连", [c[0] for c in cands], "直连不可用时不该出现在候选里"
        )

    def test_mirror_first_when_direct_slow(self):
        """直连慢于阈值 → use_mirror=True，镜像排第一。"""
        direct = _probe("直连", True, latency=9.0)
        mirror = _probe("gh-proxy.com", True, MIRROR_PREFIXES[0], latency=1.0)
        choice = RouteChoice(
            direct=direct, mirror=mirror, use_mirror=True, reason="slow",
            probes=[direct, mirror],
        )
        cands = choice.candidates()
        self.assertTrue(cands[0][1])
        self.assertEqual(cands[0][2], MIRROR_PREFIXES[0])

    def test_no_duplicates(self):
        prefixes = [c[2] for c in _choice().candidates()]
        self.assertEqual(len(prefixes), len(set(prefixes)), "候选通道含重复项")

    def test_only_available_channels(self):
        cands = _choice(mirrors=((MIRROR_PREFIXES[0], False), (MIRROR_PREFIXES[1], True))).candidates()
        self.assertNotIn(MIRROR_PREFIXES[0], [c[2] for c in cands], "不可用的镜像不该进候选")
        self.assertIn(MIRROR_PREFIXES[1], [c[2] for c in cands])

    def test_never_empty(self):
        direct = _probe("直连", False)
        choice = RouteChoice(
            direct=direct, mirror=_probe("gh-proxy.com", False), use_mirror=False,
            reason="all down", probes=[direct],
        )
        self.assertTrue(choice.candidates(), "候选列表不得为空（否则无法报错）")


class TestDownloadFallsBack(unittest.TestCase):
    """回归核心：首选通道传输失败必须换通道，而不是整单报错。"""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.client = ReleaseClient()
        self.payload = b"MZ" + b"\x00" * 4096
        import hashlib

        self.info = UpdateInfo(
            version="1.5.2",
            exe_url=(
                "https://github.com/o/r/releases/download/v1.5.2/"
                "cftunfun-windows-x64.exe"
            ),
            exe_size=len(self.payload),
            sha256=hashlib.sha256(self.payload).hexdigest(),
        )

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _resp(self, body: bytes):
        resp = mock.Mock()
        resp.status_code = 200
        resp.iter_content = lambda chunk: iter([body])
        resp.close = mock.Mock()
        return resp

    def test_falls_back_to_mirror_when_direct_resets(self):
        """直连 RST（实测 10054）→ 自动改用镜像并成功。"""
        self.client.route = _choice(direct_ok=True)
        used: list[str] = []

        def fake_get(url, **kwargs):
            used.append(url)
            if not url.startswith(tuple(MIRROR_PREFIXES)):
                raise requests.exceptions.ConnectionError("Connection reset by peer")
            return self._resp(self.payload)

        target = self.root / "cftunfun.exe.new"
        with mock.patch("requests.get", side_effect=fake_get):
            out = self.client.download(self.info, target)
        self.assertTrue(out.is_file(), "回退后应下载成功")
        self.assertEqual(out.read_bytes(), self.payload)
        self.assertGreaterEqual(len(used), 2, "应至少尝试两个通道")
        self.assertTrue(
            used[-1].startswith(MIRROR_PREFIXES), "第二次应改走镜像"
        )

    def test_falls_back_on_timeout(self):
        """实测第二种失败形态：直连读超时（60s 无响应）。"""
        self.client.route = _choice(direct_ok=True)

        def fake_get(url, **kwargs):
            if not url.startswith(tuple(MIRROR_PREFIXES)):
                raise requests.exceptions.Timeout("read timed out")
            return self._resp(self.payload)

        target = self.root / "out.exe.new"
        with mock.patch("requests.get", side_effect=fake_get):
            self.assertTrue(self.client.download(self.info, target).is_file())

    def test_all_channels_fail_raises_with_detail(self):
        self.client.route = _choice(direct_ok=True)

        def fake_get(url, **kwargs):
            raise requests.exceptions.ConnectionError("boom")

        target = self.root / "out.exe.new"
        with mock.patch("requests.get", side_effect=fake_get):
            with self.assertRaises(UpdateError) as ctx:
                self.client.download(self.info, target)
        msg = str(ctx.exception)
        self.assertIn("所有下载通道都失败了", msg)
        self.assertIn("直连", msg, "报错要列出每个通道的失败原因")
        self.assertFalse(target.exists())
        self.assertFalse(target.with_suffix(".new.part").exists(), "不得留 .part")

    def test_checksum_error_does_not_try_other_channels(self):
        """校验失败是安全事件：必须立即中止，不能换通道再试。"""
        self.client.route = _choice(direct_ok=True)
        calls: list[str] = []

        def fake_get(url, **kwargs):
            calls.append(url)
            return self._resp(b"MZtampered")

        target = self.root / "out.exe.new"
        with mock.patch("requests.get", side_effect=fake_get):
            with self.assertRaises(ChecksumError):
                self.client.download(self.info, target)
        self.assertEqual(len(calls), 1, f"校验失败不得换通道重试，实际请求 {calls}")
        self.assertFalse(target.exists())
        self.assertFalse(target.with_suffix(".new.part").exists())

    def test_oversize_aborts_without_retry(self):
        self.client.route = _choice(direct_ok=True)
        calls: list[str] = []

        def fake_get(url, **kwargs):
            calls.append(url)
            return self._resp(self.payload * 3)

        target = self.root / "out.exe.new"
        with mock.patch("requests.get", side_effect=fake_get):
            with self.assertRaises(ChecksumError):
                self.client.download(self.info, target)
        self.assertEqual(len(calls), 1)


class TestFetchLatestFallsBack(unittest.TestCase):
    def test_manifest_read_from_mirror_when_direct_times_out(self):
        """实测：API 直连正常，但按 tag 取 latest.json 直连超时。"""
        client = ReleaseClient()
        client.route = _choice(direct_ok=True)
        # 资产名必须按当前平台生成：CI 在 Ubuntu 上跑，
        # 写死 cftunfun-windows-x64.exe 会让测试只在 Windows 通过。
        asset = asset_name_for_platform()
        manifest = {
            "version": "1.5.2",
            "assets": {
                asset: {
                    "size": 100,
                    "sha256": "a" * 64,
                    "url": "https://github.com/o/r/releases/download/v1.5.2/x.exe",
                }
            },
        }
        api = {"tag_name": "v1.5.2"}

        def fake_get(url, **kwargs):
            resp = mock.Mock()
            resp.status_code = 200
            resp.close = mock.Mock()
            if "api.github.com" in url:
                resp.json.return_value = api
                return resp
            if "latest.json" in url and url.startswith(tuple(MIRROR_PREFIXES)):
                resp.json.return_value = manifest
                return resp
            raise requests.exceptions.Timeout("read timed out")

        with mock.patch("requests.get", side_effect=fake_get):
            info = client.fetch_latest()
        self.assertEqual(info.version, "1.5.2")
        self.assertEqual(info.source, "manifest", "镜像取到清单后应走 manifest 路径")

    def test_api_falls_back_to_mirror(self):
        client = ReleaseClient()
        client.route = _choice(direct_ok=True)
        api = {
            "tag_name": "v1.5.2",
            "body": "",
            "html_url": "https://github.com/o/r/releases/tag/v1.5.2",
            "assets": [
                {
                    "name": asset_name_for_platform(),
                    "size": 100,
                    "digest": "sha256:" + "b" * 64,
                    "browser_download_url": "https://github.com/o/r/x.exe",
                }
            ],
        }

        def fake_get(url, **kwargs):
            if not url.startswith(tuple(MIRROR_PREFIXES)):
                raise requests.exceptions.ConnectionError("blocked")
            resp = mock.Mock()
            resp.status_code = 200
            resp.close = mock.Mock()
            resp.json.return_value = api
            return resp

        with mock.patch("requests.get", side_effect=fake_get):
            info = client.fetch_latest()
        self.assertEqual(info.version, "1.5.2")
        self.assertEqual(info.source, "github-api")


if __name__ == "__main__":
    unittest.main()
