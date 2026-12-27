"""打赏收款码回归测试（v1.4.9）。

用户反馈：「把打赏码弄好」。

两个真实缺陷：
  1. donate/qrcode.png 从未提交到仓库 —— 程序从 GitHub 拉取时 404，
     关于页一直显示「暂无收款码」。
  2. 拉取走 raw.githubusercontent.com，而 resolve_url 的镜像白名单只含
     github.com / api.github.com —— 该域名在国内同样被 TLS 拦截，
     且不会走加速镜像，即使文件存在也拉不到。
"""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestQrFileInRepo(unittest.TestCase):
    def test_file_exists(self):
        path = REPO_ROOT / "donate" / "qrcode.png"
        self.assertTrue(path.exists(), "donate/qrcode.png 必须存在于仓库")

    def test_is_real_png(self):
        """扩展名是 .png，内容也必须是 PNG。

        原始素材是 JPEG 却命名成 .png：Qt 按内容解码能读，但浏览器/HTTP
        会按 Content-Type: image/png 处理，实际是 JPEG 数据。
        """
        data = (REPO_ROOT / "donate" / "qrcode.png").read_bytes()
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n", "必须是真正的 PNG")

    def test_size_reasonable(self):
        """收款码不能过大——每次打开关于页都要下载。"""
        size = (REPO_ROOT / "donate" / "qrcode.png").stat().st_size
        self.assertLess(size, 500 * 1024, f"收款码 {size} 字节偏大")
        self.assertGreater(size, 1024, "收款码文件异常小")

    def test_has_quiet_zone(self):
        """扫码器需要码周围的静区（纯白边），否则容易识别失败。"""
        from PySide6.QtGui import QImage

        path = REPO_ROOT / "donate" / "qrcode.png"
        img = QImage(str(path))
        self.assertFalse(img.isNull())
        # 四个角必须是白的：裁剪过紧的码角上会是黑码点
        for x, y in ((0, 0), (img.width() - 1, 0), (0, img.height() - 1)):
            color = img.pixelColor(x, y)
            self.assertGreater(
                color.lightness(), 240, f"({x},{y}) 不是白色，缺少静区"
            )


class TestMirrorAllowsRawDomain(unittest.TestCase):
    """raw.githubusercontent.com 必须能走加速镜像。"""

    def test_resolve_url_mirrors_raw(self):
        from cftunfun.infra.net_probe import resolve_url

        raw = "https://raw.githubusercontent.com/o/r/main/donate/qrcode.png"
        out = resolve_url(raw, True, "https://gh-proxy.com/")
        self.assertEqual(out, "https://gh-proxy.com/" + raw)

    def test_resolve_url_default_prefix_for_raw(self):
        from cftunfun.infra.net_probe import MIRROR_PREFIX, resolve_url

        raw = "https://raw.githubusercontent.com/o/r/main/x.png"
        self.assertEqual(resolve_url(raw, True, None), MIRROR_PREFIX + raw)

    def test_github_and_api_still_mirrored(self):
        from cftunfun.infra.net_probe import resolve_url

        prefix = "https://gh-proxy.com/"
        for url in (
            "https://github.com/o/r/releases/download/v1/x.exe",
            "https://api.github.com/repos/o/r/releases",
        ):
            self.assertTrue(resolve_url(url, True, prefix).startswith(prefix), url)

    def test_foreign_domains_never_mirrored(self):
        """第三方域名绝不能经过镜像——镜像会看到并转发这些请求。"""
        from cftunfun.infra.net_probe import resolve_url

        for url in (
            "https://example.com/file",
            "https://api.cloudflare.com/client/v4/zones",
            "https://raw.githubusercontent.com.evil.com/x",
        ):
            self.assertEqual(resolve_url(url, True, "https://gh-proxy.com/"), url)

    def test_no_mirror_returns_original(self):
        from cftunfun.infra.net_probe import resolve_url

        raw = "https://raw.githubusercontent.com/o/r/main/x.png"
        self.assertEqual(resolve_url(raw, False, None), raw)


class TestDonateLoadLocalCache(unittest.TestCase):
    """已有缓存时不联网也能出图（断网场景）。"""

    def test_falls_back_to_cache(self):
        from cftunfun.infra.donate_client import DonateService

        cache = Path(tempfile.mkdtemp())
        try:
            (cache / "qrcode.png").write_bytes(
                (REPO_ROOT / "donate" / "qrcode.png").read_bytes()
            )
            (cache / "sponsors.json").write_text(
                '{"updated": "2026-12-27", "sponsors": [{"name": "测试"}]}',
                encoding="utf-8",
            )
            info = DonateService(cache).load(refresh=False)
            self.assertIsNotNone(info.qr_path)
            self.assertTrue(info.has_sponsors)
            self.assertEqual(info.sponsors[0].name, "测试")
        finally:
            shutil.rmtree(cache, ignore_errors=True)


class TestDonateReadme(unittest.TestCase):
    """README 里不该再出现「把收款码放到本目录」这种维护者口吻。"""

    def test_no_maintainer_instruction(self):
        text = (REPO_ROOT / "donate" / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("把收款码图片放到本目录", text)
        self.assertIn("qrcode.png", text, "应直接引用收款码图片")


if __name__ == "__main__":
    unittest.main()
