"""底部常驻状态条 + 运行日志区（FR-01、FR-23，≤3000 行）。

增强：级别筛选、关键字搜索、日志导出、能力探测详情。
"""

from __future__ import annotations

from collections import deque
from datetime import datetime

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QGuiApplication, QTextCursor
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QPlainTextEdit,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    ComboBox,
    FluentIcon,
    MessageBox,
    PrimaryPushButton,
    PushButton,
    SearchLineEdit,
    StrongBodyLabel,
    ToolButton,
    setFont,
)

from ..core.log_bus import MAX_LOG_LINES
from ..core.models import LogEntry, LogLevel
from ..core.secret_masker import masker
from ..services.context import AppContext
from ..core.theme import palette
from .common import ACCENT, DANGER, SUCCESS, LogHighlighter, StatusPill, notify_error, notify_info, notify_success, query_latest_version_async

_LEVEL_LABELS = ["全部级别", "信息", "成功", "警告", "错误", "命令"]
_LEVEL_MAP = {
    "信息": LogLevel.INFO,
    "成功": LogLevel.OK,
    "警告": LogLevel.WARN,
    "错误": LogLevel.ERROR,
    "命令": LogLevel.CMD,
}
_PREFIX = {
    LogLevel.OK: "[OK] ",
    LogLevel.WARN: "[WARN] ",
    LogLevel.ERROR: "[ERROR] ",
    LogLevel.CMD: "[CMD] ",
    LogLevel.INFO: "",
}


class _LogBridge(QObject):
    entry = Signal(object)


