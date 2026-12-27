"""3000 行环形日志总线 + 统一脱敏（FR-23 / 7.3）。"""

from __future__ import annotations

import threading
from collections import deque
from typing import Callable

from .models import LogEntry, LogLevel
from .secret_masker import masker

MAX_LOG_LINES = 3000


def _sanitize(text: str) -> str:
    # 替换不可打印/非法控制字符，保留制表符
    return "".join(ch if ch == "\t" or ch >= " " or ch in "\r\n" else "\ufffd" for ch in text)


class LogBus:
    def __init__(self, max_lines: int = MAX_LOG_LINES) -> None:
        self._max_lines = max_lines
        self._buffer: deque[LogEntry] = deque(maxlen=max_lines)
        self._lock = threading.Lock()
        self._listeners: list[Callable[[LogEntry], None]] = []

    def subscribe(self, listener: Callable[[LogEntry], None]) -> Callable[[], None]:
        with self._lock:
            self._listeners.append(listener)

        def unsubscribe() -> None:
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)

        return unsubscribe

    def emit(self, level: LogLevel | str, text: object) -> None:
        lvl = level if isinstance(level, LogLevel) else LogLevel(str(level).upper())
        message = _sanitize(masker.mask(text)).rstrip("\r\n")
        if not message:
            return
        entry = LogEntry(level=lvl, text=message)
        with self._lock:
            self._buffer.append(entry)
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(entry)
            except Exception:
                pass

    def info(self, text: object) -> None:
        self.emit(LogLevel.INFO, text)

    def ok(self, text: object) -> None:
        self.emit(LogLevel.OK, text)

    def warn(self, text: object) -> None:
        self.emit(LogLevel.WARN, text)

    def error(self, text: object) -> None:
        self.emit(LogLevel.ERROR, text)

    def cmd(self, text: object) -> None:
        self.emit(LogLevel.CMD, text)

    def snapshot(self) -> list[LogEntry]:
        with self._lock:
            return list(self._buffer)

    def clear(self) -> None:
        with self._lock:
            self._buffer.clear()
