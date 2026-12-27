"""关于与版权信息对话框。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, CaptionLabel, MessageBox, StrongBodyLabel, SubtitleLabel

from .. import __version__

AUTHOR = "ZCZ.Fine"
COPYRIGHT = "Copyright © 2026 ZCZ.Fine."


def about_dialog(parent: QWidget | None = None) -> None:
    box = MessageBox("关于 CftunFun", "", parent)
    box.yesButton.setText("确定")
    box.cancelButton.hide()
    box.contentLabel.hide()
    box.vBoxLayout.removeWidget(box.contentLabel)
    box.widget.setMaximumWidth(16777215)
    box.widget.setMaximumHeight(16777215)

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
    box.vBoxLayout.insertWidget(1, container)
    box.vBoxLayout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetNoConstraint)
    box.widget.setFixedSize(500, 330)
    box.exec()


def app_icon() -> QIcon:
    return QIcon(":/cftunfun.ico")
