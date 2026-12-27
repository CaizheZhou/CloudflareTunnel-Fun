"""标签页 3 · 账号与凭据（FR-10 ~ FR-12）。"""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    FluentIcon,
    PasswordLineEdit,
    PrimaryPushButton,
    PushButton,
    ToolButton,
)

from ...core.models import OpState
from ...core.theme import palette
from ..common import DANGER, SUCCESS, WARNING, PageHeader, SectionCard, StatusPill, notify_error, notify_success, notify_warning


class AccountTab(QWidget):
    def __init__(self, ctx, controller, signals, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.controller = controller
        self.signals = signals
        self.setObjectName("accountInterface")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(36, 28, 36, 24)
        outer.setSpacing(20)
        outer.addWidget(PageHeader("账号与凭据", "CLI 授权（cert.pem）与 Cloudflare API Token 是两套独立凭据，命名隧道需同时就绪"))

        row = QHBoxLayout()
        row.setSpacing(20)

        # 左卡：CLI 授权
        cert_card = SectionCard("CLI 浏览器授权", "由 cloudflared tunnel login 生成 ~/.cloudflared/cert.pem", self, FluentIcon.CERTIFICATE)
        self.cert_pill = StatusPill("未授权", WARNING, self)
        cert_card.body.addWidget(self.cert_pill)
        self.cert_path_label = CaptionLabel(str(self.ctx.paths.cert_path), self)
        self.cert_path_label.setWordWrap(True)
        cert_card.body.addWidget(self.cert_path_label)
        self.cert_info_label = CaptionLabel("", self)
        self.cert_info_label.setWordWrap(True)
        cert_card.body.addWidget(self.cert_info_label)
        self.open_dir_btn = PushButton(FluentIcon.FOLDER, "打开配置目录", self)
        self.open_dir_btn.setFixedHeight(32)
        self.open_dir_btn.clicked.connect(self._open_config_dir)
        cert_card.body.addWidget(self.open_dir_btn)
        self.login_btn = PrimaryPushButton(FluentIcon.GLOBE, "触发浏览器授权", self)
        self.login_btn.setFixedHeight(38)
        self.login_btn.clicked.connect(self._login)
        cert_card.body.addWidget(self.login_btn)
        cert_note = BodyLabel("点击后请在浏览器中选择要授权的 Cloudflare 账户与域名；授权输出进入底部日志，程序不会读取或打印 cert.pem 内容。", self)
        cert_note.setWordWrap(True)
        cert_note.setStyleSheet(f"color: {palette().text_secondary};")
        cert_card.body.addWidget(cert_note)
        cert_card.body.addStretch(1)
        row.addWidget(cert_card, 1)

        # 右卡：API Token
        token_card = SectionCard("Cloudflare API Token", "用于 Zone 识别与代理 CNAME 的精确增删", self, FluentIcon.KEY if hasattr(FluentIcon, "KEY") else FluentIcon.SETTING)
        self.token_pill = StatusPill("未配置 Token", WARNING, self)
        token_card.body.addWidget(self.token_pill)

        token_row = QHBoxLayout()
        token_row.setSpacing(8)
        self.token_edit = PasswordLineEdit(self)
        self.token_edit.setPlaceholderText("输入具备 Zone:Read、DNS:Edit、Cloudflare Tunnel:Edit 权限的 Token")
        self.eye_btn = ToolButton(FluentIcon.VIEW if hasattr(FluentIcon, "VIEW") else FluentIcon.INFO, self)
        self.eye_btn.setFixedSize(36, 36)
        self.eye_btn.setToolTip("显示 / 隐藏明文")
        self.eye_btn.clicked.connect(self._toggle_eye)
        token_row.addWidget(self.token_edit, 1)
        token_row.addWidget(self.eye_btn)
        token_card.body.addLayout(token_row)

        btns = QHBoxLayout()
        btns.setSpacing(10)
        self.save_btn = PrimaryPushButton(FluentIcon.SAVE_COPY, "保存 Token", self)
        self.save_btn.setFixedHeight(38)
        self.clear_btn = PushButton(FluentIcon.DELETE, "清除", self)
        self.clear_btn.setFixedHeight(38)
        self.save_btn.clicked.connect(self._save_token)
        self.clear_btn.clicked.connect(self._clear_token)
        btns.addWidget(self.save_btn)
        btns.addWidget(self.clear_btn)
        btns.addStretch(1)
        token_card.body.addLayout(btns)

        self.token_hint = CaptionLabel("", self)
        self.token_hint.setWordWrap(True)
        token_card.body.addWidget(self.token_hint)
        self.token_info_label = CaptionLabel("", self)
        self.token_info_label.setWordWrap(True)
        token_card.body.addWidget(self.token_info_label)
        warn = BodyLabel(
            "安全提示：Token 按清单明文保存在 ~/.cftunfun/config.json（已收紧文件权限），"
            "界面不回显明文，日志与错误不输出 Token；仅授予最小权限并建议每 90 天轮换。",
            self,
        )
        warn.setWordWrap(True)
        warn.setStyleSheet("color: rgba(245,166,35,0.85);")
        token_card.body.addWidget(warn)
        token_card.body.addStretch(1)
        row.addWidget(token_card, 1)
        outer.addLayout(row)
        outer.addStretch(1)

        controller.stateChanged.connect(self._on_state)
        self.refresh()
        self.signals.credentials_changed.connect(self.refresh)

    def refresh(self) -> None:
        try:
            cert_ok = self.ctx.paths.cert_path.is_file()
            token_ok = bool(self.ctx.config.api_token)
            corrupted = False
        except Exception as exc:
            self.ctx.log_bus.error(f"读取本地凭据状态失败：{exc}")
            cert_ok, token_ok, corrupted = self.ctx.paths.cert_path.is_file(), False, True
        self.cert_pill.set_status("已授权 · cert.pem 就绪" if cert_ok else "未授权", SUCCESS if cert_ok else WARNING)
        self.token_pill.set_status("Token 已配置" if token_ok else ("配置损坏" if corrupted else "未配置 Token"), SUCCESS if token_ok else DANGER)
        self.token_hint.setText(
            "当前账号页仅展示是否已配置，不回显明文；保存或清除后立即同步到隧道创建流程。"
            if not corrupted
            else "配置文件解析失败，请检查 ~/.cftunfun/config.json 后重试。"
        )
        self.clear_btn.setEnabled(token_ok)
        self._refresh_file_info(cert_ok, token_ok)

    def _refresh_file_info(self, cert_ok: bool, token_ok: bool) -> None:
        def info(path) -> str:
            try:
                stat = path.stat()
                stamp = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
                return f"文件 {stat.st_size} 字节 · 修改于 {stamp}"
            except OSError:
                return "无法读取文件状态（可能被外部程序占用）"

        self.cert_info_label.setText(info(self.ctx.paths.cert_path) if cert_ok else "尚未生成 cert.pem；完成浏览器授权后自动出现")
        cfg = self.ctx.paths.config_path
        self.token_info_label.setText(
            f"配置文件最近修改：{info(cfg) if cfg.exists() else '尚未创建'}；建议每 90 天轮换一次 Token"
            if token_ok
            else "配置文件：" + (info(cfg) if cfg.exists() else "尚未创建")
        )

    def _open_config_dir(self) -> None:
        self.ctx.paths.ensure_dirs()
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.ctx.paths.cftunfun_dir)))

    def _toggle_eye(self) -> None:
        if self.token_edit.echoMode().name == "Password":
            from PySide6.QtWidgets import QLineEdit

            self.token_edit.setEchoMode(QLineEdit.EchoMode.Normal)
            self.eye_btn.setToolTip("隐藏明文")
        else:
            from PySide6.QtWidgets import QLineEdit

            self.token_edit.setEchoMode(QLineEdit.EchoMode.Password)
            self.eye_btn.setToolTip("显示明文")

    def _on_state(self, state: OpState) -> None:
        busy = state.value != "idle"
        self.login_btn.setEnabled(not busy)
        self.save_btn.setEnabled(not busy)
        self.clear_btn.setEnabled(not busy and bool(self.ctx.config.api_token))
        self.login_btn.setText("授权中…" if state == OpState.AUTHORIZING else "触发浏览器授权")

    def _login(self) -> None:
        def work(cancel):
            return self.ctx.services.auth.login(cancel)

        self.controller.run(
            OpState.AUTHORIZING,
            work,
            on_success=lambda _: (self.refresh(), self.signals.credentials_changed.emit(), notify_success(self, "授权成功", "已检测到 cert.pem")),
            on_error=lambda msg: (self.refresh(), notify_error(self, "授权未完成", msg)),
        )

    def _save_token(self) -> None:
        try:
            self.ctx.services.auth.save_token(self.token_edit.text())
            self.token_edit.clear()
            self.refresh()
            self.signals.credentials_changed.emit()
            notify_success(self, "Token 已配置", "已保存至 ~/.cftunfun/config.json，不会回显明文")
        except Exception as exc:
            notify_error(self, "保存失败", str(exc))

    def _clear_token(self) -> None:
        self.ctx.services.auth.clear_token()
        self.refresh()
        self.signals.credentials_changed.emit()
        notify_warning(self, "已清除", "本地 API Token 已移除")
