"""运行日志落盘回归测试（v1.4.7）。

需求：程序记录日志，设置页可开关；默认开启，保留近三天；
每天的日志单独打包成一个 .gz 压缩包。
"""

from __future__ import annotations

import gzip
import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path

from cftunfun.core.models import LogEntry, LogLevel
from cftunfun.infra.log_file import RETENTION_DAYS, FileLogSink


def _sink(root: Path, days: int = RETENTION_DAYS, today: date | None = None) -> FileLogSink:
    fixed = today or date(2026, 12, 27)
    return FileLogSink(root, retention_days=days, today_provider=lambda: fixed)


class TestWriteAndRotate(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_writes_to_dated_file(self):
        sink = _sink(self.root)
        sink.set_enabled(True)
        sink.write(LogEntry(LogLevel.INFO, "第一行"))
        sink.write(LogEntry(LogLevel.ERROR, "第二行"))
        sink.stop()
        path = self.root / "cftunfun-2026-12-27.log"
        self.assertTrue(path.exists(), "应写入按日期命名的文件")
        content = path.read_text(encoding="utf-8")
        self.assertIn("第一行", content)
        self.assertIn("ERROR", content)
        # 每行带时间戳，便于对照界面
        self.assertRegex(content.splitlines()[0], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\tINFO\t")

    def test_disabled_writes_nothing(self):
        sink = _sink(self.root)
        sink.write(LogEntry(LogLevel.INFO, "不该写入"))
        self.assertEqual(sink.files(), [])

    def test_toggling_off_then_on_keeps_appending(self):
        sink = _sink(self.root)
        sink.set_enabled(True)
        sink.write(LogEntry(LogLevel.INFO, "开启时"))
        sink.set_enabled(False)
        sink.write(LogEntry(LogLevel.INFO, "关闭时"))
        sink.set_enabled(True)
        sink.write(LogEntry(LogLevel.INFO, "再次开启"))
        sink.stop()
        content = (self.root / "cftunfun-2026-12-27.log").read_text(encoding="utf-8")
        self.assertIn("开启时", content)
        self.assertNotIn("关闭时", content)
        self.assertIn("再次开启", content)

    def test_old_days_compressed_to_gz(self):
        """非当日的 .log 必须压成 .gz，且解压后内容完整。"""
        old = self.root / "cftunfun-2026-12-26.log"
        old.write_text("昨天的日志\n" * 100, encoding="utf-8")
        sink = _sink(self.root)
        sink.set_enabled(True)
        self.assertFalse(old.exists(), "原 .log 应被归档")
        gz = self.root / "cftunfun-2026-12-26.log.gz"
        self.assertTrue(gz.exists())
        self.assertEqual(gzip.open(gz, "rt", encoding="utf-8").read(), "昨天的日志\n" * 100)
        sink.stop()

    def test_today_stays_plain_log(self):
        """当天日志保持明文 .log，便于实时查看与 tail。"""
        sink = _sink(self.root)
        sink.set_enabled(True)
        sink.write(LogEntry(LogLevel.INFO, "今天的"))
        sink.stop()
        sink2 = _sink(self.root)
        sink2.set_enabled(True)  # 再整理一次
        sink2.stop()
        self.assertTrue((self.root / "cftunfun-2026-12-27.log").exists())
        self.assertFalse((self.root / "cftunfun-2026-12-27.log.gz").exists())

    def test_empty_log_is_dropped_not_compressed(self):
        empty = self.root / "cftunfun-2026-12-25.log"
        empty.write_text("", encoding="utf-8")
        sink = _sink(self.root)
        sink.set_enabled(True)
        sink.stop()
        self.assertFalse(empty.exists(), "空文件应删除")
        self.assertFalse((self.root / "cftunfun-2026-12-25.log.gz").exists(), "不应留空包")

    def test_archive_today(self):
        sink = _sink(self.root)
        sink.set_enabled(True)
        sink.write(LogEntry(LogLevel.INFO, "归档前"))
        target = sink.archive_today()
        self.assertIsNotNone(target)
        self.assertEqual(target.name, "cftunfun-2026-12-27.log.gz")
        self.assertIn("归档前", gzip.open(target, "rt", encoding="utf-8").read())
        # 归档后继续记录会重新建当日文件
        sink.write(LogEntry(LogLevel.INFO, "归档后"))
        sink.stop()
        self.assertIn(
            "归档后", (self.root / "cftunfun-2026-12-27.log").read_text(encoding="utf-8")
        )


class TestRetention(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _make(self, *dates: str) -> None:
        for text in dates:
            (self.root / f"cftunfun-{text}.log").write_text(f"{text}\n", encoding="utf-8")

    def test_keeps_exactly_three_days(self):
        """默认保留 3 天：含今天在内最近 3 个日历日。"""
        self._make("2026-12-24", "2026-12-25", "2026-12-26", "2026-12-27")
        sink = _sink(self.root)
        sink.set_enabled(True)
        sink.stop()
        names = sorted(p.name for p in sink.files())
        self.assertEqual(
            names,
            [
                "cftunfun-2026-12-25.log.gz",
                "cftunfun-2026-12-26.log.gz",
                "cftunfun-2026-12-27.log",
            ],
            "12-24 应被清理，其余保留",
        )

    def test_custom_retention(self):
        self._make("2026-12-20", "2026-12-26", "2026-12-27")
        sink = _sink(self.root, days=1)
        sink.set_enabled(True)
        sink.stop()
        self.assertEqual([p.name for p in sink.files()], ["cftunfun-2026-12-27.log"])

    def test_prune_reports_removed(self):
        self._make("2026-12-01", "2026-12-27")
        sink = _sink(self.root, days=3)
        # set_enabled 内部先压缩再清理，所以过期文件被删时已是 .gz 形态
        sink.set_enabled(True)
        self.assertEqual([p.name for p in sink.last_pruned], ["cftunfun-2026-12-01.log.gz"])
        self.assertFalse((self.root / "cftunfun-2026-12-01.log.gz").exists())
        sink.stop()

    def test_manual_prune_updates_last_pruned(self):
        """手动 prune() 也要更新 last_pruned，否则界面会显示上一次的结果。"""
        self._make("2026-12-27")
        sink = _sink(self.root, days=3)
        sink.set_enabled(True)
        self.assertEqual(sink.last_pruned, [])
        (self.root / "cftunfun-2026-11-01.log").write_text("old", encoding="utf-8")
        removed = sink.prune()
        sink.stop()
        self.assertEqual([p.name for p in removed], ["cftunfun-2026-11-01.log"])
        self.assertEqual(removed, sink.last_pruned)

    def test_unrelated_files_untouched(self):
        """目录里其它文件不能被日志清理误删。"""
        (self.root / "notes.txt").write_text("keep me", encoding="utf-8")
        (self.root / "cftunfun-notes.log").write_text("keep me too", encoding="utf-8")
        self._make("2026-12-01")
        sink = _sink(self.root, days=1)
        sink.set_enabled(True)
        sink.stop()
        self.assertTrue((self.root / "notes.txt").exists())
        self.assertTrue((self.root / "cftunfun-notes.log").exists())


class TestRobustness(unittest.TestCase):
    def test_unwritable_dir_disables_without_raising(self):
        """目录不可写时只记 last_error 并停用，绝不把程序弄挂。"""
        missing_parent = Path(tempfile.mkdtemp()) / "a-file"
        missing_parent.write_text("not a dir", encoding="utf-8")
        sink = FileLogSink(missing_parent / "logs")
        sink.set_enabled(True)  # 不应抛异常
        sink.write(LogEntry(LogLevel.INFO, "x"))  # 也不应抛
        self.assertTrue(sink.last_error, "应记录失败原因")
        sink.stop()

    def test_total_bytes(self):
        root = Path(tempfile.mkdtemp())
        try:
            sink = _sink(root)
            sink.set_enabled(True)
            sink.write(LogEntry(LogLevel.INFO, "0123456789" * 10))
            sink.stop()
            self.assertGreater(sink.total_bytes(), 0)
        finally:
            shutil.rmtree(root, ignore_errors=True)


class TestContextWiring(unittest.TestCase):
    def test_sink_attached_and_enabled_by_default(self):
        from cftunfun.core.app_settings import DEFAULTS
        from cftunfun.core.platform_paths import PlatformPaths
        from cftunfun.services.context import AppContext

        self.assertTrue(DEFAULTS["log_to_file"], "默认应开启日志记录")
        self.assertEqual(DEFAULTS["log_retention_days"], 3, "默认保留 3 天")

        ctx = AppContext(PlatformPaths())
        try:
            self.assertTrue(hasattr(ctx, "log_sink"))
            ctx.log_bus.info("接入测试")
        finally:
            ctx.shutdown()

    def test_log_dir_under_cftunfun(self):
        from cftunfun.core.platform_paths import PlatformPaths

        paths = PlatformPaths()
        self.assertEqual(paths.log_dir.name, "logs")
        self.assertEqual(paths.log_dir.parent, paths.cftunfun_dir)

    def test_settings_keys_whitelisted(self):
        from cftunfun.core.app_settings import DEFAULTS, ENUMS

        self.assertIn("log_to_file", DEFAULTS)
        self.assertIn("log_retention_days", DEFAULTS)
        self.assertNotIn("log_retention_days", ENUMS)

    def test_retention_coercion(self):
        """保留天数必须是 1–30，不能沿用端口那条 1–65535 的规则。"""
        from cftunfun.core.app_settings import _coerce

        self.assertEqual(_coerce("log_retention_days", 3), 3)
        self.assertEqual(_coerce("log_retention_days", 30), 30)
        self.assertEqual(_coerce("log_retention_days", 0), 3, "0 应回退默认")
        self.assertEqual(_coerce("log_retention_days", 999), 3, "超上限应回退默认")
        self.assertEqual(_coerce("log_retention_days", "abc"), 3)


class TestSettingsUi(unittest.TestCase):
    @staticmethod
    def _source() -> str:
        path = Path(__file__).resolve().parent.parent / "cftunfun" / "ui" / "settings_tab.py"
        return path.read_text(encoding="utf-8")

    def test_card_present(self):
        source = self._source()
        self.assertIn('SectionCard(\n            "运行日志"', source)
        self.assertIn('"保留天数"', source)
        self.assertIn("_on_log_switch_changed", source)
        self.assertIn("_save_retention", source)
        self.assertIn("_archive_today", source)
        self.assertIn("_open_logs_dir", source)

    def test_no_token_in_log_hint(self):
        """界面文案要说明日志已脱敏，避免用户担心把 Token 发出去。"""
        source = self._source()
        self.assertIn("已脱敏", source)


class TestLogIsMasked(unittest.TestCase):
    """落盘内容来自 LogBus，必须已脱敏。"""

    def test_token_not_written_to_file(self):
        from cftunfun.core.log_bus import LogBus
        from cftunfun.core.secret_masker import masker

        root = Path(tempfile.mkdtemp())
        try:
            token = "{{SECRET_9wq2mz7v}}"
            masker.register(token)
            bus = LogBus()
            sink = _sink(root)
            sink.set_enabled(True)
            bus.subscribe(sink.write)
            bus.error(f"请求失败：Bearer {token}")
            sink.stop()
            content = (root / "cftunfun-2026-12-27.log").read_text(encoding="utf-8")
            self.assertNotIn(token, content, "Token 明文不得落盘")
            self.assertIn("REDACTED", content)
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
