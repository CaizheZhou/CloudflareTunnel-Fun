"""CftunFun 桌面工具入口。"""

from __future__ import annotations

import sys
import traceback

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

import cftunfun.resources_rc  # noqa: F401  内嵌应用图标资源
from cftunfun.core.platform_paths import PlatformPaths
from cftunfun.core.single_instance import acquire
from cftunfun.services.context import AppContext
from cftunfun.ui.main_window import MainWindow


def main() -> int:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("cftunfun")
    app.setOrganizationName("cftunfun")
    app.setQuitOnLastWindowClosed(True)

    # 单实例检测：已有实例在运行时直接退出并提示
    ok, instance_lock = acquire()
    if not ok:
        box = QMessageBox()
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("CftunFun 已在运行")
        box.setText("检测到另一个 CftunFun 实例正在运行。\n请使用已打开的窗口（或从系统托盘唤起），无需重复启动。")
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        box.exec()
        return 0
    assert instance_lock is not None  # 持有锁引用直至进程退出

    try:
        ctx = AppContext(PlatformPaths())
        window = MainWindow(ctx)
        from cftunfun.ui.about import app_icon

        window.setWindowIcon(app_icon())
        window.show()
        return app.exec()
    except Exception as exc:
        detail = traceback.format_exc(limit=6)
        msg = QMessageBox()
        msg.setIcon(QMessageBox.Icon.Critical)
        msg.setWindowTitle("CftunFun 启动失败")
        msg.setText(f"程序启动异常：{exc}")
        msg.setDetailedText(detail)
        msg.exec()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
