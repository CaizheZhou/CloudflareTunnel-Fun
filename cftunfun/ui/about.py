"""关于与版权信息对话框。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, CaptionLabel, MessageBox, StrongBodyLabel, SubtitleLabel

from .. import __version__
from .common import fill_message_box

AUTHOR = "ZCZ.Fine"
COPYRIGHT = "Copyright © 2026 ZCZ.Fine."


def about_dialog(parent: QWidget | None = None) -> None:
    box = MessageBox("关于 CftunFun", "", parent)
    box.yesButton.setText("确定")
    box.cancelButton.hide()

    container = QWidget(box.widget)
    layout = QVBoxLayout(container)
    layout.setContentsMargins(0, 6, 0, 4)
    layout.setSpacing(10)

    top = QHBoxLayout()
    top.setSpacing(16)
    icon = QLabel(container)
    icon.setPixmap(QPixmap(":/cftunfun_256.png").scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
    top.addWidget(icon)
    title_col = QVBoxLayout()
    title_col.setSpacing(3)
    title_col.addWidget(SubtitleLabel("CftunFun · Cloudflare Tunnel 桌面工具", container))
    title_col.addWidget(CaptionLabel(f"版本 {__version__}", container))
    top.addLayout(title_col, 1)
    layout.addLayout(top)

    layout.addWidget(StrongBodyLabel(f"作者：{AUTHOR}", container))
    layout.addWidget(BodyLabel(COPYRIGHT, container))
    layout.addWidget(BodyLabel("开源许可：AGPL-3.0 · 商业使用需取得商业授权", container))
    layout.addWidget(CaptionLabel("基于 PySide6 6.12 + PySide6-Fluent-Widgets 1.11 构建", container))
    # 尺寸交给 fill_message_box 按内容算；原先硬编码 500x330 在 150% DPI
    # 下会把最后一行文字裁掉
    fill_message_box(box, container, min_width=520)
    box.exec()


def app_icon() -> QIcon:
    return QIcon(":/cftunfun.ico")
