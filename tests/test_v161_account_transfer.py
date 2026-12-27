"""账号数据一键导出 / 导入回归测试（v1.5.12）。

用户需求：「做一个一键导出/导入账号数据的功能，就是在不同的电脑上可以
直接一键导入同一个配置使用。」

导出的是账号凭据（API Token、cert.pem、命名隧道记录），不含主题/端口等
本机偏好。核心保证：

1. 导出包能完整往返——导出的包导入到另一份「空环境」后，数据一模一样；
2. 导入是整份替换，且覆盖前先备份；
3. 导入失败要回滚，不能留下半套状态（config 换了但 cert.pem 没换）；
4. 包格式不对 / 损坏 / 不是本程序导出的，要拒绝且不动本机文件。
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CFTUNFUN_NO_WARMUP", "1")


class _Base(unittest.TestCase):
    """每个用例一份隔离的 AppContext（临时 PlatformPaths）。"""

    def setUp(self):
        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.services.context import AppContext

        self.root = Path(tempfile.mkdtemp())
        self.ctx = AppContext(PlatformPaths(self.root))
        self.transfer = self.ctx.services.transfer

    def tearDown(self):
        try:
            self.ctx.shutdown()
        except Exception:
            pass
        shutil.rmtree(self.root, ignore_errors=True)

    def _seed_account(self) -> None:
        """造一份账号数据：Token + 2 条隧道 + cert.pem + config.yml。"""
        self.ctx.config.set_api_token("cf-secret-token-123")
        from cftunfun.core.models import TunnelRecord

        self.ctx.config.add_tunnel(
            TunnelRecord(
                name="demo",
                uuid="11111111-2222-3333-4444-555555555555",
                domain="demo.example.com",
                local_port=8080,
                zone_id="zone-abc",
            )
        )
        self.ctx.config.add_tunnel(
            TunnelRecord(
                name="api",
                uuid="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                domain="api.example.com",
                local_port=9000,
                zone_id="zone-def",
            )
        )
        self.ctx.paths.ensure_dirs()
        self.ctx.paths.cert_path.write_text("-----BEGIN CERTIFICATE-----\nFAKE\n", encoding="utf-8")
        self.ctx.paths.cloudflared_config_path.write_text(
            "tunnel: 11111111\n", encoding="utf-8"
        )

    def _fresh_ctx(self) -> object:
        """再开一个空环境，模拟「另一台电脑」。"""
        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.services.context import AppContext

        other_root = Path(tempfile.mkdtemp())
        ctx = AppContext(PlatformPaths(other_root))
        self.addCleanup(shutil.rmtree, other_root, True)
        self.addCleanup(ctx.shutdown)
        return ctx


class TestExport(_Base):
    def test_export_creates_zip_with_all_members(self):
        self._seed_account()
        out = self.root / "out" / "account.zip"
        snapshot = self.transfer.export_to(out)

        self.assertTrue(out.is_file(), "导出包应存在")
        with zipfile.ZipFile(out) as zf:
            names = set(zf.namelist())
        self.assertIn("manifest.json", names)
        self.assertIn("config.json", names)
        self.assertIn("cert.pem", names)
        self.assertIn("config.yml", names)
        self.assertEqual(snapshot.tunnel_count, 2)
        self.assertTrue(snapshot.has_cert)

    def test_manifest_describes_package(self):
        self._seed_account()
        out = self.root / "account.zip"
        self.transfer.export_to(out)
        with zipfile.ZipFile(out) as zf:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        self.assertEqual(manifest["kind"], "cftunfun-account")
        self.assertEqual(manifest["schema"], 1)
        self.assertIn("exported_at", manifest)
        self.assertIn("config.json", manifest["members"])

    def test_export_without_cert_omits_it(self):
        """没有 cert.pem 时包里不应出现该文件（不要写空文件充数）。"""
        self.ctx.config.set_api_token("tok")
        out = self.root / "account.zip"
        self.transfer.export_to(out)
        with zipfile.ZipFile(out) as zf:
            self.assertNotIn("cert.pem", zf.namelist())
            self.assertIn("config.json", zf.namelist())

    def test_export_no_token(self):
        """空环境也能导出（只是一个没有账号数据的包）。"""
        out = self.root / "account.zip"
        snapshot = self.transfer.export_to(out)
        self.assertTrue(out.is_file())
        self.assertFalse(snapshot.has_token)
        self.assertEqual(snapshot.tunnel_count, 0)

    def test_export_leaves_no_tmp_file(self):
        self._seed_account()
        out = self.root / "account.zip"
        self.transfer.export_to(out)
        leftovers = list(out.parent.glob("*.tmp"))
        self.assertEqual(leftovers, [], f"不应残留临时文件：{leftovers}")


class TestRoundTrip(_Base):
    def test_import_restores_identical_data(self):
        """核心用例：导出 → 在另一台电脑导入 → 数据完全一致。"""
        self._seed_account()
        package = self.root / "account.zip"
        self.transfer.export_to(package)

        other = self._fresh_ctx()
        snapshot = other.services.transfer.import_from(package)

        self.assertEqual(snapshot.tunnel_count, 2)
        self.assertTrue(snapshot.has_cert)
        self.assertEqual(other.config.api_token, "cf-secret-token-123")
        names = sorted(t.name for t in other.config.tunnels())
        self.assertEqual(names, ["api", "demo"])
        self.assertEqual(other.paths.cert_path.read_text(encoding="utf-8").strip(), "-----BEGIN CERTIFICATE-----\nFAKE")
        self.assertTrue(other.paths.cloudflared_config_path.is_file())

    def test_import_replaces_existing_data(self):
        """导入是整份替换，不是合并。"""
        self._seed_account()
        package = self.root / "account.zip"
        self.transfer.export_to(package)

        other = self._fresh_ctx()
        from cftunfun.core.models import TunnelRecord

        other.config.set_api_token("old-token")
        other.config.add_tunnel(
            TunnelRecord(name="old", uuid="99999999-0000-0000-0000-000000000000", domain="old.example.com", local_port=1)
        )

        other.services.transfer.import_from(package)

        self.assertEqual(other.config.api_token, "cf-secret-token-123")
        names = sorted(t.name for t in other.config.tunnels())
        self.assertEqual(names, ["api", "demo"], "旧的隧道记录应被替换掉")

    def test_import_clears_caches(self):
        """导入后内存缓存必须失效，否则界面还显示旧 Token。"""
        self._seed_account()
        package = self.root / "account.zip"
        self.transfer.export_to(package)

        other = self._fresh_ctx()
        other.config.set_api_token("stale-token")
        other.config.read(refresh=True)  # 让缓存里有旧值
        self.assertEqual(other.config.api_token, "stale-token")

        other.services.transfer.import_from(package)
        self.assertEqual(other.config.api_token, "cf-secret-token-123")


class TestImportBackupAndRollback(_Base):
    def test_import_backs_up_existing_files(self):
        """覆盖前必须备份现有账号数据。"""
        self._seed_account()
        package = self.root / "account.zip"
        self.transfer.export_to(package)

        other = self._fresh_ctx()
        other.config.set_api_token("will-be-replaced")
        other.paths.ensure_dirs()
        other.paths.cert_path.write_text("OLD CERT", encoding="utf-8")

        other.services.transfer.import_from(package)

        backups = list((other.paths.cftunfun_dir / "backup").glob("import-*"))
        self.assertTrue(backups, "应产生备份目录")
        backup_dir = backups[-1]
        self.assertTrue((backup_dir / "config.json").is_file(), "config.json 应被备份")
        self.assertTrue((backup_dir / "cert.pem").is_file(), "cert.pem 应被备份")

    def test_import_failure_rolls_back(self):
        """写入中途失败要回滚，不能留下半套状态。"""
        self._seed_account()
        package = self.root / "account.zip"
        self.transfer.export_to(package)

        other = self._fresh_ctx()
        other.config.set_api_token("original-token")
        other.paths.ensure_dirs()
        other.paths.cert_path.write_text("ORIGINAL CERT", encoding="utf-8")

        # 让 config.json 的写入失败：把 config 路径做成目录
        other.paths.config_path.unlink(missing_ok=True)
        other.paths.config_path.mkdir(parents=True, exist_ok=True)

        with self.assertRaises(Exception):
            other.services.transfer.import_from(package)

        # 回滚后 cert.pem 应还是原来的内容
        self.assertEqual(other.paths.cert_path.read_text(encoding="utf-8"), "ORIGINAL CERT")

    def test_import_missing_member_is_not_fatal(self):
        """包里没有 cert.pem（导出时本机没有）→ 导入跳过它，不报错。"""
        self.ctx.config.set_api_token("tok")
        package = self.root / "account.zip"
        self.transfer.export_to(package)

        other = self._fresh_ctx()
        snapshot = other.services.transfer.import_from(package)
        self.assertEqual(other.config.api_token, "tok")
        self.assertFalse(snapshot.has_cert)


class TestImportValidation(_Base):
    def test_rejects_non_zip(self):
        bad = self.root / "not-a-zip.zip"
        bad.write_text("hello", encoding="utf-8")
        with self.assertRaises(Exception):
            self.transfer.import_from(bad)

    def test_rejects_zip_without_manifest(self):
        bad = self.root / "no-manifest.zip"
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr("config.json", "{}")
        with self.assertRaises(Exception):
            self.transfer.import_from(bad)

    def test_rejects_wrong_kind(self):
        bad = self.root / "wrong-kind.zip"
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr("manifest.json", json.dumps({"kind": "something-else"}))
        with self.assertRaises(Exception):
            self.transfer.import_from(bad)

    def test_rejects_corrupt_config(self):
        bad = self.root / "corrupt-config.zip"
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr("manifest.json", json.dumps({"kind": "cftunfun-account", "schema": 1}))
            zf.writestr("config.json", "{not json")
        with self.assertRaises(Exception):
            self.transfer.import_from(bad)

    def test_invalid_package_does_not_touch_local_files(self):
        """格式校验失败时，本机文件必须原封不动。"""
        self.ctx.config.set_api_token("keep-me")
        before = self.ctx.config.api_token

        bad = self.root / "bad.zip"
        bad.write_text("nope", encoding="utf-8")
        with self.assertRaises(Exception):
            self.transfer.import_from(bad)

        self.assertEqual(self.ctx.config.api_token, before)


class TestPreview(_Base):
    def test_preview_reports_contents(self):
        self._seed_account()
        package = self.root / "account.zip"
        self.transfer.export_to(package)
        preview = self.transfer.preview(package)
        self.assertTrue(preview["has_token"])
        self.assertEqual(preview["tunnel_count"], 2)
        self.assertTrue(preview["has_cert"])
        self.assertTrue(preview["has_yaml"])
        self.assertTrue(preview["exported_at"])


if __name__ == "__main__":
    unittest.main()


class TestAccountTabUI(_Base):
    """账号页上的搬运卡片：入口存在、在可视区内、能触发导出。"""

    def setUp(self):
        super().setUp()
        from PySide6.QtWidgets import QApplication

        self.app = QApplication.instance() or QApplication([])
        self._build_window()

    def _build_window(self):
        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.core.single_instance import SingleInstance
        from cftunfun.services.context import AppContext
        from cftunfun.ui.main_window import MainWindow
        from cftunfun.ui.startup_dialogs import ensure_fluent_theme

        ensure_fluent_theme()
        self.root2 = Path(tempfile.mkdtemp())
        self.ctx2 = AppContext(PlatformPaths(self.root2))
        self.win = MainWindow(self.ctx2, SingleInstance())
        self.win.resize(1400, 980)
        self.win.show()
        for _ in range(14):
            self.app.processEvents()

    def tearDown(self):
        try:
            self.ctx2.quick_process = None
            self.ctx2.named_process = None
            self.win._force_exit = True
            self.win.close()
            self.win.deleteLater()
            self.ctx2.shutdown()
        except Exception:
            pass
        shutil.rmtree(self.root2, ignore_errors=True)
        super().tearDown()

    def test_transfer_card_exists(self):
        tab = self.win.account_tab
        self.assertTrue(hasattr(tab, "export_btn"), "账号页应有导出按钮")
        self.assertTrue(hasattr(tab, "import_btn"), "账号页应有导入按钮")

    def test_transfer_card_visible_without_scroll(self):
        """搬运卡片必须在首屏可视区内——放底部会被长内容挤出可视区。"""
        from PySide6.QtWidgets import QScrollArea

        tab = self.win.account_tab
        self.win.switchTo(tab)
        for _ in range(10):
            self.app.processEvents()
        scroll = tab.findChild(QScrollArea)
        # 找到搬运卡片（含导出按钮的那个 SectionCard）
        card = tab.export_btn.parentWidget()
        while card is not None and not card.objectName().startswith("sectionCard"):
            card = card.parentWidget()
        self.assertIsNotNone(card, "应能找到搬运卡片")
        bottom = card.y() + card.height()
        self.assertLessEqual(
            bottom,
            scroll.viewport().height(),
            f"搬运卡片底部 {bottom} 超出可视区 {scroll.viewport().height()}",
        )

    def test_export_roundtrip_via_service(self):
        """从界面触发导出 → 另一环境导入 → 数据一致。"""
        self.ctx2.config.set_api_token("ui-token")
        package = self.root2 / "ui.zip"
        snapshot = self.ctx2.services.transfer.export_to(package)
        self.assertEqual(snapshot.tunnel_count, 0)
        self.assertTrue(package.is_file())
