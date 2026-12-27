"""标签页 4 · 隧道管理（FR-18 ~ FR-21）。"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QGuiApplication
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QHeaderView, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel,
    FluentIcon,
    LineEdit,
    MessageBox,
    PrimaryPushButton,
    PushButton,
    StrongBodyLabel,
)

from ...core.models import OpState
from ...core.theme import palette
from ..common import DANGER, SUCCESS, WARNING, PageHeader, SectionCard, StatusPill, notify_error, notify_info, notify_success, notify_warning


def _table_qss() -> str:
    p = palette()
    line = "rgba(128,128,128,0.20)" if not p.dark else "rgba(255,255,255,0.06)"
    head = "rgba(0,0,0,0.05)" if not p.dark else "rgba(255,255,255,0.05)"
    return (
        f"QTableWidget {{ background: transparent; border: none; gridline-color: {line};"
        f" font-size: 12px; color: {p.text_primary}; }}"
        f"QHeaderView::section {{ background: {head}; border: none; padding: 8px;"
        f" color: {p.text_secondary}; font-weight: 600; }}"
        f"QTableWidget::item {{ padding: 7px 8px; border-bottom: 1px solid {line}; }}"
        "QTableWidget::item:selected { background: rgba(10,132,255,0.25); }"
    )


def _style_table(table: QTableWidget) -> None:
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
    table.setAlternatingRowColors(True)
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    table.setStyleSheet(_table_qss())


def _parse_cloud_list(text: str) -> list[list[str]]:
    """将 cloudflared tunnel list 表格输出解析为行；解析失败时原样展示。"""
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    if not lines:
        return []
    header_index = next((i for i, line in enumerate(lines) if "ID" in line and "NAME" in line), -1)
    if header_index < 0:
        return [[line.strip()] for line in lines]
    header = lines[header_index].split()
    rows: list[list[str]] = []
    for line in lines[header_index + 1 :]:
        parts = line.split()
        if len(parts) < 2:
            continue
        # NAME 列可能为空，cloudflared 输出中 ID 后跟 CREATED/NAME 等，按列数对齐
        if len(parts) >= len(header):
            rows.append(parts[: len(header)])
        else:
            rows.append(parts + [""] * (len(header) - len(parts)))
    return [header] + rows


class TunnelManagerTab(QWidget):
    # 运行状态变化的跨线程通知口：服务层在后台线程里 emit，Qt 自动排队到
    # GUI 线程执行 _on_running_changed，避免从子线程直接改 QTableWidget。
    running_changed_signal = Signal()

    def __init__(self, ctx, controller, signals, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.controller = controller
        self.signals = signals
        self.setObjectName("managerInterface")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(36, 28, 36, 24)
        outer.setSpacing(18)
        outer.addWidget(PageHeader("隧道管理", "对照查看云端 cloudflared tunnel list 与本工具保存的本地隧道记录，按名称安全删除"))

        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.refresh_btn = PushButton(FluentIcon.SYNC, "刷新云端列表", self)
        self.refresh_btn.setFixedHeight(36)
        self.refresh_btn.clicked.connect(self._refresh)
        bar.addWidget(self.refresh_btn)
        self.export_btn = PushButton(FluentIcon.SAVE, "导出本地记录", self)
        self.export_btn.setFixedHeight(36)
        self.export_btn.setToolTip("把本工具保存的隧道记录导出为 CSV（便于备份与核查）")
        self.export_btn.clicked.connect(self._export_local)
        bar.addWidget(self.export_btn)
        self.delete_name_edit = LineEdit(self)
        self.delete_name_edit.setPlaceholderText("输入或选择要删除的隧道名称")
        self.delete_name_edit.setFixedHeight(36)
        bar.addWidget(self.delete_name_edit, 1)
        self.delete_btn = PrimaryPushButton(FluentIcon.DELETE, "删除隧道", self)
        self.delete_btn.setFixedHeight(36)
        self.delete_btn.clicked.connect(self._delete)
        bar.addWidget(self.delete_btn)
        outer.addLayout(bar)

        cloud_card = SectionCard("云端隧道 · cloudflared tunnel list", "由 cloudflared CLI 查询；未授权或命令失败时仍可查看本地记录", self, FluentIcon.CLOUD)
        self.cloud_status = StatusPill("尚未查询", WARNING, self)
        cloud_card.body.addWidget(self.cloud_status)
        self.cloud_table = QTableWidget(0, 5, self)
        self.cloud_table.setHorizontalHeaderLabels(["ID", "NAME", "CREATED", "ACCOUNT", "STATUS"])
        _style_table(self.cloud_table)
        self.cloud_table.cellClicked.connect(self._on_cloud_selected)
        cloud_card.body.addWidget(self.cloud_table)
        outer.addWidget(cloud_card, 1)

        local_card = SectionCard("本工具保存的本地隧道记录", "仅这些记录具备 UUID / domain / zone_id，删除时才会精确清理对应的代理 CNAME", self, FluentIcon.FOLDER)
        self.local_table = QTableWidget(0, 7, self)
        self.local_table.setHorizontalHeaderLabels(
            ["隧道名", "UUID", "域名", "本地端口", "系统服务", "运行状态", "创建时间"]
        )
        _style_table(self.local_table)
        self.local_table.cellClicked.connect(self._on_local_selected)
        local_card.body.addWidget(self.local_table)
        outer.addWidget(local_card, 1)

        detail_card = SectionCard("记录详情（点选上表查看）", "只读展示本工具保存的元数据；删除时依赖这些信息做精确 CNAME 匹配", self, FluentIcon.INFO)
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(8)
        self.detail_labels: dict[str, CaptionLabel] = {}
        for index, (key, text) in enumerate(
            [("name", "隧道名"), ("uuid", "UUID"), ("domain", "域名"), ("port", "本地端口"),
             ("zone", "Zone ID"), ("cname", "CNAME 目标"), ("service", "系统服务"), ("created", "创建时间")]
        ):
            grid.addWidget(StrongBodyLabel(text, self), index // 2 * 2, index % 2 * 2)
            value = CaptionLabel("—", self)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(value, index // 2 * 2 + 1, index % 2 * 2)
            self.detail_labels[key] = value
        detail_card.body.addLayout(grid)
        detail_actions = QHBoxLayout()
        # 本机控制：对选中的本地记录启动 / 停止 / 编辑
        self.start_btn = PrimaryPushButton(FluentIcon.PLAY, "启动", self)
        self.start_btn.setFixedHeight(32)
        self.start_btn.setToolTip("按该记录的域名与端口启动命名隧道（在 GUI 内运行，日志写入底部）")
        self.start_btn.clicked.connect(self._start_local)
        detail_actions.addWidget(self.start_btn)
        self.stop_btn = PushButton(FluentIcon.CANCEL, "停止", self)
        self.stop_btn.setFixedHeight(32)
        self.stop_btn.setToolTip("停止本程序内正在运行的命名隧道")
        self.stop_btn.clicked.connect(self._stop_local)
        detail_actions.addWidget(self.stop_btn)
        self.edit_btn = PushButton(FluentIcon.EDIT, "编辑", self)
        self.edit_btn.setFixedHeight(32)
        self.edit_btn.setToolTip("修改该记录的域名与本地端口，并同步重写 config.yml")
        self.edit_btn.clicked.connect(self._edit_local)
        detail_actions.addWidget(self.edit_btn)
        self.copy_uuid_btn = PushButton(FluentIcon.COPY, "复制 UUID", self)
        self.copy_uuid_btn.setFixedHeight(32)
        self.copy_domain_btn = PushButton(FluentIcon.LINK, "复制域名", self)
        self.copy_domain_btn.setFixedHeight(32)
        self.copy_cname_btn = PushButton(FluentIcon.CLOUD, "复制 CNAME 目标", self)
        self.copy_cname_btn.setFixedHeight(32)
        self.dns_check_btn = PushButton(FluentIcon.SYNC, "检测域名解析", self)
        self.dns_check_btn.setFixedHeight(32)
        self.dns_check_btn.setToolTip("解析该域名，确认是否已指向 Cloudflare")
        self.dns_check_btn.clicked.connect(self._check_dns)
        for button in (self.copy_uuid_btn, self.copy_domain_btn, self.copy_cname_btn, self.dns_check_btn):
            detail_actions.addWidget(button)
        detail_actions.addStretch(1)
        detail_card.body.addLayout(detail_actions)
        self.copy_uuid_btn.clicked.connect(lambda: self._copy_detail("uuid", "UUID"))
        self.copy_domain_btn.clicked.connect(lambda: self._copy_detail("domain", "域名"))
        self.copy_cname_btn.clicked.connect(lambda: self._copy_detail("cname", "CNAME 目标"))
        outer.addWidget(detail_card)

        self._selected_record = None
        controller.stateChanged.connect(self._on_state)
        signals.tunnels_changed.connect(self._render_local)
        # cloudflared 自行退出时服务层清理状态并回调这里，刷新按钮与状态列。
        # 回调可能来自后台的 stdout 读取线程（_watch_exit）或操作线程
        # （stop_local），直接操作表格会跨线程改 GUI。改经 Qt 信号转投：
        # 信号跨线程发送时自动排队到接收者所在线程，才是安全的。
        self.running_changed_signal.connect(self._on_running_changed)
        self.ctx.services.manager.on_running_changed = self.running_changed_signal.emit
        self._render_local()
        self._sync_local_buttons()

    def _on_running_changed(self) -> None:
        """运行状态在后台变了（进程自行退出）：刷新表格与按钮。"""
        self._render_local()
        self._sync_local_buttons()

    def _on_state(self, state: OpState) -> None:
        busy = state.value != "idle"
        self.refresh_btn.setEnabled(not busy)
        self.delete_btn.setEnabled(not busy)
        self.refresh_btn.setText("查询中…" if state == OpState.REFRESHING else "刷新云端列表")
        self.delete_btn.setText("删除中…" if state == OpState.DELETING else "删除隧道")
        self._sync_local_buttons(busy=busy)

    def _sync_local_buttons(self, *, busy: bool | None = None) -> None:
        """启动/停止/编辑三键的可用性只在这里算，避免多处判断不一致。

        规则（用户明确要求：按钮要跟随实际状态，不能点了没反应）：
          * 未选中记录      → 三键全禁
          * 有操作进行中    → 三键全禁
          * 选中项正在运行  → 启动禁用并显示「运行中」，停止可点
          * 选中项未运行    → 启动可点，停止禁用（没有可停的东西）
        启动按钮在已运行时禁用，避免点了之后 `start_local` 静默 return
        ——那正是用户说的「已经启动了则没法再点击」的观感来源。
        """
        if busy is None:
            busy = self.ctx.is_busy()
        record = self._selected_record
        running_name = self.ctx.services.manager.running_name()
        selected_running = (
            record is not None and bool(running_name) and running_name == record.name
        )
        has_record = record is not None

        self.start_btn.setEnabled(not busy and has_record and not selected_running)
        self.start_btn.setText("运行中" if selected_running else "启动")
        self.start_btn.setToolTip(
            f"隧道 {record.name} 已在运行；如需应用新配置请先「停止」再「启动」"
            if selected_running
            else "按该记录的域名与端口启动命名隧道（在 GUI 内运行，日志写入底部）"
        )
        # 只有「正在运行的就是这条」时才允许停止
        self.stop_btn.setEnabled(not busy and selected_running)
        self.stop_btn.setText("停止中…" if self.ctx.op_state == OpState.STOPPING else "停止")
        # 运行中的记录仍可编辑（改完会提示需重启），未选中时禁用
        self.edit_btn.setEnabled(not busy and has_record)

    def _on_cloud_selected(self, row: int, _col: int) -> None:
        name = self.cloud_table.item(row, 1).text() if self.cloud_table.columnCount() > 1 and self.cloud_table.item(row, 1) else ""
        uuid = self.cloud_table.item(row, 0).text() if self.cloud_table.item(row, 0) else ""
        self.delete_name_edit.setText(name or uuid)

    def _on_local_selected(self, row: int, _col: int) -> None:
        item = self.local_table.item(row, 0)
        if item:
            self.delete_name_edit.setText(item.text())
        uuid_item = self.local_table.item(row, 1)
        self._selected_record = None
        if uuid_item:
            record = self.ctx.config.find_tunnel_by_uuid(uuid_item.text())
            if record:
                self._selected_record = record
                self._show_detail(record)
        self._sync_local_buttons()

    def _show_detail(self, record) -> None:
        values = {
            "name": record.name,
            "uuid": record.uuid,
            "domain": record.domain,
            "port": str(record.local_port),
            "zone": record.zone_id or "—",
            "cname": record.cname_target or record.cf_target,
            "service": "已安装" if record.service_installed else "未安装",
            "created": record.created_at or "—",
        }
        for key, value in values.items():
            self.detail_labels[key].setText(value)

    def _copy_detail(self, key: str, title: str) -> None:
        value = self.detail_labels[key].text()
        if value in ("", "—"):
            notify_warning(self, f"无{title}可复制", "请先点选一条本地隧道记录")
            return
        QGuiApplication.clipboard().setText(value)
        notify_success(self, f"已复制{title}", value)

    def _check_dns(self) -> None:
        domain = self.detail_labels["domain"].text()
        if domain in ("", "—"):
            notify_warning(self, "无域名可检测", "请先点选一条本地隧道记录")
            return
        import socket

        try:
            addresses = sorted({info[4][0] for info in socket.getaddrinfo(domain, None)})
        except socket.gaierror as exc:
            self.ctx.log_bus.warn(f"域名 {domain} 解析失败：{exc}")
            notify_error(self, "解析失败", f"{domain} 当前无法解析（DNS 可能尚未生效或未配置）")
            return
        except OSError as exc:
            notify_error(self, "解析失败", str(exc))
            return
        # Cloudflare 代理地址落在 104.x / 172.67.x / 188.114.x 等网段
        cf_like = any(a.startswith(("104.", "172.67.", "172.64.", "188.114.", "162.159.")) for a in addresses)
        self.ctx.log_bus.info(f"域名 {domain} 解析为 {', '.join(addresses)}")
        if cf_like:
            notify_success(self, "解析正常", f"{domain} → {', '.join(addresses)}（Cloudflare 网段）")
        else:
            notify_warning(
                self,
                "解析结果非 Cloudflare 网段",
                f"{domain} → {', '.join(addresses)}；若为 DNS 缓存或非代理模式属正常，否则检查 CNAME 是否已生效",
            )

    def _export_local(self) -> None:
        from datetime import datetime

        from PySide6.QtWidgets import QFileDialog

        try:
            records = self.ctx.services.manager.local_records()
        except Exception as exc:
            notify_error(self, "读取失败", str(exc))
            return
        if not records:
            notify_info(self, "暂无本地记录", "先创建命名隧道后再导出")
            return
        default = f"cftunfun-tunnels-{datetime.now():%Y%m%d-%H%M%S}.csv"
        path, _ = QFileDialog.getSaveFileName(self, "导出本地隧道记录", default, "CSV 文件 (*.csv)")
        if not path:
            return
        import csv

        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["隧道名", "UUID", "域名", "本地端口", "Zone ID", "CNAME 目标", "系统服务", "创建时间"])
                for r in records:
                    writer.writerow([
                        r.name, r.uuid, r.domain, r.local_port,
                        r.zone_id, r.cname_target or r.cf_target,
                        "是" if r.service_installed else "否", r.created_at,
                    ])
        except OSError as exc:
            notify_error(self, "导出失败", str(exc))
            return
        notify_success(self, "已导出", path)
        self.ctx.log_bus.info(f"本地隧道记录已导出：{path}")

    def _render_local(self) -> None:
        try:
            records = self.ctx.services.manager.local_records()
        except Exception as exc:
            self.ctx.log_bus.error(f"读取本地隧道记录失败：{exc}")
            records = []
        running_name = self.ctx.services.manager.running_name()
        # 重建表格会清空选中项；记住原来选的是哪条，渲染后恢复，
        # 否则每次刷新都会把用户的选择弹回第一行。
        keep_uuid = self._selected_record.uuid if self._selected_record is not None else ""
        self.local_table.setRowCount(0)
        for record in records:
            row = self.local_table.rowCount()
            self.local_table.insertRow(row)
            running = running_name == record.name
            values = [
                record.name,
                record.uuid,
                record.domain,
                str(record.local_port),
                "是" if record.service_installed else "否",
                "● 运行中" if running else "未运行",
                record.created_at,
            ]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if col == 5:
                    # 运行状态列用颜色区分，一眼能看出哪条在跑
                    item.setForeground(
                        QBrush(QColor("#16a34a" if running else "#94a3b8"))
                    )
                self.local_table.setItem(row, col, item)
        if records:
            # 优先恢复原来的选中行；那条已不存在时退回第一行
            target_row = 0
            if keep_uuid:
                for index in range(self.local_table.rowCount()):
                    item = self.local_table.item(index, 1)
                    if item is not None and item.text() == keep_uuid:
                        target_row = index
                        break
            self.local_table.selectRow(target_row)
            self._on_local_selected(target_row, 0)
        else:
            self._selected_record = None
            for label in self.detail_labels.values():
                label.setText("—")

    def _refresh(self) -> None:
        def work(cancel):
            return self.ctx.services.manager.list_cloud_tunnels(cancel)

        def ok(text: str) -> None:
            self._render_local()
            rows = _parse_cloud_list(text)
            self.cloud_table.setRowCount(0)
            for row_values in rows:
                row = self.cloud_table.rowCount()
                self.cloud_table.insertRow(row)
                for col, value in enumerate(row_values[:5]):
                    self.cloud_table.setItem(row, col, QTableWidgetItem(value))
            self.cloud_status.set_status(f"云端列表已刷新 · {max(0, len(rows) - 1)} 条", SUCCESS)
            self.signals.tunnels_changed.emit()

        def err(msg: str) -> None:
            self._render_local()
            self.cloud_status.set_status("云端列表查询失败（本地记录仍可见）", DANGER)
            notify_warning(self, "云端列表查询失败", msg)

        self.controller.run(OpState.REFRESHING, work, on_success=ok, on_error=err)

    # ---------- 本机隧道控制 ----------
    def _start_local(self) -> None:
        record = self._selected_record
        if record is None:
            notify_warning(self, "未选择隧道", "请先点选一条本地隧道记录")
            return
        if not record.domain or not record.local_port:
            notify_error(self, "记录不完整", "该记录缺少域名或本地端口，请先「编辑」补全")
            return

        def work(cancel):
            return self.ctx.services.manager.start_local(record, cancel=cancel)

        def ok(name: str) -> None:
            self._render_local()
            self._sync_local_buttons()
            notify_success(self, "隧道已启动", f"{name} 已在 GUI 内运行，日志见底部")

        def err(msg: str) -> None:
            self._sync_local_buttons()
            notify_error(self, "启动失败", msg)

        started = self.controller.run(OpState.STARTING, work, on_success=ok, on_error=err)
        if not started:
            notify_warning(self, "有其它操作正在进行", "请等待当前操作结束后再启动")

    def _stop_local(self) -> None:
        name = self.ctx.services.manager.running_name()
        if not name:
            notify_info(self, "没有正在运行的隧道", "本程序内当前没有运行中的命名隧道")
            return

        def work(cancel):
            return self.ctx.services.manager.stop_local(cancel=cancel)

        def ok(stopped: str) -> None:
            self._render_local()
            self._sync_local_buttons()
            notify_info(self, "已停止", f"隧道 {stopped} 已停止")

        def err(msg: str) -> None:
            self._sync_local_buttons()
            notify_error(self, "停止失败", msg)

        started = self.controller.run(OpState.STOPPING, work, on_success=ok, on_error=err)
        if not started:
            notify_warning(self, "有其它操作正在进行", "请等待当前操作结束后再停止")

    def _edit_local(self) -> None:
        record = self._selected_record
        if record is None:
            notify_warning(self, "未选择隧道", "请先点选一条本地隧道记录")
            return
        self._build_edit_box(record).exec()

    def _build_edit_box(self, record):
        """编辑域名与本地端口的对话框（单独成函数便于渲染验证）。

        尺寸必须按布局跑完后的 sizeHint 定，且要先解掉 MessageBox 内部那次
        `setFixedSize`：它在 `__init__` 里用 `contentLabel.y()+height()+105`
        算尺寸，而我们在那之后才插入自己的表单，fixed 一旦设上就再也改不了。
        真实字体渲染后文字比离屏度量宽，widget 停在旧尺寸上会把
        「保存/取消」按钮和边框切掉——用户截图里就是这样。
        """
        from PySide6.QtWidgets import QSizePolicy

        box = MessageBox("编辑隧道 " + record.name, "", self.window() or self)
        box.yesButton.setText("保存")
        box.cancelButton.setText("取消")
        box.contentLabel.hide()
        box.vBoxLayout.removeWidget(box.contentLabel)
        # 先解除 MessageBox.__init__ 里的 setFixedSize（内部会同时把
        # min/max 都设成同一个值），否则后面的尺寸调整全部无效
        box.widget.setMinimumSize(0, 0)
        box.widget.setMaximumSize(16777215, 16777215)
        box.widget.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)

        container = QWidget(box.widget)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(10)

        layout.addWidget(CaptionLabel("隧道名与 UUID 由 cloudflared 分配，此处不可改；保存后同步重写 config.yml。", container))

        layout.addWidget(StrongBodyLabel("域名", container))
        domain_edit = LineEdit(container)
        domain_edit.setText(record.domain)
        domain_edit.setPlaceholderText("例如 dev.example.com")
        layout.addWidget(domain_edit)

        layout.addWidget(StrongBodyLabel("本地端口", container))
        port_edit = LineEdit(container)
        port_edit.setText(str(record.local_port or ""))
        port_edit.setPlaceholderText("1–65535")
        layout.addWidget(port_edit)

        layout.addWidget(StrongBodyLabel("Host 请求头（可选）", container))
        host_edit = LineEdit(container)
        host_edit.setPlaceholderText("留空表示不覆盖；例如 localhost:8088")
        layout.addWidget(host_edit)

        running = self.ctx.services.manager.running_name() == record.name
        if running:
            warn = CaptionLabel(
                "该隧道正在运行：新配置需要先「停止」再「启动」才会生效。", container
            )
            warn.setWordWrap(True)
            warn.setStyleSheet(f"color: {WARNING};")
            layout.addWidget(warn)

        box.vBoxLayout.insertWidget(1, container)
        box.vBoxLayout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetNoConstraint)
        container.setMinimumWidth(460)

        # 让布局真正跑一遍，sizeHint 才是按真实字体算出来的
        container.adjustSize()
        container.layout().activate()
        box.vBoxLayout.activate()
        box.widget.layout().activate()

        # MessageBox 把 title/内容/buttonGroup 直接塞进 vBoxLayout，margins
        # 全为 0，于是 buttonGroup 的下边缘就是 widget 下边缘（实测只差 1px）。
        # 在 150% 缩放下这个 1px 会被取整掉，按钮底部和圆角边框直接消失——
        # 用户截图里就是这样。这里补上内边距，让按钮四周有真实留白。
        pad = 24
        box.vBoxLayout.setContentsMargins(pad, pad, pad, pad)
        box.vBoxLayout.setSpacing(8)
        # buttonGroup 自带底色（浅色主题下是一块灰）。它原本贴住卡片下边缘
        # 充当页脚，加了内边距后就变成卡片中间一个孤立的灰框。只让它透明，
        # 用 ID 选择器限定作用域，避免裸 setStyleSheet 级联到子按钮。
        box.buttonGroup.setObjectName("cftunfunEditButtons")
        box.buttonGroup.setStyleSheet(
            "QFrame#cftunfunEditButtons { background: transparent; border: none; }"
        )
        # 内容本身也要留白，否则输入框贴边、提示文字被左右切掉
        layout.setContentsMargins(0, 0, 0, 0)

        box.vBoxLayout.activate()
        hint = box.widget.sizeHint()
        width = max(hint.width(), 520)
        # 高度直接用布局算出的 sizeHint：此时 padding 与 spacing 已经生效，
        # sizeHint 就是「内容 + 按钮组 + 内边距」的真实需求。手工相加会漏项
        # （实测少算 50px，容器被压缩，输入框被挤扁）。
        height = hint.height()
        box.widget.setFixedSize(width, height)

        def save() -> None:
            from ...core.validators import (
                ValidationError,
                validate_fqdn,
                validate_host_header,
                validate_port,
            )

            try:
                domain = validate_fqdn(domain_edit.text())
                port = validate_port(port_edit.text())
                host = validate_host_header(host_edit.text())
            except ValidationError as exc:
                notify_error(self, "输入有误", str(exc))
                return
            box.accept()
            self._apply_edit(record.uuid, domain, port, host)

        box.yesButton.clicked.disconnect()
        box.yesButton.clicked.connect(save)
        return box

    def _apply_edit(self, uuid: str, domain: str, port: int, host: str) -> None:
        def work(cancel):
            return self.ctx.services.manager.update_local(
                uuid, domain=domain, local_port=port, host_header=host, cancel=cancel
            )

        def ok(_record) -> None:
            self.signals.tunnels_changed.emit()
            self._render_local()
            self._sync_local_buttons()
            notify_success(self, "已保存", f"{domain} → localhost:{port}")

        def err(msg: str) -> None:
            notify_error(self, "保存失败", msg)

        started = self.controller.run(OpState.REFRESHING, work, on_success=ok, on_error=err)
        if not started:
            notify_warning(self, "有其它操作正在进行", "请等待当前操作结束后再保存")

    def _delete(self) -> None:
        name = self.delete_name_edit.text().strip()
        if not name:
            notify_info(self, "请输入隧道名称", "可从上方列表点选，或在输入框中填写名称")
            return
        local = self.ctx.config.find_tunnel(name) if self.ctx.paths.config_path.exists() else None
        if local:
            content = (
                f"目标隧道：{name}\n域名：{local.domain}\nUUID：{local.uuid}\n\n"
                "本工具存在本地记录，将严格按“精确匹配 CNAME → 删除隧道 → 移除本地记录”顺序执行；"
                "同域名下其他 DNS 记录不会被删除。"
            )
        else:
            content = (
                f"目标隧道：{name}\n\n该隧道无本工具保存的本地记录，仍会尝试删除隧道，"
                "但无法自动定位并清理对应 DNS 记录，请删除后手工核查 DNS；不会按域名猜测删除任何记录。"
            )
        box = MessageBox("确认删除隧道", content, self.window() or self)
        box.yesButton.setText("确认删除")
        box.cancelButton.setText("取消")
        if not box.exec():
            return

        def work(cancel):
            return self.ctx.services.manager.delete(name, cancel=cancel)

        def ok(_result) -> None:
            self.delete_name_edit.clear()
            self.signals.tunnels_changed.emit()
            notify_success(self, "删除完成", f"隧道 {name} 已删除，详情见运行日志")
            self._render_local()

        def err(msg: str) -> None:
            self.signals.tunnels_changed.emit()
            self._render_local()
            notify_error(self, "删除失败", msg)

        self.controller.run(OpState.DELETING, work, on_success=ok, on_error=err)

    def refresh_theme(self) -> None:
        for table in (getattr(self, "cloud_table", None), getattr(self, "local_table", None)):
            if table is not None:
                table.setStyleSheet(_table_qss())