class BottomPanel(QWidget):
    def __init__(self, ctx: AppContext, controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.controller = controller
        self._pending: deque[LogEntry] = deque(maxlen=MAX_LOG_LINES)
        self._entries: deque[LogEntry] = deque(maxlen=MAX_LOG_LINES)
        self._level_filter: LogLevel | None = None
        self._keyword: str = ""
        self._collapsed = False
        self._bridge = _LogBridge(self)
        self._bridge.entry.connect(self._on_entry)
        self._unsubscribe = ctx.log_bus.subscribe(lambda e: self._bridge.entry.emit(e))

        self.setObjectName("bottomPanel")
        self._apply_styles()
        self.setMinimumHeight(196)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 10, 20, 14)
        layout.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(10)
        self.status_pill = StatusPill("检测中…", ACCENT, self)
        top.addWidget(self.status_pill)
        self.path_label = CaptionLabel("", self)
        top.addWidget(self.path_label, 1)
        top.addStretch(1)

        self.redetect_btn = PushButton(FluentIcon.SYNC, "重新检测", self)
        self.redetect_btn.setFixedHeight(32)
        self.install_btn = PrimaryPushButton(FluentIcon.DOWNLOAD, "一键安装", self)
        self.install_btn.setFixedHeight(32)
        self.caps_btn = ToolButton(FluentIcon.DEVELOPER_TOOLS, self)
        self.caps_btn.setFixedSize(32, 32)
        self.caps_btn.setToolTip("查看 cloudflared 参数能力探测详情")
        self.clear_btn = ToolButton(FluentIcon.BROOM, self)
        self.clear_btn.setFixedSize(32, 32)
        self.clear_btn.setToolTip("清空运行日志")
        self.export_btn = ToolButton(FluentIcon.SAVE_COPY, self)
        self.export_btn.setFixedSize(32, 32)
        self.export_btn.setToolTip("导出运行日志（已脱敏）")
        self.about_btn = ToolButton(FluentIcon.INFO, self)
        self.about_btn.setFixedSize(32, 32)
        self.about_btn.setToolTip("关于 · 应用信息与版权")
        self.settings_btn = ToolButton(FluentIcon.SETTING, self)
        self.settings_btn.setFixedSize(32, 32)
        self.settings_btn.setToolTip("设置 · 托盘 / 自启动 / 默认参数")
        self.toggle_btn = ToolButton(FluentIcon.DOWN, self)
        self.toggle_btn.setFixedSize(32, 32)
        self.toggle_btn.setToolTip("折叠日志到两行")
        self.toggle_btn.clicked.connect(lambda: self.set_collapsed(not self._collapsed))
        for button in (self.redetect_btn, self.install_btn, self.caps_btn, self.clear_btn, self.export_btn, self.settings_btn, self.about_btn, self.toggle_btn):
            top.addWidget(button)
        layout.addLayout(top)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        title = BodyLabel("运行日志", self)
        setFont(title, 13, QFont.Weight.DemiBold)
        self.log_title = title
        self.count_label = CaptionLabel("0 / 3000 行", self)
        bar.addWidget(title)
        bar.addWidget(self.count_label)
        bar.addSpacing(12)
        self.level_combo = ComboBox(self)
        self.level_combo.addItems(_LEVEL_LABELS)
        self.level_combo.setFixedWidth(150)
        self.level_combo.setToolTip("按级别筛选日志")
        bar.addWidget(self.level_combo)
        self.search_edit = SearchLineEdit(self)
        self.search_edit.setPlaceholderText("搜索日志关键字")
        self.search_edit.setFixedWidth(220)
        self.search_edit.setFixedHeight(32)
        bar.addWidget(self.search_edit)
        bar.addStretch(1)
        layout.addLayout(bar)

        self.log_view = QPlainTextEdit(self)
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(MAX_LOG_LINES)
        self.log_view.setObjectName("logView")
        self.log_view.setStyleSheet(self._log_qss())
        self.highlighter = LogHighlighter(self.log_view.document())
        self.log_view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        layout.addWidget(self.log_view)

        self._flush_timer = QTimer(self)
        self._flush_timer.setInterval(60)
        self._flush_timer.timeout.connect(self._flush)
        self._flush_timer.start()

        self.redetect_btn.clicked.connect(self._on_detect)
        self.install_btn.clicked.connect(self._on_install)
        self.clear_btn.clicked.connect(self._clear_log)
        self.export_btn.clicked.connect(self._export_log)
        self.caps_btn.clicked.connect(self._show_capabilities)
        self.level_combo.currentTextChanged.connect(self._on_level_changed)
        self.search_edit.textChanged.connect(self._on_keyword_changed)
        controller.stateChanged.connect(self._on_state)
        for entry in ctx.log_bus.snapshot():
            self._entries.append(entry)
        self._render_all()

    # ---------- 日志缓冲、筛选与渲染 ----------
    def _visible(self, entry: LogEntry) -> bool:
        if self._level_filter is not None and entry.level != self._level_filter:
            return False
        if self._keyword and self._keyword.lower() not in entry.text.lower():
            return False
        return True

    @staticmethod
    def _line(entry: LogEntry) -> str:
        return _PREFIX.get(entry.level, "") + entry.text + "\n"

    def _on_entry(self, entry: LogEntry) -> None:
        self._pending.append(entry)

    def _flush(self) -> None:
        if self._pending:
            scrollbar = self.log_view.verticalScrollBar()
            follow = scrollbar.value() >= scrollbar.maximum() - 40
            chunks = []
            while self._pending:
                entry = self._pending.popleft()
                self._entries.append(entry)
                if self._visible(entry):
                    chunks.append(self._line(entry))
            if chunks:
                cursor = self.log_view.textCursor()
                cursor.movePosition(QTextCursor.MoveOperation.End)
                cursor.insertText("".join(chunks))
                if follow:
                    scrollbar.setValue(scrollbar.maximum())
        self.count_label.setText(f"{min(self.log_view.document().blockCount(), MAX_LOG_LINES)} / {MAX_LOG_LINES} 行")

    def _render_all(self) -> None:
        text = "".join(self._line(entry) for entry in self._entries if self._visible(entry))
        self.log_view.setPlainText(text)
        self.log_view.verticalScrollBar().setValue(self.log_view.verticalScrollBar().maximum())
        self.count_label.setText(f"{min(self.log_view.document().blockCount(), MAX_LOG_LINES)} / {MAX_LOG_LINES} 行")

    def _on_level_changed(self, text: str) -> None:
        self._level_filter = _LEVEL_MAP.get(text)
        self._render_all()

    def _on_keyword_changed(self, text: str) -> None:
        self._keyword = text.strip()
        self._render_all()

    def _clear_log(self) -> None:
        self._entries.clear()
        self._pending.clear()
        self.log_view.clear()
        self.count_label.setText("0 / 3000 行")
        self.ctx.log_bus.clear()
        notify_info(self, "日志已清空", "筛选与搜索条件仍保留")

    def _export_log(self) -> None:
        if not self._entries:
            notify_info(self, "暂无日志", "当前没有可导出的运行日志")
            return
        default = f"cftunfun-log-{datetime.now():%Y%m%d-%H%M%S}.txt"
        path, _ = QFileDialog.getSaveFileName(self, "导出运行日志", default, "文本文件 (*.txt)")
        if not path:
            return
        try:
            lines = [
                f"# cftunfun 运行日志导出 · {datetime.now():%Y-%m-%d %H:%M:%S}",
                "# 导出内容已经过统一脱敏（Token / 凭据内容不出现）",
                f"# 共 {len(self._entries)} 条记录（上限 3000 行）",
                "",
            ]
            lines.extend(masker.mask(self._line(entry)).rstrip("\n") for entry in self._entries)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("\n".join(lines) + "\n")
            notify_success(self, "日志已导出", path)
        except OSError as exc:
            notify_error(self, "导出失败", str(exc))

    def _show_capabilities(self) -> None:
        """能力探测详情：用表格展示，可选中复制，并给出操作建议。"""
        status = self.ctx.binary_status
        if not status.found:
            notify_info(
                self,
                "能力探测详情",
                "尚未检测到 cloudflared，请先执行「重新检测」或「一键安装」",
            )
            return
        caps = status.capabilities
        self.ctx.log_bus.info(
            f"查看能力探测详情：版本 {status.version or '未知'}，"
            f"host-header={caps.http_host_header}, "
            f"edge-ip-version={caps.edge_ip_version}, "
            f"protocol={caps.protocol}, probed={caps.probed}"
        )
        self._build_capabilities_box().exec()

    def _build_capabilities_box(self) -> MessageBox:
        """构建能力探测详情对话框。

        单独成函数便于离屏渲染验证。旧版把 MessageBox 当普通容器并写死
        640x480，字体放大后结论段落会被裁掉；这里改为按内容实际 sizeHint
        决定窗口尺寸，列宽也给定值，避免参数名与状态被截断。
        """
        status = self.ctx.binary_status
        caps = status.capabilities

        box = MessageBox("cloudflared 能力探测详情", "", self.window() or self)
        box.yesButton.setText("关闭")
        box.cancelButton.hide()
        box.contentLabel.hide()
        box.vBoxLayout.removeWidget(box.contentLabel)
        box.widget.setMaximumWidth(16777215)
        box.widget.setMaximumHeight(16777215)

        container = QWidget(box.widget)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(10)

        # ---- 基本信息 ----
        layout.addWidget(StrongBodyLabel("运行环境", container))
        info = CaptionLabel(
            "cloudflared 版本：{}\n二进制路径：{}".format(
                status.version or "未知", status.path or "—"
            ),
            container,
        )
        info.setWordWrap(True)
        info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(info)

        # ---- 能力表格 ----
        layout.addWidget(StrongBodyLabel("参数支持情况", container))
        rows = [
            ("--http-host-header", caps.http_host_header, "覆盖 Host 请求头（Vite 等场景需要）"),
            ("--edge-ip-version", caps.edge_ip_version, "强制走 IPv4 边缘节点（国内优化）"),
            ("--protocol", caps.protocol, "使用 HTTP/2 协议（国内优化）"),
        ]

        def state_text(ok: bool) -> str:
            if ok:
                return "支持"
            return "未检测到" if caps.probed else "未验证"

        table = QTableWidget(len(rows), 3, container)
        table.setHorizontalHeaderLabels(["参数", "状态", "用途"])
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        table.setColumnWidth(0, 190)
        table.setColumnWidth(1, 92)
        for index, (flag, ok, purpose) in enumerate(rows):
            table.setItem(index, 0, QTableWidgetItem(flag))
            table.setItem(index, 1, QTableWidgetItem(state_text(ok)))
            table.setItem(index, 2, QTableWidgetItem(purpose))
        # 表格自身不能滚动：高度 = 表头 + 各行实际高度，多余部分留给结论
        table.setFixedHeight(
            header.sizeHint().height() + table.verticalHeader().defaultSectionSize() * len(rows) + 4
        )
        layout.addWidget(table)

        # ---- 结论与建议 ----
        layout.addWidget(StrongBodyLabel("结论", container))
        # 按缺失项逐条给后果，避免把所有参数的影响一股脑说完
        impacts = {
            "--edge-ip-version": "快速隧道无法启动（缺少国内网络优化参数）",
            "--protocol": "快速隧道无法启动（缺少 HTTP/2 优化参数）",
            "--http-host-header": "无法自定义 Host 请求头（Vite 等场景不可用）",
        }
        if caps.probed:
            missing = [flag for flag, ok, _purpose in rows if not ok]
            if missing:
                detail = "".join(
                    "· 缺少 {}：{}\n".format(flag, impacts[flag]) for flag in missing
                )
                advice = (
                    "当前 cloudflared 版本不支持以下参数，程序不会静默降级：\n"
                    + detail
                    + "建议点击底部「一键更新网关」升级 cloudflared。"
                )
            else:
                advice = "默认优化参数与 Host 请求头均受支持，快速隧道可以正常启动。"
        else:
            advice = (
                "能力探测未成功"
                + ("：{}".format(caps.error) if caps.error else "")
                + "。快速隧道启动会被拒绝，建议重新检测或升级 cloudflared 后重试。"
            )
        body = BodyLabel(advice, container)
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(body)

        # ---- 按钮 ----
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        copy_btn = PushButton("复制详情", container)
        copy_btn.setFixedHeight(32)

        def copy_all() -> None:
            lines = [
                "cloudflared 版本：{}".format(status.version or "未知"),
                "二进制路径：{}".format(status.path or "—"),
                "",
            ]
            for flag, ok, purpose in rows:
                lines.append("{}：{}（{}）".format(flag, state_text(ok), purpose))
            lines.append("")
            lines.append(
                "探测状态：{}".format("已完成" if caps.probed else "失败")
                + ("（{}）".format(caps.error) if caps.error else "")
            )
            lines.append("")
            lines.append(advice)
            QGuiApplication.clipboard().setText("\n".join(lines))
            copy_btn.setText("已复制")

        copy_btn.clicked.connect(copy_all)
        buttons.addWidget(copy_btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        box.vBoxLayout.insertWidget(1, container)
        box.vBoxLayout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetNoConstraint)
        # 窗口尺寸跟随内容：换字体或高 DPI 时不会裁掉结论与按钮
        container.setMinimumWidth(620)
        size = box.widget.sizeHint()
        box.widget.setMinimumSize(size)
        box.widget.resize(size)
        return box

    # ---------- 状态与命令 ----------
    def refresh_status(self) -> None:
        status = self.ctx.binary_status
        if status.found:
            self.status_pill.set_status(status.label, SUCCESS)
            detail = status.path + (f" · {status.error}" if status.error else "")
            if status.latest_version:
                if status.update_available:
                    detail = f"{detail} · 可更新至 {status.latest_version}"
                else:
                    detail = f"{detail} · 已是最新"
            elif status.update_error:
                detail = f"{detail} · 最新版本未知"
            self.path_label.setText(detail)
        else:
            self.status_pill.set_status("未检测到 cloudflared", DANGER)
            self.path_label.setText("可点击右侧「一键安装」自动安装 cloudflared")
        self._sync_install_button()

    def _sync_install_button(self) -> None:
        """按安装状态切换按钮：未安装=一键安装；已安装且有新版=一键更新网关；已是最新=禁用。"""
        status = self.ctx.binary_status
        busy = self.ctx.is_busy()
        installing = self.ctx.op_state.value == "installing"
        if installing:
            self.install_btn.setText("安装中…")
            self.install_btn.setEnabled(False)
            return
        if not status.found:
            self.install_btn.setText("一键安装")
            self.install_btn.setEnabled(not busy)
            self.install_btn.setToolTip("下载并安装 cloudflared")
            return
        if status.update_available:
            self.install_btn.setText("一键更新网关")
            self.install_btn.setEnabled(not busy)
            self.install_btn.setToolTip(
                f"当前 {status.version}，可更新至 {status.latest_version}"
            )
            return
        # 已安装且已是最新（或无法确定是否有新版）：不可点击
        self.install_btn.setText("已安装 · 最新")
        self.install_btn.setEnabled(False)
        if status.latest_version:
            self.install_btn.setToolTip(f"当前 {status.version} 已是最新版本")
        else:
            self.install_btn.setToolTip(
                "已安装 cloudflared；未能查询官方最新版本" + (f"（{status.update_error}）" if status.update_error else "")
            )

    def _on_state(self, state) -> None:
        busy = state.value != "idle"
        detecting = state.value == "detecting"
        self.redetect_btn.setEnabled(not busy)
        self.redetect_btn.setText("检测中…" if detecting else "重新检测")
        self._sync_install_button()

    def _on_detect(self) -> None:
        from ..core.models import OpState

        def ok(_status) -> None:
            self.refresh_status()
            notify_success(self, "检测完成", self.ctx.binary_status.label)
            # 版本查询走独立线程，不占全局锁
            query_latest_version_async(self, self.ctx, self.refresh_status)

        self.controller.run(
            OpState.DETECTING,
            lambda cancel: self.ctx.services.installer.detect(cancel),
            on_success=ok,
            on_error=lambda msg: (self.refresh_status(), notify_error(self, "重新检测失败", msg)),
        )

    def _on_install(self) -> None:
        from ..core.models import OpState

        status = self.ctx.binary_status
        if status.found and not status.update_available:
            # 按钮本应已禁用；双击竞态下再拦一次
            return
        updating = status.found
        action = "更新" if updating else "安装"

        def work(cancel):
            return self.ctx.services.installer.install(cancel)

        def ok(_result) -> None:
            self.refresh_status()
            notify_success(self, f"{action}完成", self.ctx.binary_status.label)

        def err(msg: str) -> None:
            self.refresh_status()
            notify_error(self, f"一键{action}失败", msg)

        self.controller.run(OpState.INSTALLING, work, on_success=ok, on_error=err)

    # ---------- 折叠 / 展开 ----------
    def set_collapsed(self, collapsed: bool) -> None:
        """折叠时只保留状态条 + 两行日志预览。"""
        self._collapsed = collapsed
        # 折叠时隐藏日志工具栏与筛选控件，把空间让给上方内容
        for widget in (self.log_title, self.count_label, self.level_combo, self.search_edit):
            widget.setVisible(not collapsed)
        self.caps_btn.setVisible(not collapsed)
        self.clear_btn.setVisible(not collapsed)
        self.export_btn.setVisible(not collapsed)

        line_h = self.log_view.fontMetrics().lineSpacing()
        # 两行文本 + 上下内边距 + 边框
        preview_h = line_h * 2 + 20
        if collapsed:
            self.log_view.setMinimumHeight(preview_h)
            self.log_view.setMaximumHeight(preview_h)
            self.setMinimumHeight(0)
            self.setMaximumHeight(16777215)  # 由内容撑开，避免固定值在 DPI 变化时错位
        else:
            self.log_view.setMinimumHeight(0)
            self.log_view.setMaximumHeight(16777215)
            self.setMinimumHeight(196)
            self.setMaximumHeight(16777215)

        self.toggle_btn.setIcon(FluentIcon.UP if collapsed else FluentIcon.DOWN)
        self.toggle_btn.setToolTip("展开日志" if collapsed else "折叠日志到两行")
        # 折叠态以内容高度为上限，避免日志区吃掉整个窗口
        if collapsed:
            self.setMaximumHeight(self.sizeHint().height())
        self.updateGeometry()

    def _log_qss(self) -> str:
        p = palette()
        return (
            f"QPlainTextEdit {{ background: {p.log_bg}; border: 1px solid {p.log_border};"
            " border-radius: 8px; padding: 8px 10px; font-family: 'Cascadia Code', 'Consolas', monospace;"
            f" font-size: 12px; color: {p.log_text}; }}"
        )

    def _apply_styles(self) -> None:
        p = palette()
        self.setStyleSheet(
            f"BottomPanel {{ border-top: 1px solid {p.panel_border}; background: {p.panel_bg}; }}"
        )
        if hasattr(self, "log_view"):
            self.log_view.setStyleSheet(self._log_qss())

    def refresh_theme(self) -> None:
        """主题切换后重绘自定义样式。"""
        self._apply_styles()
        if hasattr(self, "highlighter"):
            self.highlighter.rehighlight()

    def closeEvent(self, event) -> None:
        if hasattr(self, "_unsubscribe"):
            self._unsubscribe()
        super().closeEvent(event)
