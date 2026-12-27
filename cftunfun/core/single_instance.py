"""单实例检测：进程级锁文件（QLockFile，自动识别并清理过期锁）。"""

from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import QLockFile

LOCK_FILE = Path(tempfile.gettempdir()) / "cftunfun-app.lock"


def acquire() -> tuple[bool, QLockFile | None]:
    """尝试获取实例锁。

    返回 (是否成功, 锁对象)。锁对象必须由调用方持有引用，进程退出前不要释放。
    失败表示已有另一个 cftunfun 实例在运行。
    """
    lock = QLockFile(str(LOCK_FILE))
    if lock.tryLock(0):
        return True, lock
    return False, None
