"""首页 / 引导页：首次打开时告诉用户「现在该做什么」。

设计取舍
--------
1. **先给结论，再给操作。** 顶部不是欢迎辞，而是当前状态的一句话总结
   （已就绪 / 缺 cloudflared / 隧道运行中 / 需要先登录），用户不用翻日志
   就知道卡在哪一步。
2. **引导按真实前置条件排序。** 快速隧道不需要账号，命名隧道需要
   cert.pem + API Token。卡片按「现在能不能做」着色，不能做的直接说明缺什么。
3. **状态靠轮询刷新。** cloudflared 安装、隧道启动、凭据变化都发生在别的
   页面或后台线程；这里每秒取一次快照，用户切回首页时看到的一定是当前状态。
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    FluentIcon,
    PrimaryPushButton,
    PushButton,
    SimpleCardWidget,
    StrongBodyLabel,
    SubtitleLabel,
    setFont,
)

from ...core.theme import palette
from ..common import (
    DANGER,
    SUCCESS,
    WARNING,
    PageHeader,
    SectionCard,
    StatusPill,
    card_qss,
)


class HomeTab(QWidget):
    """首页：状态总览 + 三条引导路径 + 常用入口。"""

    def __init__(self, ctx, controller, signals, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.controller = controller
        self.signals = signals
        self.setObjectName("homeInterface")
        # 跳转由 MainWindow 注入：首页不该直接依赖主窗口类型
        self.on_navigate = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(32, 16, 32, 16)
        outer.setSpacing(12)
        outer.addWidget(
            PageHeader(
                "欢迎使用 CftunFun",
                "把本机正在运行的 HTTP 服务通过 Cloudflare Tunnel 暴露到公网。"
                "第一次使用建议按下面「三步开始」走一遍。",
            )
        )

        outer.addWidget(self._build_status_card())
        outer.addWidget(self._build_steps_card())
        outer.addWidget(self._build_shortcuts_card())
        outer.addStretch(1)

        # 状态来自后台线程与其它页面，轮询刷新
        self._timer = QTimer(self)
        self._timer.setInterval(1500)
        self._timer.timeout.connect(self.refresh_status)
        self._timer.start()
        self.refresh_status()

    # ---------- 状态总览 ----------
    def _build_status_card(self) -> QWidget:
        card = SectionCard(
            "当前状态",
            "汇总本机环境与运行中的隧道；任何一项不满足都会在下方说明",
            self,
            FluentIcon.INFO,
        )
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(6)

        self.pill_binary = StatusPill("检测中", WARNING, card.card)
        self.pill_quick = StatusPill("未运行", WARNING, card.card)
        self.pill_named = StatusPill("未运行", WARNING, card.card)
        self.pill_cred = StatusPill("未检查", WARNING, card.card)

        rows = [
            ("cloudflared", self.pill_binary, "隧道进程本体；缺失时点底部「一键安装」"),
            ("快速隧道", self.pill_quick, "无需账号，地址每次变化"),
            ("命名隧道", self.pill_named, "需登录，地址固定，可长期使用"),
            ("账号凭据", self.pill_cred, "cert.pem 与 API Token，命名隧道需要"),
        ]
        for index, (name, pill, hint) in enumerate(rows):
            label = StrongBodyLabel(name, card.card)
            label.setFixedWidth(96)
            grid.addWidget(label, index, 0)
            # 状态列不写死宽度：由 QGridLayout 按该列最宽内容自动对齐，
            # 写死 190px 会把「已安装 · 2026.12.2」这类文案截断。
            # 徽章内部布局靠左，拉伸时文字不会居中漂移。
            pill.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            grid.addWidget(pill, index, 1)
            note = CaptionLabel(hint, card.card)
            note.setWordWrap(True)
            grid.addWidget(note, index, 2)
        grid.setColumnStretch(2, 1)
        card.body.addLayout(grid)

        # 结论与公网地址同行：单独再占一行会把「常用入口」挤出首屏
        bottom = QHBoxLayout()
        bottom.setSpacing(12)
        self.headline = BodyLabel("", card.card)
        self.headline.setWordWrap(True)
        bottom.addWidget(self.headline, 1)
        self.quick_url_label = CaptionLabel("", card.card)
        self.quick_url_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        bottom.addWidget(self.quick_url_label)
        card.body.addLayout(bottom)
        return card

    # ---------- 三步开始 ----------
    def _build_steps_card(self) -> QWidget:
        card = SectionCard(
            "三步开始",
            "手头没有现成服务时，第一步会帮你起一个演示页面",
            self,
            FluentIcon.COMPLETED,
        )
        steps = QHBoxLayout()
        steps.setSpacing(14)

        steps.addWidget(
            self._step(
                card.card,
                1,
                "准备本地服务",
                "用「一键启动并填入端口」起一个演示页面，或填写你已有服务的端口。",
                "去快速隧道",
                FluentIcon.PLAY,
                lambda: self._go("quick"),
                primary=True,
            )
        )
        steps.addWidget(
            self._step(
                card.card,
                2,
                "建立隧道",
                "快速隧道免登录即可用；要固定域名就用命名隧道（需先登录）。",
                "去命名隧道",
                FluentIcon.LINK,
                lambda: self._go("named"),
            )
        )
        steps.addWidget(
            self._step(
                card.card,
                3,
                "验证穿透",
                "在浏览器打开隧道地址，能看到页面即成功；首页会显示实时访问记录。",
                "管理隧道",
                FluentIcon.FOLDER,
                lambda: self._go("manager"),
            )
        )
        card.body.addLayout(steps)
        return card

    def _step(
        self,
        parent: QWidget,
        index: int,
        title: str,
        desc: str,
        button_text: str,
        icon,
        on_click,
        *,
        primary: bool = False,
    ) -> QWidget:
        box = SimpleCardWidget(parent)
        box.setStyleSheet(card_qss())
        layout = QVBoxLayout(box)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(8)
        badge = SubtitleLabel(str(index), box)
        badge.setFixedWidth(20)
        badge.setStyleSheet(f"color: {palette().accent};")
        setFont(badge, 18, QFont.Weight.Bold)
        head.addWidget(badge)
        label = StrongBodyLabel(title, box)
        head.addWidget(label)
        head.addStretch(1)
        layout.addLayout(head)

        text = CaptionLabel(desc, box)
        text.setWordWrap(True)
        layout.addWidget(text)
        layout.addStretch(1)

        button = (
            PrimaryPushButton(icon, button_text, box)
            if primary
            else PushButton(icon, button_text, box)
        )
        button.setFixedHeight(30)
        button.clicked.connect(on_click)
        layout.addWidget(button)
        return box

    # ---------- 常用入口 ----------
    def _build_shortcuts_card(self) -> QWidget:
        """快捷入口做成卡片下方的一行按钮，不单独占一张卡。

        首页在小窗口下要一屏放下：状态 + 三步 + 入口，入口再套一层卡片
        就会掉到可视区外面（实测 636px 高时整张卡不可见）。
        """
        row = QHBoxLayout()
        row.setSpacing(8)
        row.setContentsMargins(2, 0, 0, 0)
        hint = CaptionLabel("常用入口", self)
        row.addWidget(hint)
        row.addSpacing(4)
        for text, icon, target in (
            ("账号与凭据", FluentIcon.CERTIFICATE, "account"),
            ("设置", FluentIcon.SETTING, "settings"),
            ("使用说明", FluentIcon.INFO, "about"),
        ):
            button = PushButton(icon, text, self)
            button.setFixedHeight(30)
            button.clicked.connect(lambda _=False, key=target: self._go(key))
            row.addWidget(button)
        row.addStretch(1)
        holder = QWidget(self)
        holder.setLayout(row)
        return holder

    def _go(self, key: str) -> None:
        if callable(self.on_navigate):
            self.on_navigate(key)

    # ---------- 状态刷新 ----------
    def refresh_status(self) -> None:
        ctx = self.ctx
        status = ctx.binary_status

        if status.found:
            version = status.version or "版本未知"
            self.pill_binary.set_status(f"已安装 · {version}", SUCCESS)
        else:
            self.pill_binary.set_status("未安装", DANGER)

        quick_running = ctx.quick_process is not None
        self.pill_quick.set_status(
            "运行中" if quick_running else "未运行", SUCCESS if quick_running else WARNING
        )

        named = ""
        try:
            named = ctx.services.manager.running_name()
        except Exception:
            named = ""
        self.pill_named.set_status(
            f"运行中 · {named}" if named else "未运行",
            SUCCESS if named else WARNING,
        )

        has_cert = False
        try:
            # cert.pem 是 CLI 授权产物，直接看文件存在性最可靠
            has_cert = bool(ctx.paths.cert_path and ctx.paths.cert_path.is_file())
        except Exception:
            has_cert = False
        try:
            has_token = bool(ctx.config.api_token)
        except Exception:
            has_token = False
        if has_cert and has_token:
            self.pill_cred.set_status("已就绪", SUCCESS)
        elif has_cert or has_token:
            missing = "API Token" if has_cert else "cert.pem"
            self.pill_cred.set_status(f"缺少 {missing}", WARNING)
        else:
            self.pill_cred.set_status("均未配置", WARNING)

        # 一句话结论：用户最想知道「现在能不能用」
        if not status.found:
            text = "还没安装 cloudflared，隧道无法启动。点底部状态栏的「一键安装」。"
            color = DANGER
        elif named or quick_running:
            text = "隧道已在运行，可以直接访问下方的公网地址。"
            color = SUCCESS
        else:
            text = "环境已就绪，可以建立隧道。手头没有服务就先起演示页面。"
            color = SUCCESS
        self.headline.setText(text)
        self.headline.setStyleSheet(f"color: {color}; font-weight: 600;")

        url = ctx.quick_url or ""
        self.quick_url_label.setText(f"快速隧道地址：{url}" if url else "")

    def refresh_theme(self) -> None:
        """主题切换后重刷卡片与文字配色。"""
        for widget in self.findChildren(SimpleCardWidget):
            widget.setStyleSheet(card_qss())
        self.refresh_status()
