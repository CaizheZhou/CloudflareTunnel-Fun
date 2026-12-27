"""Fluent 风格公共组件与样式常量。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    FluentIcon,
    InfoBar,
    InfoBarPosition,
    StrongBodyLabel,
    SubtitleLabel,
    ToolButton,
    setFont,
)

from ..core.models import LogLevel

ACCENT = "#0A84FF"
SUCCESS = "#30C85E"
WARNING = "#F5A623"
DANGER = "#FF5C5C"

CARD_QSS = """
SimpleCardWidget, CardWidget {
    background-color: rgba(255, 255, 255, 0.045);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 12px;
}
SimpleCardWidget:hover, CardWidget:hover {
    border: 1px solid rgba(255, 255, 255, 0.14);
}
"""


def notify_success(parent: QWidget, title: str, content: str = "") -> None:
    InfoBar.success(title, content, orient=Qt.Orientation.Horizontal, isClosable=True, duration=3500, position=InfoBarPosition.TOP_RIGHT, parent=parent)


def notify_error(parent: QWidget, title: str, content: str = "") -> None:
    InfoBar.error(title, content, orient=Qt.Orientation.Horizontal, isClosable=True, duration=6000, position=InfoBarPosition.TOP_RIGHT, parent=parent)


def notify_warning(parent: QWidget, title: str, content: str = "") -> None:
    InfoBar.warning(title, content, orient=Qt.Orientation.Horizontal, isClosable=True, duration=4500, position=InfoBarPosition.TOP_RIGHT, parent=parent)


def notify_info(parent: QWidget, title: str, content: str = "") -> None:
    InfoBar.info(title, content, orient=Qt.Orientation.Horizontal, isClosable=True, duration=3000, position=InfoBarPosition.TOP_RIGHT, parent=parent)


class SectionCard(QWidget):
    """带标题、副标题与内容区的圆角卡片。"""

    def __init__(
        self,
        title: str,
        subtitle: str = "",
        parent: QWidget | None = None,
        icon: FluentIcon | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("sectionCard")
        from qfluentwidgets import SimpleCardWidget

        self.card = SimpleCardWidget(self)
        self.card.setStyleSheet(CARD_QSS)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.card)

        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(20, 16, 20, 18)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(10)
        if icon is not None:
            btn = ToolButton(icon)
            btn.setFixedSize(28, 28)
            btn.setEnabled(False)
            header.addWidget(btn)
        title_label = StrongBodyLabel(title, self.card)
        setFont(title_label, 16, QFont.Weight.DemiBold)
        header.addWidget(title_label)
        header.addStretch(1)
        layout.addLayout(header)

        if subtitle:
            desc = CaptionLabel(subtitle, self.card)
            desc.setWordWrap(True)
            layout.addWidget(desc)
        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(12)
        layout.addLayout(self.body)


class PageHeader(QWidget):
    def __init__(self, title: str, subtitle: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        t = SubtitleLabel(title, self)
        setFont(t, 24, QFont.Weight.Bold)
        s = BodyLabel(subtitle, self)
        s.setWordWrap(True)
        s.setStyleSheet("color: rgba(255,255,255,0.58);")
        layout.addWidget(t)
        layout.addWidget(s)


class StatusPill(QWidget):
    """圆点 + 文案的状态徽章。"""

    def __init__(self, text: str = "", color: str = ACCENT, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.dot = QLabel(self)
        self.dot.setFixedSize(8, 8)
        self.dot.setStyleSheet(f"background-color: {color}; border-radius: 4px;")
        self.label = CaptionLabel(text, self)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 10, 4)
        layout.setSpacing(7)
        layout.addWidget(self.dot)
        layout.addWidget(self.label)
        self.setStyleSheet("background-color: rgba(255,255,255,0.06); border-radius: 10px;")

    def set_status(self, text: str, color: str = ACCENT) -> None:
        self.label.setText(text)
        self.dot.setStyleSheet(f"background-color: {color}; border-radius: 4px;")


class LogHighlighter(QSyntaxHighlighter):
    _COLORS = {
        LogLevel.OK: QColor(SUCCESS),
        LogLevel.WARN: QColor(WARNING),
        LogLevel.ERROR: QColor(DANGER),
        LogLevel.CMD: QColor("#8AB4F8"),
    }

    def highlightBlock(self, text: str) -> None:
        for prefix, color in (
            ("[OK]", self._COLORS[LogLevel.OK]),
            ("[WARN]", self._COLORS[LogLevel.WARN]),
            ("[ERROR]", self._COLORS[LogLevel.ERROR]),
            ("[CMD]", self._COLORS[LogLevel.CMD]),
        ):
            if text.startswith(prefix) or f" {prefix}" in text:
                fmt = QTextCharFormat()
                fmt.setForeground(color)
                index = text.find(prefix)
                self.setFormat(index, len(prefix), fmt)
                break
