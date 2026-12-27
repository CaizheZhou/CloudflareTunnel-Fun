"""标签页 1 · 快速隧道（FR-07 ~ FR-09 / CR-01 / CR-02）。"""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFont, QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    ComboBox,
    FluentIcon,
    LineEdit,
    PrimaryPushButton,
    PushButton,
    StrongBodyLabel,
    SwitchButton,
    ToolButton,
    setFont,
)

from ...core.models import OpState
from ...core.port_probe import probe_local_port
from ...core.validators import validate_host_header, validate_port
from ...core.theme import palette
from ..common import ACCENT, SUCCESS, WARNING, PageHeader, SectionCard, StatusPill, notify_error, notify_info, notify_success, notify_warning


class QuickTunnelTab(QWidget):
    def __init__(self, ctx, controller, signals, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.controller = controller
        self.signals = signals
        self.setObjectName("quickTunnelInterface")
        self._history: list[tuple[str, str]] = []
        self._auto_copy = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(36, 28, 36, 24)
        outer.setSpacing(20)
        outer.addWidget(PageHeader("快速隧道", "无需 Cloudflare 账号、cert.pem 或自有域名，一键获得临时 trycloudflare.com 地址"))

        # Hero 卡片
        hero = SectionCard("临时公网地址", "每次启动重新分配，停止隧道或关闭程序后即失效", self, FluentIcon.CLOUD)
        status_row = QHBoxLayout()
        status_row.setSpacing(12)
        self.pill = StatusPill("未运行", WARNING, self)
        status_row.addWidget(self.pill)
        status_row.addStretch(1)
        self.open_btn = ToolButton(FluentIcon.GLOBE, self)
        self.open_btn.setFixedSize(34, 34)
        self.open_btn.setToolTip("在浏览器中打开临时地址")
        self.open_btn.clicked.connect(self._open_url)
        self.open_btn.setEnabled(False)
        status_row.addWidget(self.open_btn)
        self.copy_btn = ToolButton(FluentIcon.COPY, self)
        self.copy_btn.setFixedSize(34, 34)
        self.copy_btn.setToolTip("复制临时地址")
        self.copy_btn.clicked.connect(self._copy_url)
        status_row.addWidget(self.copy_btn)
        hero.body.addLayout(status_row)

        self.url_label = QLabel("尚未启动", self)
        self.url_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.url_label.setStyleSheet(self._url_qss(active=False))
        setFont(self.url_label, 26, QFont.Weight.Bold)
        hero.body.addWidget(self.url_label)

        actions = QHBoxLayout()
        actions.setSpacing(12)
        self.start_btn = PrimaryPushButton(FluentIcon.PLAY, "启动快速隧道", self)
        self.start_btn.setFixedHeight(40)
        self.start_btn.setFixedWidth(190)
        self.stop_btn = PushButton(FluentIcon.CANCEL, "停止", self)
        self.stop_btn.setFixedHeight(40)
        self.stop_btn.setFixedWidth(110)
        self.start_btn.clicked.connect(self._start)
        self.stop_btn.clicked.connect(self._stop)
        actions.addWidget(self.start_btn)
        actions.addWidget(self.stop_btn)
        actions.addStretch(1)
        actions.addWidget(StrongBodyLabel("启动后自动复制地址", self))
        self.auto_copy_switch = SwitchButton(self)
        self.auto_copy_switch.checkedChanged.connect(self._on_auto_copy)
        actions.addWidget(self.auto_copy_switch)
        hero.body.addLayout(actions)
        outer.addWidget(hero)

        # 参数卡片
        form_card = SectionCard("本地服务参数", "填写你本地 HTTP 服务监听的端口；手头没有服务时可用下方「本地测试服务」临时起一个", self, FluentIcon.SETTING)
        row1 = QHBoxLayout()
        row1.setSpacing(20)
        port_col = QVBoxLayout()
        port_col.setSpacing(6)
        port_col.addWidget(StrongBodyLabel("本地端口", self))
        port_row = QHBoxLayout()
        port_row.setSpacing(8)
        self.port_edit = LineEdit(self)
        self.port_edit.setFixedWidth(160)
        self.port_edit.setPlaceholderText("1–65535")
        port_row.addWidget(self.port_edit)
        self.probe_btn = PushButton("检测端口", self)
        self.probe_btn.setFixedHeight(32)
        self.probe_btn.setToolTip("检测该端口是否有本地服务正在监听")
        self.probe_btn.clicked.connect(self._probe_port)
        port_row.addWidget(self.probe_btn)
        port_row.addStretch(1)
        port_col.addLayout(port_row)
        self.port_hint = CaptionLabel("", self)
        self.port_hint.setWordWrap(True)
        port_col.addWidget(self.port_hint)
        row1.addLayout(port_col)

        host_col = QVBoxLayout()
        host_col.setSpacing(6)
        host_col.addWidget(StrongBodyLabel("Host 请求头（可选）", self))
        self.host_edit = LineEdit(self)
        self.host_edit.setPlaceholderText("留空表示不覆盖；例如 Vite 场景填 localhost:8088")
        host_col.addWidget(self.host_edit)
        self.host_hint = CaptionLabel("对应 --http-host-header，当前 cloudflared 不支持时明确报错中止", self)
        host_col.addWidget(self.host_hint)
        row1.addLayout(host_col, 1)
        form_card.body.addLayout(row1)

        chips = QHBoxLayout()
        chips.setSpacing(10)
        self.chip_v4 = StatusPill("IPv4 优化 · 默认启用", ACCENT, self)
        self.chip_h2 = StatusPill("HTTP/2 优化 · 默认启用", ACCENT, self)
        chips.addWidget(self.chip_v4)
        chips.addWidget(self.chip_h2)
        chips.addStretch(1)
        form_card.body.addLayout(chips)

        self.cmd_preview = CaptionLabel("", self)
        self.cmd_preview.setWordWrap(True)
        self.cmd_preview.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.cmd_preview.setStyleSheet(self._cmd_qss())
        form_card.body.addWidget(CaptionLabel("启动命令预览（实际执行的参数）", self))
        form_card.body.addWidget(self.cmd_preview)
        self.port_edit.textChanged.connect(self._update_command_preview)
        self.host_edit.textChanged.connect(self._update_command_preview)
        outer.addWidget(form_card)

        # 本地测试服务：手头没有现成 HTTP 服务时，用它验证隧道是否真的打通
        demo_card = SectionCard(
            "本地测试服务",
            "在本机启动一个演示 Web 页面（仅监听 127.0.0.1），启动隧道后用临时地址访问即可确认穿透成功",
            self,
            FluentIcon.CONNECT,
        )
        demo_row = QHBoxLayout()
        demo_row.setSpacing(12)
        self.demo_pill = StatusPill("未启动", WARNING, self)
        demo_row.addWidget(self.demo_pill)
        self.demo_port_edit = LineEdit(self)
        self.demo_port_edit.setFixedWidth(160)
        self.demo_port_edit.setPlaceholderText("留空自动分配")
        self.demo_port_edit.setToolTip("测试服务监听端口；留空表示由系统分配一个空闲端口")
        demo_row.addWidget(StrongBodyLabel("监听端口", self))
        demo_row.addWidget(self.demo_port_edit)
        demo_row.addStretch(1)
        demo_card.body.addLayout(demo_row)

        demo_actions = QHBoxLayout()
        demo_actions.setSpacing(10)
        # 一键把三步做完（启动服务 → 填入本地端口 → 本机打开），
        # 用户不必自己串联——原来要按顺序点三个按钮，容易漏掉中间一步。
        self.demo_quick_btn = PrimaryPushButton(FluentIcon.PLAY, "一键启动并填入端口", self)
        self.demo_quick_btn.setFixedHeight(34)
        self.demo_quick_btn.setToolTip(
            "启动本地演示页面，自动把它填入「本地端口」，并在浏览器打开确认"
        )
        self.demo_quick_btn.clicked.connect(self._demo_quick_start)
        demo_actions.addWidget(self.demo_quick_btn)
        self.demo_start_btn = PushButton(FluentIcon.PLAY, "启动测试服务", self)
        self.demo_start_btn.setFixedHeight(34)
        self.demo_start_btn.clicked.connect(self._demo_start)
        demo_actions.addWidget(self.demo_start_btn)
        self.demo_stop_btn = PushButton(FluentIcon.CANCEL, "停止", self)
        self.demo_stop_btn.setFixedHeight(34)
        self.demo_stop_btn.clicked.connect(self._demo_stop)
        demo_actions.addWidget(self.demo_stop_btn)
        self.demo_fill_btn = PushButton(FluentIcon.SYNC, "填入本地端口", self)
        self.demo_fill_btn.setFixedHeight(34)
        self.demo_fill_btn.setToolTip("把测试服务的端口写进上面的「本地端口」")
        self.demo_fill_btn.clicked.connect(self._demo_fill_port)
        demo_actions.addWidget(self.demo_fill_btn)
        self.demo_open_btn = PushButton(FluentIcon.GLOBE, "本机打开", self)
        self.demo_open_btn.setFixedHeight(34)
        self.demo_open_btn.clicked.connect(self._demo_open_local)
        demo_actions.addWidget(self.demo_open_btn)
        demo_actions.addStretch(1)
        demo_card.body.addLayout(demo_actions)

        self.demo_url_label = QLabel("未启动", self)
        self.demo_url_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.demo_url_label.setStyleSheet(self._url_qss(active=False))
        setFont(self.demo_url_label, 18, QFont.Weight.DemiBold)
        demo_card.body.addWidget(self.demo_url_label)

        self.demo_token_label = CaptionLabel("", self)
        self.demo_token_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        demo_card.body.addWidget(self.demo_token_label)

        self.demo_hits_label = CaptionLabel("尚无访问记录", self)
        self.demo_hits_label.setWordWrap(True)
        demo_card.body.addWidget(self.demo_hits_label)
        outer.addWidget(demo_card)

        # 访问记录靠轮询刷新：HTTP 处理在子线程，只能由 UI 线程读取快照
        self._demo_timer = QTimer(self)
        self._demo_timer.setInterval(1000)
        self._demo_timer.timeout.connect(self._demo_refresh_hits)

        guide = SectionCard("快速上手", "默认附加 --edge-ip-version 4 --protocol http2，国内外网络优化参数能力探测不通过时不会静默降级", self, FluentIcon.INFO)
        for index, text in enumerate(
            [
                "手头没有本地服务时，点上面「一键启动并填入端口」——它会启动演示页面、把端口填好并在浏览器打开；有现成服务则直接填它监听的端口",
                "在底部状态区确认 cloudflared 已检测到并显示版本号；缺失可点「一键安装」",
                "核对端口与可选 Host 请求头，点击「启动」后复制临时 trycloudflare.com 地址；用浏览器访问该地址，看到测试页面即穿透成功",
                "用完点「停止」；测试服务可单独保留或一并停止",
            ],
            1,
        ):
            step = BodyLabel(f"{index}.  {text}", self)
            step.setWordWrap(True)
            guide.body.addWidget(step)
        outer.addWidget(guide)

        history_card = SectionCard("本次会话地址历史", "临时地址每次启动变化，这里仅记录本次运行中出现过的地址，退出程序即清空", self, FluentIcon.HISTORY if hasattr(FluentIcon, "HISTORY") else FluentIcon.CALENDAR)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.history_combo = ComboBox(self)
        self.history_combo.setMinimumWidth(420)
        self.history_combo.addItem("暂无历史地址")
        row.addWidget(self.history_combo, 1)
        self.history_open_btn = PushButton(FluentIcon.GLOBE, "打开", self)
        self.history_open_btn.setFixedHeight(34)
        self.history_open_btn.clicked.connect(self._open_history)
        row.addWidget(self.history_open_btn)
        self.history_copy_btn = PushButton(FluentIcon.COPY, "复制选中地址", self)
        self.history_copy_btn.setFixedHeight(34)
        self.history_copy_btn.clicked.connect(self._copy_history)
        row.addWidget(self.history_copy_btn)
        history_card.body.addLayout(row)
        self.history_hint = CaptionLabel("共 0 个地址 · 记录时间仅供核对，不代表地址仍有效", self)
        history_card.body.addWidget(self.history_hint)
        outer.addWidget(history_card)
        outer.addStretch(1)

        controller.stateChanged.connect(self._on_state)
        signals.quick_url_changed.connect(self._on_url)
        self._on_url("")
        self._on_state(OpState.IDLE)

        # 预填端口与 Host 头：优先上次实际使用的值，否则用默认端口
        self.port_edit.setText(str(self._initial_port()))
        self.host_edit.setText(self._initial_host())
        self._update_command_preview()
        self._demo_sync_buttons()

    def _initial_port(self) -> int:
        """上次使用的端口优先；未记录或已关闭记忆时用默认端口。"""
        try:
            if self.ctx.settings.get("remember_last_inputs"):
                last = int(self.ctx.settings.get("last_port") or 0)
                if 1 <= last <= 65535:
                    return last
            return int(self.ctx.settings.get("default_port") or 8088)
        except (TypeError, ValueError, KeyError):
            return 8088

    def _initial_host(self) -> str:
        try:
            if self.ctx.settings.get("remember_last_inputs"):
                return str(self.ctx.settings.get("last_host_header") or "")
        except (KeyError, OSError):
            pass
        return ""

    def _url_qss(self, *, active: bool) -> str:
        p = palette()
        color = p.accent if active else p.text_secondary
        return f"color: {color}; padding: 8px 0;"

    def _cmd_qss(self) -> str:
        p = palette()
        return (
            f"background: {p.code_bg}; border-radius: 6px; padding: 8px 10px;"
            f"font-family: 'Cascadia Code', 'Consolas', monospace; color: {p.cmd_text};"
        )

    def refresh_theme(self) -> None:
        """主题切换后重绘自定义样式。"""
        self.url_label.setStyleSheet(self._url_qss(active=bool(self.ctx.quick_url)))
        if hasattr(self, "cmd_preview"):
            self.cmd_preview.setStyleSheet(self._cmd_qss())
        if hasattr(self, "demo_url_label"):
            self.demo_url_label.setStyleSheet(self._url_qss(active=self.ctx.services.demo.running))

    def _update_command_preview(self) -> None:
        try:
            port = validate_port(self.port_edit.text(), default=8088)
            host = validate_host_header(self.host_edit.text())
            args = self.ctx.cli.quick_tunnel_args(port, host)
            self.cmd_preview.setText("$ cloudflared " + " ".join(args))
        except Exception as exc:
            self.cmd_preview.setText(f"$ cloudflared tunnel ...（参数待修正：{exc}）")

    def _probe_port(self) -> None:
        try:
            port = validate_port(self.port_edit.text(), default=8088)
        except Exception as exc:
            notify_error(self, "端口非法", str(exc))
            return
        result = probe_local_port(port)
        if result.listening:
            self.port_hint.setText(f"✓ 端口 {port} 有服务监听：{result.detail}")
            self.port_hint.setStyleSheet(f"color: {SUCCESS};")
            notify_success(self, "端口可用", f"{port} 上有服务监听，可以启动隧道")
        else:
            self.port_hint.setText(f"✗ 端口 {port} 未检测到监听：{result.detail}")
            self.port_hint.setStyleSheet(f"color: {WARNING};")
            notify_warning(self, "端口无服务", f"{result.detail}；可点「启动测试服务」临时起一个演示页面")

    # ---------- 本地测试服务 ----------
    def _demo_quick_start(self) -> None:
        """一键：启动本地测试服务 → 填入本地端口 → 浏览器打开确认。

        用户要的是「在本地启动一个网页供测试穿透」，而不是记住三个按钮的
        先后顺序。已经启动过就只补后两步，不重复拉起服务。
        """
        if not self.ctx.services.demo.running:
            self._demo_start()
            if not self.ctx.services.demo.running:
                return  # 启动失败，_demo_start 已经报过错
        port = self.ctx.services.demo.port
        if not port:
            notify_warning(self, "测试服务未运行", "无法获取端口，请重试")
            return
        self.port_edit.setText(str(port))
        # 本机先打开确认页面能访问，再去建隧道——顺序反了会让人怀疑是
        # 隧道的问题，其实本地服务没起来。
        self._demo_open_local()
        notify_success(
            self,
            "已就绪",
            f"测试服务端口 {port} 已填入本地端口，浏览器已打开本机页面。"
            "现在点「启动快速隧道」即可获得公网地址。",
        )

    def _demo_start(self) -> None:
        text = self.demo_port_edit.text().strip()
        port = 0
        if text:
            try:
                port = validate_port(text, default=0)
            except Exception as exc:
                notify_error(self, "端口非法", str(exc))
                return
        try:
            info = self.ctx.services.demo.start(port)
        except RuntimeError as exc:
            notify_error(self, "测试服务启动失败", str(exc))
            return
        self.demo_port_edit.setText(str(info.port))
        self.demo_url_label.setText(info.url)
        self.demo_url_label.setStyleSheet(self._url_qss(active=True))
        self.demo_token_label.setText(f"会话校验码 {info.token} · 公网访问时页面显示的校验码应与之一致")
        self.demo_pill.set_status("运行中 · 仅监听 127.0.0.1", SUCCESS)
        self._demo_timer.start()
        notify_success(self, "测试服务已启动", f"{info.url}（本机可直接打开）")
        self._demo_sync_buttons()

    def _demo_stop(self) -> None:
        self.ctx.services.demo.stop()
        self._demo_timer.stop()
        self.demo_url_label.setText("未启动")
        self.demo_url_label.setStyleSheet(self._url_qss(active=False))
        self.demo_token_label.setText("")
        self.demo_hits_label.setText("尚无访问记录")
        self.demo_pill.set_status("未启动", WARNING)
        notify_info(self, "测试服务已停止", "本地演示页面已关闭")
        self._demo_sync_buttons()

    def _demo_sync_buttons(self) -> None:
        running = self.ctx.services.demo.running
        self.demo_start_btn.setEnabled(not running)
        self.demo_stop_btn.setEnabled(running)
        self.demo_fill_btn.setEnabled(running)
        self.demo_open_btn.setEnabled(running)
        self.demo_port_edit.setEnabled(not running)
        # 服务已在跑时它不该还能点：后续步骤由「填入本地端口」「本机打开」
        # 各自负责，重复一键入口只会让人以为还能再启动一次。
        self.demo_quick_btn.setEnabled(not running)

    def _demo_fill_port(self) -> None:
        port = self.ctx.services.demo.port
        if not port:
            notify_warning(self, "测试服务未运行", "先点「启动测试服务」")
            return
        self.port_edit.setText(str(port))
        notify_success(self, "已填入本地端口", f"本地端口 = {port}，现在可以启动隧道")

    def _demo_open_local(self) -> None:
        url = self.demo_url_label.text()
        if self.ctx.services.demo.running:
            QDesktopServices.openUrl(QUrl(url))
        else:
            notify_warning(self, "测试服务未运行", "先点「启动测试服务」")

    def _demo_refresh_hits(self) -> None:
        if not self.ctx.services.demo.running:
            self._demo_timer.stop()
            return
        hits = self.ctx.services.demo.state.snapshot()
        if not hits:
            self.demo_hits_label.setText("尚无访问记录 · 用公网地址访问一次即可看到")
            return
        lines = []
        for hit in hits[-3:][::-1]:
            lines.append(f"{hit.when}  {hit.method} {hit.path}  来自 {hit.client}  Host={hit.host_header or '（空）'}")
        self.demo_hits_label.setText("最近访问（共 {} 次）\n{}".format(len(hits), "\n".join(lines)))


    def _on_auto_copy(self, checked: bool) -> None:
        self._auto_copy = checked

    def _append_history(self, url: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self._history.insert(0, (url, stamp))
        self.history_combo.clear()
        for item_url, item_stamp in self._history:
            self.history_combo.addItem(f"{item_stamp}  {item_url}")
        self.history_combo.setCurrentIndex(0)
        self.history_hint.setText(f"共 {len(self._history)} 个地址 · 记录时间仅供核对，不代表地址仍有效")

    def _copy_history(self) -> None:
        index = self.history_combo.currentIndex()
        if not self._history or index < 0 or index >= len(self._history):
            notify_warning(self, "暂无历史地址", "先启动一次快速隧道")
            return
        url = self._history[index][0]
        QGuiApplication.clipboard().setText(url)
        notify_success(self, "已复制历史地址", f"{url}（历史地址可能已失效）")

    def _open_history(self) -> None:
        index = self.history_combo.currentIndex()
        if not self._history or index < 0 or index >= len(self._history):
            notify_warning(self, "暂无历史地址", "先启动一次快速隧道")
            return
        QDesktopServices.openUrl(QUrl(self._history[index][0]))

    def _on_url(self, url: str) -> None:
        if url:
            self.url_label.setText(url)
            self.url_label.setStyleSheet(self._url_qss(active=True))
            self.pill.set_status("运行中 · 临时地址有效", SUCCESS)
            self.copy_btn.setEnabled(True)
            self.open_btn.setEnabled(True)
            self._append_history(url)
            if self._auto_copy:
                QGuiApplication.clipboard().setText(url)
                notify_success(self, "地址已自动复制", url)
        else:
            self.url_label.setText("尚未启动")
            self.url_label.setStyleSheet(self._url_qss(active=False))
            self.pill.set_status("未运行", WARNING)
            self.copy_btn.setEnabled(False)
            self.open_btn.setEnabled(False)

    def _on_state(self, state: OpState) -> None:
        busy = state.value != "idle"
        running = self.ctx.quick_process is not None
        self.port_edit.setEnabled(not busy and not running)
        self.host_edit.setEnabled(not busy and not running)
        self.probe_btn.setEnabled(not busy and not running)
        self.start_btn.setEnabled(not busy and not running)
        self.stop_btn.setEnabled(not busy and running)
        if state == OpState.STARTING:
            self.pill.set_status("启动中…", ACCENT)

    def _start(self) -> None:
        def work(cancel):
            return self.ctx.services.quick.start(
                self.port_edit.text(),
                self.host_edit.text(),
                cancel=cancel,
                on_url=lambda url: self.signals.quick_url_changed.emit(url),
            )

        def ok(url: str) -> None:
            self.signals.quick_url_changed.emit(url)
            self._on_state(OpState.IDLE)
            notify_success(self, "快速隧道已启动", url)

        def err(msg: str) -> None:
            self.signals.quick_url_changed.emit("")
            self._on_state(OpState.IDLE)
            notify_error(self, "启动失败", msg)

        self.controller.run(OpState.STARTING, work, on_success=ok, on_error=err)

    def _stop(self) -> None:
        def work(_cancel):
            return self.ctx.services.quick.stop()

        self.controller.run(
            OpState.STOPPING,
            work,
            on_success=lambda _: (
                self.signals.quick_url_changed.emit(""),
                self._on_state(OpState.IDLE),
                notify_info(self, "已停止", "临时地址已失效"),
            ),
            on_error=lambda msg: notify_error(self, "停止失败", msg),
        )

    def _copy_url(self) -> None:
        url = self.ctx.quick_url
        if url:
            QGuiApplication.clipboard().setText(url)
            notify_success(self, "已复制", url)
        else:
            notify_warning(self, "暂无地址", "请先启动快速隧道")

    def _open_url(self) -> None:
        url = self.ctx.quick_url
        if url:
            QDesktopServices.openUrl(QUrl(url))
        else:
            notify_warning(self, "暂无地址", "请先启动快速隧道")
