"""「关于」独立页面：应用信息与版权声明。"""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel,
    FluentIcon,
    PushButton,
    StrongBodyLabel,
    SubtitleLabel,
)

from .. import __version__
from .about import AUTHOR, COPYRIGHT, app_icon
from .common import PageHeader, SectionCard


class AboutTab(QWidget):
    def __init__(self, ctx, controller, signals, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.controller = controller
        self.signals = signals
        self.setObjectName("aboutInterface")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(36, 28, 36, 24)
        outer.setSpacing(20)
        outer.addWidget(PageHeader("关于", "应用信息与版权声明"))

        # ---- 应用信息 ----
        info_card = SectionCard("应用信息", "CftunFun 是 cloudflared 的图形化管理工具：快速隧道、命名隧道、DNS 精确清理一站式完成", self, FluentIcon.INFO)
        top = QHBoxLayout()
        top.setSpacing(20)
        icon = QLabel(info_card.card)
        icon.setPixmap(app_icon().pixmap(88, 88))
        icon.setFixedSize(88, 88)
        top.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)

        col = QVBoxLayout()
        col.setSpacing(6)
        col.addWidget(SubtitleLabel(f"CftunFun · Cloudflare Tunnel 桌面工具 v{__version__}", info_card.card))
        col.addWidget(StrongBodyLabel(f"作者：{AUTHOR}", info_card.card))
        col.addWidget(CaptionLabel(COPYRIGHT, info_card.card))
        tech = CaptionLabel(
            "基于 PySide6 6.12 + PySide6-Fluent-Widgets 1.11 构建 · Fluent 深色主题",
            info_card.card,
        )
        col.addWidget(tech)
        top.addLayout(col, 1)
        info_card.body.addLayout(top)
        outer.addWidget(info_card)

        # ---- 开源许可 ----
        lic_card = SectionCard("开源许可", "本项目以 AGPL-3.0 开源，并提供商业授权", self, FluentIcon.DOCUMENT)
        lic_card.body.addWidget(
            StrongBodyLabel("GNU Affero General Public License v3.0（AGPL-3.0）", lic_card.card)
        )
        lic_text = CaptionLabel(
            "你可以自由使用、修改和分发本软件，但任何修改后分发或通过网络提供服务的行为，"
            "都必须以 AGPL-3.0 公开完整源代码。如需在闭源产品中集成或免除开源义务，需取得商业授权。",
            lic_card.card,
        )
        lic_text.setWordWrap(True)
        lic_card.body.addWidget(lic_text)

        lic_actions = QHBoxLayout()
        lic_actions.setSpacing(10)
        repo_btn = PushButton(FluentIcon.GITHUB, "项目主页", lic_card.card)
        repo_btn.setFixedHeight(32)
        repo_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://github.com/CaizheZhou/CloudflareTunnel-Fun")))
        lic_actions.addWidget(repo_btn)
        agpl_btn = PushButton(FluentIcon.LINK, "AGPL-3.0 全文", lic_card.card)
        agpl_btn.setFixedHeight(32)
        agpl_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://www.gnu.org/licenses/agpl-3.0.html")))
        lic_actions.addWidget(agpl_btn)
        lic_actions.addStretch(1)
        lic_card.body.addLayout(lic_actions)
        outer.addWidget(lic_card)

        # ---- 技术栈 ----
        stack_card = SectionCard("技术栈", "运行时与打包信息", self, FluentIcon.DEVELOPER_TOOLS)
        for name, desc in (
            ("Python 3.12", "程序语言"),
            ("PySide6 6.12.1", "Qt for Python 绑定"),
            ("PySide6-Fluent-Widgets 1.11.3", "Windows 11 Fluent 风格组件库"),
            ("cloudflared", "Cloudflare 官方隧道客户端（运行期外部依赖）"),
            ("PyInstaller", "单文件 EXE 打包"),
        ):
            row = QHBoxLayout()
            row.setSpacing(12)
            key = StrongBodyLabel(name, stack_card.card)
            key.setFixedWidth(260)
            row.addWidget(key)
            row.addWidget(CaptionLabel(desc, stack_card.card), 1)
            stack_card.body.addLayout(row)
        outer.addWidget(stack_card)
        outer.addStretch(1)
