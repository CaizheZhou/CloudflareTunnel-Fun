"""CftunFun 桌面工具入口。"""

from __future__ import annotations

import sys
import traceback

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

import cftunfun.resources_rc  # noqa: F401  内嵌应用图标资源
from cftunfun.core.platform_paths import PlatformPaths
from cftunfun.core.single_instance import SingleInstance
from cftunfun.services.context import AppContext
from cftunfun.ui.main_window import MainWindow


def main() -> int:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("cftunfun")
    app.setOrganizationName("cftunfun")
    # 主窗口隐藏到托盘时不能因「无可见窗口」而退出
    app.setQuitOnLastWindowClosed(False)

    # 单实例：第二个实例静默退出并唤起已有窗口
    instance = SingleInstance()
    if not instance.acquire():
        return 0

    try:
        ctx = AppContext(PlatformPaths())
        window = MainWindow(ctx, instance)
        from cftunfun.ui.about import app_icon

        window.setWindowIcon(app_icon())
        window.show()
        code = app.exec()
        instance.release()
        return code
    except Exception as exc:
        detail = traceback.format_exc(limit=6)
        instance.release()
        msg = QMessageBox()
        msg.setIcon(QMessageBox.Icon.Critical)
        msg.setWindowTitle("CftunFun 启动失败")
        msg.setText(f"程序启动异常：{exc}")
        msg.setDetailedText(detail)
        msg.exec()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
