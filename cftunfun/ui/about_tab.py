"""「关于」独立页面：应用信息与版权声明。"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel,
    FluentIcon,
    PushButton,
    StrongBodyLabel,
    SubtitleLabel,
    SwitchButton,
)

from .. import __version__
from ..core.models import OpState
from ..core.theme import palette
from ..infra.donate_client import DonateService
from .about import AUTHOR, COPYRIGHT, app_icon
from .common import PageHeader, SectionCard, notify_error
from .update_dialog import UpdatePanel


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

        # ---- 软件更新 ----
        update_card = SectionCard(
            "软件更新",
            "通过 GitHub Release 检查新版本；国内直连不可用时自动选最快的加速镜像，下载后强制校验 SHA256",
            self,
            FluentIcon.UPDATE,
        )
        auto_row = QHBoxLayout()
        auto_col = QVBoxLayout()
        auto_col.setSpacing(2)
        auto_col.addWidget(StrongBodyLabel("启动时自动检查更新", update_card.card))
        auto_desc = CaptionLabel("发现新版本时弹窗提示；下载与安装始终需要你确认", update_card.card)
        auto_desc.setWordWrap(True)
        auto_col.addWidget(auto_desc)
        auto_row.addLayout(auto_col, 1)
        self.auto_update_switch = SwitchButton(update_card.card)
        self.auto_update_switch.setOnText("开")
        self.auto_update_switch.setOffText("关")
        auto_row.addWidget(self.auto_update_switch)
        update_card.body.addLayout(auto_row)

        self.update_panel = UpdatePanel(self.ctx, self.controller, update_card.card)
        update_card.body.addWidget(self.update_panel)
        outer.addWidget(update_card)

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

        # ---- 打赏支持 ----
        donate_card = SectionCard(
            "支持作者",
            "如果这个工具帮你省了时间，欢迎请作者喝杯咖啡；打赏完全自愿，不影响任何功能",
            self,
            FluentIcon.HEART,
        )
        self._donate_service = DonateService(self.ctx.paths.cftunfun_dir / "donate", self.ctx.log_bus)
        self._qr_label = QLabel(donate_card.card)
        self._qr_label.setFixedSize(220, 220)
        self._qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._qr_label.setText("正在加载收款码 ...")
        self._qr_label.setWordWrap(True)

        donate_top = QHBoxLayout()
        donate_top.setSpacing(18)
        donate_top.addWidget(self._qr_label, 0, Qt.AlignmentFlag.AlignTop)

        donate_col = QVBoxLayout()
        donate_col.setSpacing(8)
        donate_col.addWidget(StrongBodyLabel("扫码打赏", donate_card.card))
        tip = CaptionLabel(
            "打赏纯属自愿，不提供任何功能解锁或优先支持。"
            + chr(10)
            + "你的名字会出现在下方名单中（可要求匿名）。",
            donate_card.card,
        )
        tip.setWordWrap(True)
        donate_col.addWidget(tip)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self._refresh_donate_btn = PushButton(FluentIcon.SYNC, "刷新名单", donate_card.card)
        self._refresh_donate_btn.setFixedHeight(32)
        self._refresh_donate_btn.clicked.connect(lambda: self._load_donate(True))
        btn_row.addWidget(self._refresh_donate_btn)
        names_btn = PushButton(FluentIcon.PEOPLE, "完整名单", donate_card.card)
        names_btn.setFixedHeight(32)
        names_btn.clicked.connect(
            lambda: QDesktopServices.openUrl(
                QUrl(f"https://github.com/{DonateService.REPO_PATH}/blob/main/donate/sponsors.json")
            )
        )
        btn_row.addWidget(names_btn)
        btn_row.addStretch(1)
        donate_col.addLayout(btn_row)
        donate_col.addStretch(1)
        donate_top.addLayout(donate_col, 1)
        donate_card.body.addLayout(donate_top)

        self._sponsor_list = CaptionLabel("正在加载打赏名单 ...", donate_card.card)
        self._sponsor_list.setWordWrap(True)
        self._sponsor_list.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        donate_card.body.addWidget(self._sponsor_list)
        outer.addWidget(donate_card)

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

        # 更新开关状态
        self.auto_update_switch.setChecked(bool(self.ctx.settings.get("check_update_on_startup")))
        self.auto_update_switch.checkedChanged.connect(self._on_auto_update_changed)

        # 打赏信息在界面显示后再拉取，避免拖慢页面构造
        QTimer.singleShot(300, lambda: self._load_donate(False))

    # ---------- 打赏 ----------
    def _load_donate(self, refresh: bool = False) -> None:
        """加载收款码与名单（网络在后台线程，避免阻塞界面）。"""
        if refresh:
            self._refresh_donate_btn.setEnabled(False)
            self._refresh_donate_btn.setText("刷新中…")

        def work(cancel):
            return self._donate_service.load(cancel=cancel, refresh=refresh)

        def ok(info) -> None:
            self._refresh_donate_btn.setEnabled(True)
            self._refresh_donate_btn.setText("刷新名单")
            self._apply_qr(info)
            self._apply_sponsors(info)

        def err(message: str) -> None:
            self._refresh_donate_btn.setEnabled(True)
            self._refresh_donate_btn.setText("刷新名单")
            notify_error(self, "打赏信息加载失败", message)

        self.controller.run(OpState.REFRESHING, work, on_success=ok, on_error=err)

    def _apply_qr(self, info) -> None:
        if info.qr_path is None:
            # 这里只给用户看状态。「请把图片放到仓库 donate/qrcode.png」是维护者
            # 的操作提示，终端用户无法执行，不该出现在界面上。
            self._qr_label.setPixmap(QPixmap())
            self._qr_label.setText("暂无收款码")
            self._qr_label.setStyleSheet(f"color: {palette().text_secondary}; font-size: 12px;")
            return
        pix = QPixmap(str(info.qr_path))
        if pix.isNull():
            self._qr_label.setText("收款码图片无法读取")
            return
        self._qr_label.setPixmap(
            pix.scaled(
                220,
                220,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def _apply_sponsors(self, info) -> None:
        if not info.has_sponsors:
            text = "暂无打赏记录，期待成为第一位支持者。" if not info.error else info.error
            self._sponsor_list.setText(text)
            return
        names = [s.name for s in info.sponsors]
        shown = names[:20]
        tail = f" 等 {len(names)} 位" if len(names) > len(shown) else ""
        head = f"感谢以下 {len(names)} 位支持者："
        body = "、".join(shown) + tail
        parts = [head, body]
        if info.updated:
            parts.append(f"名单更新于 {info.updated}")
        if info.error:
            parts.append(f"（{info.error}）")
        self._sponsor_list.setText(chr(10).join(parts))

    # ---------- 自动检查更新 ----------
    def _on_auto_update_changed(self, checked: bool) -> None:
        try:
            self.ctx.settings.set("check_update_on_startup", bool(checked))
        except OSError as exc:
            notify_error(self, "保存设置失败", str(exc))
            self.auto_update_switch.setChecked(not checked)
