"""更新 UI：设置页检查卡片 + 更新详情对话框 + 下载进度对话框。"""

from __future__ import annotations


from PySide6.QtCore import QObject, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QHBoxLayout, QPlainTextEdit, QProgressBar, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    MessageBox,
    PrimaryPushButton,
    PushButton,
    StrongBodyLabel,
)

from .. import __version__
from ..core.models import OpState
from ..infra.update_client import ChecksumError, UpdateError
from .common import ACCENT, SUCCESS, WARNING, current_palette, fill_message_box, notify_error

RELEASES_URL = "https://github.com/CaizheZhou/CloudflareTunnel-Fun/releases"


def _fill_content(box: MessageBox, container: QWidget, *, min_width: int = 560) -> None:
    """把自定义内容塞进 Fluent MessageBox，替换默认文本区。

    尺寸处理统一走 `fill_message_box`：直接调 MessageBox 的默认逻辑会让
    widget 停在旧尺寸上，按钮贴边被裁（详见该函数的注释）。
    """
    fill_message_box(box, container, min_width=min_width)


class UpdatePanel(QWidget):
    """设置页「软件更新」卡片内容。"""

    def __init__(self, ctx, controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.controller = controller

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        row = QHBoxLayout()
        row.setSpacing(12)
        col = QVBoxLayout()
        col.setSpacing(2)
        col.addWidget(StrongBodyLabel(f"当前版本 v{__version__}", self))
        self.status = CaptionLabel("尚未检查更新", self)
        self.status.setWordWrap(True)
        col.addWidget(self.status)
        row.addLayout(col, 1)

        self.check_btn = PushButton("检查更新", self)
        self.check_btn.setFixedHeight(32)
        self.check_btn.clicked.connect(self.check)
        row.addWidget(self.check_btn)
        layout.addLayout(row)

    def check(self, silent: bool = False) -> None:
        self.check_btn.setEnabled(False)
        if not silent:
            self.status.setText("正在探测网络通道并查询版本 ...")
            self.status.setStyleSheet(f"color: {ACCENT};")

        def work(cancel):
            return self.ctx.services.update.check(cancel=cancel)

        def ok(result) -> None:
            self.check_btn.setEnabled(True)
            route = result.route
            detail = "；".join(p.label for p in route.probes)
            if result.update_available:
                self.status.setText(f"发现新版本 {result.latest.version} · {route.channel_name} · {detail}")
                self.status.setStyleSheet(f"color: {WARNING};")
                if self.ctx.settings.get("skipped_version") != result.latest.version:
                    self._open_dialog(result)
            else:
                self.status.setText(f"已是最新版本 {result.current} · {route.channel_name} · {detail}")
                self.status.setStyleSheet(f"color: {SUCCESS};")

        def err(message: str) -> None:
            self.check_btn.setEnabled(True)
            self.status.setText(message)
            self.status.setStyleSheet("color: #FF5C5C;")
            if not silent:
                notify_error(self, "检查更新失败", message)

        started = self.controller.run(OpState.REFRESHING, work, on_success=ok, on_error=err)
        if not started:
            # 有其它操作正在执行（如启动检测），恢复按钮并说明原因，
            # 否则按钮会永久停在禁用态
            self.check_btn.setEnabled(True)
            self.status.setText("有其它操作正在进行，请稍后再试")
            self.status.setStyleSheet(f"color: {WARNING};")

    def _open_dialog(self, result) -> None:
        info = result.latest
        box = MessageBox(f"发现新版本 {info.version}", "", self.window())
        box.yesButton.setText("下载并安装")
        box.cancelButton.setText("稍后")

        container = QWidget(box.widget)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 6, 0, 4)
        layout.setSpacing(8)

        layout.addWidget(BodyLabel(f"当前版本：{result.current}　→　最新版本：{info.version}", container))
        layout.addWidget(CaptionLabel(f"更新通道：{result.route.channel_name}", container))
        layout.addWidget(
            CaptionLabel(f"完整性校验：SHA256（依据 {info.source}）", container)
        )
        if info.exe_size:
            layout.addWidget(CaptionLabel(f"文件大小：{info.exe_size / 1024 / 1024:.1f} MB", container))

        notes = (info.notes or "").strip()
        if notes:
            layout.addWidget(CaptionLabel("更新说明", container))
            view = QPlainTextEdit(container)
            view.setReadOnly(True)
            view.setPlainText(notes[:4000])
            view.setFixedHeight(150)
            # QPlainTextEdit 是原生 Qt 控件，不跟随 Fluent 主题：浅色主题下
            # 仍是深色底，跟周围的白卡片完全不搭。按当前调色板显式上色。
            p = current_palette()
            view.setStyleSheet(
                f"QPlainTextEdit {{ background: {p.code_bg}; color: {p.text_primary};"
                f" border: 1px solid {p.card_border}; border-radius: 6px;"
                " padding: 6px; }}"
            )
            layout.addWidget(view)

        if not result.packaged:
            warn = CaptionLabel(
                "当前为源码运行模式，无法自动替换；确认后将打开发布页供手动下载。", container
            )
            warn.setWordWrap(True)
            warn.setStyleSheet(f"color: {WARNING};")
            layout.addWidget(warn)

        _fill_content(box, container)

        if not box.exec():
            return
        if not result.packaged:
            QDesktopServices.openUrl(QUrl(info.page_url or RELEASES_URL))
            return
        DownloadDialog(self.ctx, info, self.window()).exec()


