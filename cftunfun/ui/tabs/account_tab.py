"""标签页 3 · 账号与凭据（FR-10 ~ FR-12）。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    FluentIcon,
    MessageBox,
    PasswordLineEdit,
    PrimaryPushButton,
    PushButton,
    StrongBodyLabel,
    ToolButton,
)

from ...core.models import OpState, TokenCheckResult
from ...core.theme import palette
from ..common import DANGER, SUCCESS, WARNING, PageHeader, SectionCard, StatusPill, fill_message_box, notify_error, notify_success, notify_warning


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

        # 搬运卡片放在标题正下方：账号页内容较长，放底部会被挤出可视区
        outer.addWidget(self._build_transfer_card())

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

        # 创建入口：直达 Cloudflare 后台的 API Token 页面 + 本程序需要的勾选说明
        create_row = QHBoxLayout()
        create_row.setSpacing(10)
        self.create_btn = PushButton(FluentIcon.LINK, "创建 Token", self)
        self.create_btn.setFixedHeight(34)
        self.create_btn.setToolTip("打开 Cloudflare 后台的 API Token 页面，并显示需要勾选的权限")
        self.create_btn.clicked.connect(self._show_create_guide)
        create_row.addWidget(self.create_btn)
        create_row.addStretch(1)
        token_card.body.addLayout(create_row)

        token_row = QHBoxLayout()
        token_row.setSpacing(8)
        self.token_edit = PasswordLineEdit(self)
        self.token_edit.setPlaceholderText("输入具备 Zone:Read、DNS:Edit、Cloudflare Tunnel:Edit 权限的 Token")
        self.eye_btn = ToolButton(FluentIcon.VIEW if hasattr(FluentIcon, "VIEW") else FluentIcon.INFO, self)
        self.eye_btn.setFixedSize(36, 36)
        self.eye_btn.setToolTip("显示 / 隐藏明文")
        self.eye_btn.clicked.connect(self._toggle_eye)
        self.token_edit.textChanged.connect(self._sync_token_buttons)
        token_row.addWidget(self.token_edit, 1)
        token_row.addWidget(self.eye_btn)
        token_card.body.addLayout(token_row)

        btns = QHBoxLayout()
        btns.setSpacing(10)
        self.save_btn = PrimaryPushButton(FluentIcon.SAVE_COPY, "保存 Token", self)
        self.save_btn.setFixedHeight(38)
        self.clear_btn = PushButton(FluentIcon.DELETE, "清除", self)
        self.clear_btn.setFixedHeight(38)
        self.check_btn = PushButton(FluentIcon.SYNC, "检测权限", self)
        self.check_btn.setFixedHeight(38)
        self.check_btn.setToolTip("用该 Token 实测 Zone:Read、DNS:Edit、Cloudflare Tunnel:Edit 三项权限")
        self.save_btn.clicked.connect(self._save_token)
        self.clear_btn.clicked.connect(self._clear_token)
        self.check_btn.clicked.connect(self._check_token)
        btns.addWidget(self.save_btn)
        btns.addWidget(self.check_btn)
        btns.addWidget(self.clear_btn)
        btns.addStretch(1)
        token_card.body.addLayout(btns)

        # 权限检测结果：三项权限逐行显示实测结论
        self.check_pill = StatusPill("尚未检测权限", WARNING, self)
        token_card.body.addWidget(self.check_pill)
        self.scope_table = QTableWidget(3, 3, self)
        self.scope_table.setHorizontalHeaderLabels(["权限", "实测结果", "用途"])
        self.scope_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.scope_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.scope_table.verticalHeader().setVisible(False)
        self.scope_table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scope_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scope_table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        scope_header = self.scope_table.horizontalHeader()
        scope_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        scope_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        scope_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.scope_table.setColumnWidth(0, 168)
        self.scope_table.setColumnWidth(1, 132)
        for index in range(3):
            self.scope_table.setItem(index, 0, QTableWidgetItem("—"))
            self.scope_table.setItem(index, 1, QTableWidgetItem("未检测"))
            self.scope_table.setItem(index, 2, QTableWidgetItem(""))
        self.scope_table.setFixedHeight(
            scope_header.sizeHint().height()
            + self.scope_table.verticalHeader().defaultSectionSize() * 3
            + 4
        )
        token_card.body.addWidget(self.scope_table)
        self.check_note = CaptionLabel(
            "检测方式为对各权限对应的端点发一次只读请求（403 即权限不足），"
            "不会写入或删除任何数据。",
            self,
        )
        self.check_note.setWordWrap(True)
        token_card.body.addWidget(self.check_note)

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

    # ---------- 账号数据搬运（导出 / 导入） ----------
    def _build_transfer_card(self) -> SectionCard:
        """一键把账号数据搬到另一台电脑：导出一个 zip，那边导入即可。"""
        card = SectionCard(
            "账号数据一键搬运",
            "导出 / 导入的是账号凭据（API Token、cert.pem、命名隧道记录），"
            "不含主题、端口等本机偏好",
            self,
            FluentIcon.SAVE,
        )

        row = QHBoxLayout()
        row.setSpacing(10)
        self.export_btn = PrimaryPushButton(FluentIcon.SAVE, "导出账号数据", self)
        self.export_btn.setFixedHeight(36)
        self.export_btn.setToolTip("把当前账号数据打包成一个 zip，可拷到另一台电脑直接导入")
        self.export_btn.clicked.connect(self._export_account)
        self.import_btn = PushButton(FluentIcon.DOWNLOAD, "导入账号数据", self)
        self.import_btn.setFixedHeight(36)
        self.import_btn.setToolTip("选择之前导出的 zip，整份替换本机账号数据（导入前会自动备份）")
        self.import_btn.clicked.connect(self._import_account)
        row.addWidget(self.export_btn)
        row.addWidget(self.import_btn)
        row.addStretch(1)
        card.body.addLayout(row)

        self.transfer_note = CaptionLabel(
            "导出包内含 API Token 与 cert.pem，等于账号控制权，请勿发给不可信的人；"
            "导入会整份替换本机账号数据，覆盖前自动备份到 ~/.cftunfun/backup/。",
            self,
        )
        self.transfer_note.setWordWrap(True)
        card.body.addWidget(self.transfer_note)
        return card

    def _export_account(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        default = f"cftunfun-account-{datetime.now():%Y%m%d-%H%M}.zip"
        path, _ = QFileDialog.getSaveFileName(
            self, "导出账号数据", default, "CftunFun 账号包 (*.zip)"
        )
        if not path:
            return
        try:
            snapshot = self.ctx.services.transfer.export_to(Path(path))
        except Exception as exc:
            notify_error(self, "导出失败", str(exc))
            return
        notify_success(
            self,
            "账号数据已导出",
            f"{Path(path).name}：{snapshot.tunnel_count} 条隧道记录"
            f"{'，含 cert.pem' if snapshot.has_cert else '，未含 cert.pem'}",
        )
        self.refresh()

    def _import_account(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        path, _ = QFileDialog.getOpenFileName(
            self, "导入账号数据", "", "CftunFun 账号包 (*.zip)"
        )
        if not path:
            return
        try:
            preview = self.ctx.services.transfer.preview(Path(path))
        except Exception as exc:
            notify_error(self, "导入包无效", str(exc))
            return

        # 先让用户看清包里有什么，再决定是否整份替换
        box = MessageBox(
            "导入账号数据",
            f"将用该包整份替换本机的账号数据。\n\n"
            f"导出时间：{preview['exported_at'] or '未知'}\n"
            f"API Token：{'有' if preview['has_token'] else '无'}\n"
            f"命名隧道：{preview['tunnel_count']} 条\n"
            f"cert.pem：{'有' if preview['has_cert'] else '无'}\n\n"
            f"覆盖前会自动备份现有数据。",
            self,
        )
        box.yesButton.setText("导入并替换")
        box.cancelButton.setText("取消")
        fill_message_box(box, min_width=560)
        if not box.exec():
            return
        try:
            snapshot = self.ctx.services.transfer.import_from(Path(path))
        except Exception as exc:
            notify_error(self, "导入失败", str(exc))
            return
        notify_success(
            self,
            "账号数据已导入",
            f"已载入 {snapshot.tunnel_count} 条隧道记录"
            f"{'，cert.pem 已就位' if snapshot.has_cert else ''}；重启后生效。",
        )
        self.refresh()
        self.signals.credentials_changed.emit()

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
        self.clear_btn.setEnabled(token_ok and not self.ctx.is_busy())
        self.check_btn.setEnabled(self._has_token() and not self.ctx.is_busy())
        if not self._has_token():
            # 没有 Token 时残留的检测结果会误导用户，直接复位
            self._reset_check_view()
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
        self.clear_btn.setEnabled(not busy and self._has_saved_token())
        # 输入框里刚粘的 Token 也能直接检测，不必先保存
        self.check_btn.setEnabled(not busy and self._has_token())
        self.check_btn.setText("检测中…" if state == OpState.REFRESHING else "检测权限")
        self.login_btn.setText("授权中…" if state == OpState.AUTHORIZING else "触发浏览器授权")

    def _has_saved_token(self) -> bool:
        try:
            return bool(self.ctx.config.api_token)
        except Exception:
            return False

    def _has_token(self) -> bool:
        """输入框里粘了 Token，或已保存过——两种情况都可以检测。"""
        return bool(self.token_edit.text().strip()) or self._has_saved_token()

    def _sync_token_buttons(self, _text: str = "") -> None:
        """输入框内容变化时同步按钮：粘上 Token 即可点「检测权限」，无需先保存。"""
        busy = self.ctx.is_busy()
        self.check_btn.setEnabled(self._has_token() and not busy)
        self.clear_btn.setEnabled(self._has_saved_token() and not busy)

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
            # 换了 Token，上一次的检测结论就不再适用
            self._reset_check_view()
            self.refresh()
            self.signals.credentials_changed.emit()
            notify_success(self, "Token 已配置", "已保存至 ~/.cftunfun/config.json，建议接着点「检测权限」")
        except Exception as exc:
            notify_error(self, "保存失败", str(exc))

    def _clear_token(self) -> None:
        self.ctx.services.auth.clear_token()
        self.token_edit.clear()
        self._reset_check_view()
        self.refresh()
        self.signals.credentials_changed.emit()
        notify_warning(self, "已清除", "本地 API Token 已移除")

    # ---------- 创建 Token 引导 ----------
    def _show_create_guide(self) -> None:
        """打开 Cloudflare 后台的 Token 页面，并说明本程序需要哪些权限。"""
        from ...services.token_check_service import TOKEN_CREATE_URL

        if self._build_create_guide_box().exec():
            QDesktopServices.openUrl(QUrl(TOKEN_CREATE_URL))

    def _build_create_guide_box(self) -> MessageBox:
        """构建「创建 Token」引导弹窗（单独成函数便于离屏渲染验证）。

        地址无法预填权限——Cloudflare 创建页只接受 to= 参数定位页面，
        不支持传权限模板，所以勾选清单必须在这里讲清楚。
        """
        from ...services.token_check_service import TOKEN_CREATE_URL, required_scope_lines

        box = MessageBox("创建 Cloudflare API Token", "", self.window() or self)
        box.yesButton.setText("打开创建页面")
        box.cancelButton.setText("关闭")

        container = QWidget(box.widget)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(10)

        layout.addWidget(
            BodyLabel("本程序需要下列三项权限。创建 Token 时按此勾选即可，不要授予更多。", container)
        )
        table = QTableWidget(3, 2, container)
        table.setHorizontalHeaderLabels(["权限", "用途"])
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        head = table.horizontalHeader()
        head.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        head.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        table.setColumnWidth(0, 260)
        for index, (scope, why) in enumerate(required_scope_lines()):
            table.setItem(index, 0, QTableWidgetItem(scope))
            table.setItem(index, 1, QTableWidgetItem(why))
        table.setFixedHeight(
            head.sizeHint().height() + table.verticalHeader().defaultSectionSize() * 3 + 4
        )
        layout.addWidget(table)

        layout.addWidget(StrongBodyLabel("操作步骤", container))
        steps = [
            "点击下方「打开创建页面」，浏览器会打开 Cloudflare 后台的 API Token 页面",
            "选择「创建自定义 Token」，名称随意，例如 cftunfun",
            "在权限里依次添加上表三项，账号资源选你实际要用的账号",
            "创建后复制 Token —— 页面只显示一次，关闭后无法再查看",
            "回到本页粘贴，点「保存 Token」，再点「检测权限」确认三项都通过",
        ]
        for index, text in enumerate(steps, 1):
            step = BodyLabel(f"{index}.  {text}", container)
            step.setWordWrap(True)
            layout.addWidget(step)

        url_label = CaptionLabel(TOKEN_CREATE_URL, container)
        url_label.setWordWrap(True)
        url_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        url_label.setStyleSheet(f"color: {palette().text_secondary};")
        layout.addWidget(url_label)

        tip = CaptionLabel(
            "创建页只支持通过 to= 参数定位页面，无法预填权限，勾选需在页面里手动完成；"
            "该页面需要先登录 Cloudflare 账号。",
            container,
        )
        tip.setWordWrap(True)
        layout.addWidget(tip)

        fill_message_box(box, container, min_width=608)
        return box

    # ---------- 权限检测 ----------
    def _reset_check_view(self) -> None:
        for index in range(3):
            self.scope_table.item(index, 0).setText("—")
            self.scope_table.item(index, 1).setText("未检测")
            self.scope_table.item(index, 2).setText("")
        self.check_pill.set_status("尚未检测权限", WARNING)

    def _apply_check_result(self, result: TokenCheckResult) -> None:
        for index, check in enumerate(result.checks[:3]):
            self.scope_table.item(index, 0).setText(check.label)
            self.scope_table.item(index, 1).setText("✓ 具备" if check.ok else "✗ 缺失")
            self.scope_table.item(index, 2).setText(check.detail or check.purpose)
        if result.all_ok:
            self.check_pill.set_status("三项权限全部具备", SUCCESS)
        else:
            labels = "、".join(c.label for c in result.missing)
            self.check_pill.set_status(f"缺少：{labels}", DANGER)

    def _check_token(self) -> None:
        """实测当前输入框（为空则用已保存）的 Token 权限。"""
        raw = self.token_edit.text().strip()
        if not raw:
            try:
                raw = self.ctx.config.api_token
            except Exception:
                raw = ""
        if not raw:
            notify_warning(self, "没有可检测的 Token", "请先粘贴 Token 或保存后再检测")
            return

        def work(cancel):
            return self.ctx.services.token_check.check(raw, cancel=cancel)

        def ok(result: TokenCheckResult) -> None:
            self._apply_check_result(result)
            self._on_state(OpState.IDLE)
            if result.all_ok:
                notify_success(
                    self,
                    "权限齐全",
                    f"Token 有效，三项权限均通过（{result.zone_count} 个域名）",
                )
            else:
                labels = "、".join(c.label for c in result.missing)
                notify_error(self, "权限不全", f"缺少 {labels}；点「创建 Token」查看勾选清单")

        def err(msg: str) -> None:
            self._reset_check_view_with_reason(msg)
            self._on_state(OpState.IDLE)
            notify_error(self, "检测失败", msg)

        started = self.controller.run(OpState.REFRESHING, work, on_success=ok, on_error=err)
        if not started:
            # 互斥锁被占用时 run() 返回 False，按钮已由 stateChanged 复位
            notify_warning(self, "有其它操作正在进行", "请等待当前操作结束后再检测")

    def _reset_check_view_with_reason(self, reason: str) -> None:
        self._reset_check_view()
        self.check_pill.set_status("检测未完成", DANGER)
        for index in range(3):
            self.scope_table.item(index, 2).setText(reason)
