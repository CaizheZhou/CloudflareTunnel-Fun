"""UI 内部跨页面状态广播信号。"""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal


class AppSignals(QObject):
    quick_url_changed = Signal(str)
    named_changed = Signal(str)
    credentials_changed = Signal()
    tunnels_changed = Signal()
    tray_hint = Signal(str, str)  # (标题, 内容)：设置页托盘/退出行为提示
