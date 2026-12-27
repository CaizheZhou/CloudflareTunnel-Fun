"""系统托盘：常驻图标、双击唤起主窗口、右键菜单（显示 / 退出）。"""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from .about import app_icon

TRAY_TOOLTIP = "CftunFun · Cloudflare Tunnel 桌面工具"


class TrayManager(QObject):
    quit_requested = Signal()
    show_requested = Signal()

    def __init__(self, window, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.window = window
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip(TRAY_TOOLTIP)

        menu = QMenu()
        self.show_action = QAction("显示主窗口", menu)
        self.show_action.triggered.connect(self.show_window)
        menu.addAction(self.show_action)
        menu.addSeparator()
        self.quit_action = QAction("退出 CftunFun", menu)
        self.quit_action.triggered.connect(self.quit_requested.emit)
        menu.addAction(self.quit_action)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_activated)
        self.menu = menu

    def start(self) -> bool:
        """启动托盘图标；系统不支持托盘时返回 False。"""
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return False
        self.tray.show()
        return True

    def stop(self) -> None:
        self.tray.hide()

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.show_window()

    def show_window(self) -> None:
        window = self.window
        window.showNormal()
        window.raise_()
        window.activateWindow()
        self.show_requested.emit()

    def notify(self, title: str, message: str, icon=QSystemTrayIcon.MessageIcon.Information) -> None:
        if self.tray.isVisible():
            self.tray.showMessage(title, message, icon, 3500)
