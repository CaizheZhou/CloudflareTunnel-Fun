"""标签页 4 · 隧道管理（FR-18 ~ FR-21）。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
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
        self.local_table = QTableWidget(0, 6, self)
        self.local_table.setHorizontalHeaderLabels(["隧道名", "UUID", "域名", "本地端口", "系统服务", "创建时间"])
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

        controller.stateChanged.connect(self._on_state)
        signals.tunnels_changed.connect(self._render_local)
        self._render_local()

    def _on_state(self, state: OpState) -> None:
        busy = state.value != "idle"
        self.refresh_btn.setEnabled(not busy)
        self.delete_btn.setEnabled(not busy)
        self.refresh_btn.setText("查询中…" if state == OpState.REFRESHING else "刷新云端列表")
        self.delete_btn.setText("删除中…" if state == OpState.DELETING else "删除隧道")

    def _on_cloud_selected(self, row: int, _col: int) -> None:
        name = self.cloud_table.item(row, 1).text() if self.cloud_table.columnCount() > 1 and self.cloud_table.item(row, 1) else ""
        uuid = self.cloud_table.item(row, 0).text() if self.cloud_table.item(row, 0) else ""
        self.delete_name_edit.setText(name or uuid)

    def _on_local_selected(self, row: int, _col: int) -> None:
        item = self.local_table.item(row, 0)
        if item:
            self.delete_name_edit.setText(item.text())
        uuid_item = self.local_table.item(row, 1)
        if uuid_item:
            record = self.ctx.config.find_tunnel_by_uuid(uuid_item.text())
            if record:
                self._show_detail(record)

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
        self.local_table.setRowCount(0)
        for record in records:
            row = self.local_table.rowCount()
            self.local_table.insertRow(row)
            values = [
                record.name,
                record.uuid,
                record.domain,
                str(record.local_port),
                "是" if record.service_installed else "否",
                record.created_at,
            ]
            for col, value in enumerate(values):
                self.local_table.setItem(row, col, QTableWidgetItem(value))
        if records:
            self._show_detail(records[0])
        else:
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
        box = MessageBox("确认删除隧道", content, self)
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