class _ProgressBridge(QObject):
    progress = Signal(int, int)
    done = Signal()
    failed = Signal(str)


class DownloadDialog(MessageBox):
    """下载 → 校验 → 安装的完整流程窗口。"""

    def __init__(self, ctx, info, parent: QWidget | None = None) -> None:
        super().__init__(f"更新到 {info.version}", "", parent)
        self.ctx = ctx
        self.info = info
        self._ready = False
        self._worker: QThread | None = None
        self._bridge = _ProgressBridge(self)
        self._bridge.progress.connect(self._on_progress)
        self._bridge.done.connect(self._on_done)
        self._bridge.failed.connect(self._on_failed)

        self.yesButton.hide()
        self.cancelButton.setText("后台下载")
        self.cancelButton.clicked.disconnect()
        self.cancelButton.clicked.connect(self.reject)

        container = QWidget(self.widget)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 6, 0, 4)
        layout.setSpacing(10)

        self.status = CaptionLabel("准备下载 ...", container)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        self.bar = QProgressBar(container)
        self.bar.setFixedHeight(18)
        self.bar.setFormat("%p%")
        layout.addWidget(self.bar)

        self.sha_label = CaptionLabel(f"期望 SHA256：{info.sha256[:16]}…{info.sha256[-8:]}", container)
        self.sha_label.setWordWrap(True)
        layout.addWidget(self.sha_label)

        buttons = QHBoxLayout()
        self.install_btn = PrimaryPushButton("下载并校验", container)
        self.install_btn.setFixedHeight(34)
        self.install_btn.clicked.connect(self._start_download)
        buttons.addWidget(self.install_btn)

        page_btn = PushButton("打开发布页", container)
        page_btn.setFixedHeight(34)
        page_btn.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(info.page_url or RELEASES_URL))
        )
        buttons.addWidget(page_btn)

        skip_btn = PushButton("跳过此版本", container)
        skip_btn.setFixedHeight(34)
        skip_btn.clicked.connect(self._skip)
        buttons.addWidget(skip_btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        _fill_content(self, container)
        self.bar.setVisible(False)

    # ---------- 下载 ----------
    def _start_download(self) -> None:
        if self._ready:
            self._install()
            return
        self.install_btn.setEnabled(False)
        self.bar.setVisible(True)
        self.bar.setMaximum(0)
        self.status.setText(f"正在通过{self.info.channel}下载并校验 ...")
        self.status.setStyleSheet("")

        bridge = self._bridge
        service = self.ctx.services.update
        info = self.info

        class _Worker(QThread):
            def run(self_inner) -> None:
                try:
                    service.download(
                        info,
                        on_progress=lambda done, total: bridge.progress.emit(done, total),
                    )
                    bridge.done.emit()
                except ChecksumError as exc:
                    bridge.failed.emit(f"安全校验失败，已拒绝安装：{exc}")
                except UpdateError as exc:
                    bridge.failed.emit(str(exc))
                except Exception as exc:  # 兜底，避免线程静默死亡
                    bridge.failed.emit(f"更新异常：{exc}")

        self._worker = _Worker(self)
        self._worker.start()

    def _on_progress(self, done: int, total: int) -> None:
        if total > 0:
            self.bar.setMaximum(total)
            self.bar.setValue(min(done, total))
            self.bar.setFormat(f"%p%  ({done // 1048576} / {total // 1048576} MB)")

    def _on_done(self) -> None:
        self._ready = True
        self.bar.setMaximum(100)
        self.bar.setValue(100)
        self.status.setText("下载完成，SHA256 与大小校验均通过")
        self.status.setStyleSheet(f"color: {SUCCESS};")
        self.install_btn.setText("重启并安装")
        self.install_btn.setEnabled(True)

    def _on_failed(self, message: str) -> None:
        self._ready = False
        self.bar.setVisible(False)
        self.status.setText(message)
        self.status.setStyleSheet("color: #FF5C5C;")
        self.install_btn.setText("重试下载")
        self.install_btn.setEnabled(True)
        notify_error(self, "更新失败", message)

    # ---------- 安装 ----------
    def _install(self) -> None:
        confirm = MessageBox(
            "重启并安装更新",
            "程序将退出，替换为新版本后自动重新启动。\n"
            "正在运行的隧道会被终止（系统服务承载的命名隧道不受影响）。",
            self,
        )
        confirm.yesButton.setText("重启并安装")
        confirm.cancelButton.setText("稍后")
        if not confirm.exec():
            return
        try:
            self.ctx.services.update.apply()
        except UpdateError as exc:
            notify_error(self, "安装失败", str(exc))
            return
        self.accept()
        QApplication.quit()

    def _skip(self) -> None:
        try:
            self.ctx.settings.set("skipped_version", self.info.version)
        except OSError as exc:
            notify_error(self, "保存失败", str(exc))
            return
        self.ctx.log_bus.info(f"已跳过版本 {self.info.version}")
        self.reject()
