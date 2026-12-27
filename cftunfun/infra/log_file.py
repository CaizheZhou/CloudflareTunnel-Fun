"""运行日志落盘：按天分文件，过期日志按天压成 .gz 并只保留近 N 天。

## 为什么按天分文件再压缩，而不是单个滚动文件

用户报问题时通常只需要「出问题那一天」的日志。按天分文件后，那一天就是一个
独立的 `.gz`，直接发出来即可；单个滚动文件跨天混在一起，压缩后也无法按天取回。

## 数据来源

作为 `LogBus` 的订阅者写入。`LogBus.emit` 在通知监听器之前已完成脱敏
（`masker.mask`）与控制字符清洗，因此落盘内容与界面所见一致，不含 Token。

## 失败处理

磁盘满、目录不可写等情况下只记录 `last_error` 并自动停用，不向上抛异常——
日志功能绝不能把程序本身弄挂。
"""

from __future__ import annotations

import gzip
import re
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

from ..core.models import LogEntry

LOG_PREFIX = "cftunfun-"
RETENTION_DAYS = 3

_DATED = re.compile(rf"^{re.escape(LOG_PREFIX)}(\d{{4}}-\d{{2}}-\d{{2}})\.log(\.gz)?$")


def _parse_date(path: Path) -> date | None:
    match = _DATED.match(path.name)
    if not match:
        return None
    try:
        return date.fromisoformat(match.group(1))
    except ValueError:
        return None


class FileLogSink:
    """把 LogEntry 追加到 `cftunfun-YYYY-MM-DD.log`，跨天时归档为 `.log.gz`。"""

    def __init__(
        self,
        log_dir: Path,
        retention_days: int = RETENTION_DAYS,
        *,
        today_provider=None,
    ) -> None:
        self.log_dir = Path(log_dir)
        self.retention_days = max(1, int(retention_days))
        self._lock = threading.RLock()
        self._handle = None
        self._current: date | None = None
        self._enabled = False
        self.last_error = ""
        # 最近一次自动整理删掉的文件（设置页「保存保留天数」要告诉用户清了什么）
        self.last_pruned: list[Path] = []
        # 测试可注入固定日期，避免跨午夜跑测试时行为不确定
        self._today = today_provider or date.today

    # ---------- 生命周期 ----------
    @property
    def enabled(self) -> bool:
        with self._lock:
            return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        """开关日志落盘。开启时立即整理历史文件（补压缩 + 清理过期）。"""
        with self._lock:
            self._enabled = bool(enabled)
            if not self._enabled:
                self._close()
                return
            self._maintain(self._today())
            # 延迟打开：这里不碰文件，第一次 write 时才真正创建。
            # 否则任何只构造上下文、从不写日志的路径（测试、只读工具）都会
            # 长时间占着一个句柄，Windows 上连目录都删不掉。
            self._current = None

    def stop(self) -> None:
        with self._lock:
            self._close()

    def __enter__(self) -> "FileLogSink":
        return self

    def __exit__(self, *exc_info) -> None:
        self.stop()

    def __del__(self) -> None:
        # 兜底：任何遗漏 stop() 的路径（测试、异常退出）都不能把文件句柄留着，
        # 否则 Windows 上连临时目录都删不掉
        try:
            self.stop()
        except Exception:
            pass

    # ---------- 写入 ----------
    def write(self, entry: LogEntry) -> None:
        with self._lock:
            if not self._enabled:
                return
            today = self._today()
            if self._handle is None or self._current != today:
                self._maintain(today)
                self._open(today)
            if self._handle is None:
                return
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            try:
                self._handle.write(f"{stamp}\t{entry.level.value}\t{entry.text}\n")
                self._handle.flush()
            except OSError as exc:
                # 写失败就停用，避免每次写日志都再抛一次同样的错
                self.last_error = str(exc)
                self._close()

    # ---------- 文件管理 ----------
    def current_path(self) -> Path:
        return self.log_dir / f"{LOG_PREFIX}{self._today().isoformat()}.log"

    def files(self) -> list[Path]:
        """按日期升序返回日志文件（当日 .log 与历史 .gz）。"""
        try:
            items = [p for p in self.log_dir.iterdir() if _parse_date(p)]
        except OSError:
            return []
        return sorted(items, key=lambda p: (p.name))

    def total_bytes(self) -> int:
        total = 0
        for path in self.files():
            try:
                total += path.stat().st_size
            except OSError:
                continue
        return total

    def archive_today(self) -> Path | None:
        """把当日 .log 立即压成 .gz（界面上「立即归档」用）。

        归档后若仍需要继续记录，下一次写入会重新打开当日 .log。
        """
        with self._lock:
            today = self._today()
            self._close()
            return self._compress(self.log_dir / f"{LOG_PREFIX}{today.isoformat()}.log")

    def prune(self) -> list[Path]:
        """删除超出保留天数的文件，返回本次被删列表（同时记到 last_pruned）。"""
        with self._lock:
            self.last_pruned = self._prune(self._today())
            return self.last_pruned

    def _open(self, today: date) -> None:
        path = self.log_dir / f"{LOG_PREFIX}{today.isoformat()}.log"
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            self._handle = open(path, "a", encoding="utf-8", newline="\n")
            self._current = today
            self.last_error = ""
        except OSError as exc:
            self._handle = None
            self._current = None
            self.last_error = str(exc)

    def _close(self) -> None:
        handle, self._handle = self._handle, None
        self._current = None
        if handle is None:
            return
        try:
            handle.close()
        except OSError:
            pass

    def _maintain(self, today: date) -> None:
        """整理历史：把非当日的 .log 压缩，再清理过期文件。"""
        self._close()
        try:
            items = [p for p in self.log_dir.iterdir() if _parse_date(p)]
        except OSError:
            return
        for path in items:
            if path.suffix == ".log" and _parse_date(path) != today:
                self._compress(path)
        # 记录本次清理结果：prune() 在整理之后调用会返回空列表，
        # 直接拿它的返回值会让界面误报「没有清理任何文件」
        self.last_pruned = self._prune(today)

    def _prune(self, today: date) -> list[Path]:
        cutoff = today - timedelta(days=self.retention_days - 1)
        removed: list[Path] = []
        try:
            items = [p for p in self.log_dir.iterdir() if _parse_date(p)]
        except OSError:
            return removed
        for path in items:
            stamp = _parse_date(path)
            if stamp is None or stamp >= cutoff:
                continue
            try:
                path.unlink()
                removed.append(path)
            except OSError:
                continue
        return removed

    def _compress(self, log_path: Path) -> Path | None:
        """把 .log 压成 .log.gz 并删除原文件。空文件直接删掉，不留空包。"""
        if not log_path.exists():
            return None
        target = log_path.with_suffix(".log.gz")
        try:
            size = log_path.stat().st_size
            if size == 0:
                log_path.unlink()
                return None
            with open(log_path, "rb") as src, gzip.open(target, "wb", compresslevel=6) as dst:
                while True:
                    chunk = src.read(1 << 16)
                    if not chunk:
                        break
                    dst.write(chunk)
            log_path.unlink()
            return target
        except OSError as exc:
            self.last_error = str(exc)
            return None
