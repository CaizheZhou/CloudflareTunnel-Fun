"""标签页 2 · 命名隧道与域名绑定（FR-13 ~ FR-17）。"""

from __future__ import annotations

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel,
    FluentIcon,
    LineEdit,
    PrimaryPushButton,
    StrongBodyLabel,
    SwitchButton,
)

from ...core.models import OpState
from ...core.validators import validate_fqdn, validate_host_header, validate_port, validate_tunnel_name
from ...core.theme import palette
from ..common import ACCENT, SUCCESS, WARNING, PageHeader, SectionCard, StatusPill, notify_error, notify_success


class _StageBridge(QObject):
    stage = Signal(str)


_STEPS = [
    "创建隧道并解析 UUID",
    "生成 ~/.cloudflared/config.yml 与 ingress",
    "识别 Cloudflare 托管 Zone",
    "创建代理 CNAME（精确匹配）",
    "保存本地隧道元数据",
    "启动隧道（系统服务 / GUI 内运行）",
]


class NamedTunnelTab(QWidget):
    def __init__(self, ctx, controller, signals, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.controller = controller
        self.signals = signals
        self.setObjectName("namedTunnelInterface")
        self._bridge = _StageBridge(self)
        self._bridge.stage.connect(self._on_stage)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(36, 28, 36, 24)
        outer.setSpacing(18)
        outer.addWidget(PageHeader("命名隧道与域名绑定", "一次提交完成创建隧道、配置 ingress、识别 Zone、创建代理 CNAME 与本地记录"))

        pre = QHBoxLayout()
        pre.setSpacing(10)
        self.cert_pill = StatusPill("cert.pem 未授权", WARNING, self)
        self.token_pill = StatusPill("API Token 未配置", WARNING, self)
        self.mode_pill = StatusPill("运行方式：GUI 内运行", ACCENT, self)
        pre.addWidget(self.cert_pill)
        pre.addWidget(self.token_pill)
        pre.addWidget(self.mode_pill)
        pre.addStretch(1)
        outer.addLayout(pre)

        card = SectionCard("创建配置", "命名隧道要求 cert.pem 与 API Token 同时就绪，且域名已托管在 Cloudflare", self, FluentIcon.LINK)
        grid = QGridLayout()
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(14)

        grid.addWidget(StrongBodyLabel("隧道名", self), 0, 0)
        self.name_edit = LineEdit(self)
        self.name_edit.setPlaceholderText("小写字母、数字、连字符，如 my-dev-tunnel")
        grid.addWidget(self.name_edit, 0, 1)

        grid.addWidget(StrongBodyLabel("完整域名", self), 1, 0)
        self.domain_edit = LineEdit(self)
        self.domain_edit.setPlaceholderText("dev.example.com（不含 https:// 与路径）")
        grid.addWidget(self.domain_edit, 1, 1)

        grid.addWidget(StrongBodyLabel("本地端口", self), 2, 0)
        self.port_edit = LineEdit(self)
        self.port_edit.setPlaceholderText("1–65535，需填本机已有 HTTP 服务的端口")
        grid.addWidget(self.port_edit, 2, 1)

        grid.addWidget(StrongBodyLabel("Host 请求头（可选）", self), 3, 0)
        self.host_edit = LineEdit(self)
        self.host_edit.setPlaceholderText("写入 config.yml 的 originRequest.httpHostHeader")
        grid.addWidget(self.host_edit, 3, 1)
        card.body.addLayout(grid)

        svc_row = QHBoxLayout()
        svc_row.setSpacing(12)
        svc_row.addWidget(StrongBodyLabel("安装为系统服务 / 开机自启", self))
        self.service_switch = SwitchButton(self)
        self.service_switch.checkedChanged.connect(self._on_service_toggle)
        svc_row.addWidget(self.service_switch)
        svc_row.addStretch(1)
        svc_row.addWidget(CaptionLabel("Windows 需管理员权限；失败时自动回退 GUI 内运行", self))
        card.body.addLayout(svc_row)

        submit_row = QHBoxLayout()
        self.submit_btn = PrimaryPushButton(FluentIcon.ADD, "一键创建并绑定域名", self)
        self.submit_btn.setFixedHeight(40)
        self.submit_btn.setFixedWidth(220)
        self.submit_btn.clicked.connect(self._submit)
        submit_row.addWidget(self.submit_btn)
        submit_row.addStretch(1)
        card.body.addLayout(submit_row)
        outer.addWidget(card)

        preview_card = SectionCard("将要产生的变更（只读预览）", "展示按当前输入生成的 config.yml ingress 与代理 CNAME 目标，不提供在线编辑配置文件", self, FluentIcon.DOCUMENT)
        self.preview_label = CaptionLabel("", self)
        self.preview_label.setWordWrap(True)
        self.preview_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.preview_label.setStyleSheet(self._preview_qss())
        preview_card.body.addWidget(self.preview_label)
        outer.addWidget(preview_card)
        for widget in (self.name_edit, self.domain_edit, self.port_edit, self.host_edit):
            widget.textChanged.connect(self._update_preview)
        self._update_preview()

        steps_card = SectionCard("执行流程", "CLI 与 API 操作不具备原子事务，每一步结果都会写入底部日志", self, FluentIcon.COMPLETED)
        self.step_labels: list[QLabel] = []
        for index, text in enumerate(_STEPS, 1):
            label = QLabel(f"{index}. {text}", self)
            label.setStyleSheet(f"color: {palette().text_secondary}; padding: 3px 0;")
            steps_card.body.addWidget(label)
            self.step_labels.append(label)
        outer.addWidget(steps_card)
        outer.addStretch(1)

        controller.stateChanged.connect(self._on_state)
        signals.credentials_changed.connect(self.refresh_prereqs)
        signals.named_changed.connect(self._on_named_changed)
        self.refresh_prereqs()

    def _update_preview(self) -> None:
        try:
            name = validate_tunnel_name(self.name_edit.text())
            domain = validate_fqdn(self.domain_edit.text())
            port = validate_port(self.port_edit.text())
            host = validate_host_header(self.host_edit.text())
        except Exception as exc:
            self.preview_label.setText(f"参数待补全或修正：{exc}")
            return
        lines = [
            f"cloudflared tunnel create {name}",
            f"config.yml → ingress:  - hostname: {domain}",
            f"                       service: http://localhost:{port}",
        ]
        if host:
            lines.append(f"                       originRequest.httpHostHeader: {host}")
        lines.append("                     - service: http_status:404")
        lines.append(f"代理 CNAME:  {domain}  →  <新隧道UUID>.cfargotunnel.com（proxied）")
        lines.append("运行方式:  " + ("系统服务 / 开机自启" if self.service_switch.isChecked() else "GUI 内运行（关闭窗口即终止）"))
        self.preview_label.setText("\n".join(lines))

    def refresh_prereqs(self) -> None:
        cert_ok = self.ctx.paths.cert_path.is_file()
        token_ok = bool(self.ctx.config.api_token)
        self.cert_pill.set_status("cert.pem 已授权" if cert_ok else "cert.pem 未授权", SUCCESS if cert_ok else WARNING)
        self.token_pill.set_status("API Token 已配置" if token_ok else "API Token 未配置", SUCCESS if token_ok else WARNING)

    def _on_service_toggle(self, checked: bool) -> None:
        self.mode_pill.set_status("运行方式：系统服务 / 开机自启" if checked else "运行方式：GUI 内运行", ACCENT)
        self._update_preview()

    def _on_named_changed(self, name: str) -> None:
        if name:
            self.mode_pill.set_status(f"GUI 内运行中：{name}", SUCCESS)
        else:
            self._on_service_toggle(self.service_switch.isChecked())

    def _on_state(self, state: OpState) -> None:
        busy = state.value != "idle"
        for widget in (self.name_edit, self.domain_edit, self.port_edit, self.host_edit, self.service_switch, self.submit_btn):
            widget.setEnabled(not busy)
        self.submit_btn.setText("创建中…" if state == OpState.CREATING else "一键创建并绑定域名")

    def _on_stage(self, stage_text: str) -> None:
        for index, text in enumerate(_STEPS):
            if str(index + 1) in stage_text and "步骤" in stage_text:
                for j in range(index):
                    self.step_labels[j].setStyleSheet(f"color: {palette().success}; padding: 3px 0;")
                self.step_labels[index].setStyleSheet(f"color: {palette().accent}; font-weight: 600; padding: 3px 0;")
                break
        if "已在 GUI 内启动" in stage_text or "系统服务/开机自启安装成功" in stage_text:
            for label in self.step_labels:
                label.setStyleSheet(f"color: {palette().success}; padding: 3px 0;")

    def _submit(self) -> None:
        def work(cancel):
            return self.ctx.services.named.create(
                self.name_edit.text(),
                self.domain_edit.text(),
                self.port_edit.text(),
                install_service=self.service_switch.isChecked(),
                host_value=self.host_edit.text(),
                cancel=cancel,
                on_stage=lambda text: self._bridge.stage.emit(text),
            )

        def ok(record) -> None:
            self.signals.tunnels_changed.emit()
            if not self.ctx.named_process:
                self.signals.named_changed.emit("")
            else:
                self.signals.named_changed.emit(record.name)
            notify_success(self, "命名隧道创建完成", f"{record.domain} → {record.cf_target}")

        def err(msg: str) -> None:
            self.signals.tunnels_changed.emit()
            notify_error(self, "命名隧道创建失败", msg)

        self.controller.run(OpState.CREATING, work, on_success=ok, on_error=err)

    def _preview_qss(self) -> str:
        p = palette()
        return (
            f"background: {p.code_bg}; border-radius: 6px; padding: 10px 12px;"
            f"font-family: 'Cascadia Code', 'Consolas', monospace; color: {p.cmd_text};"
        )

    def refresh_theme(self) -> None:
        if hasattr(self, "preview_label"):
            self.preview_label.setStyleSheet(self._preview_qss())
