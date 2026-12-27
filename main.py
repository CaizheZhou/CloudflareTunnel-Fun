"""CftunFun 桌面工具入口。"""

from __future__ import annotations

import sys
import traceback

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

import cftunfun.resources_rc  # noqa: F401  内嵌应用图标资源
from cftunfun.core.platform_paths import PlatformPaths
from cftunfun.core.single_instance import RunningInstance, SingleInstance
from cftunfun.services.context import AppContext
from cftunfun.ui.main_window import MainWindow


def _resolve_conflict(instance: SingleInstance, running: RunningInstance | None) -> bool:
    """已有实例在运行：让用户选择重启接管、退出，或多开。

    返回 True 表示可以继续启动本实例（已完成接管或多开）。
    """
    if running is not None:
        text = (
            "当前已有实例运行。\n\n"
            f"实例名称：{running.name}\n"
            f"进程 PID：{running.pid}\n"
            f"程序路径：{running.exe or '未知'}\n"
            f"程序版本：{running.version or '未知'}"
        )
    else:
        text = "当前已有实例运行，但未能获取它的详细信息（可能仍在启动中）。"

    box = QMessageBox()
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle("CftunFun 已有实例运行")
    box.setText(text)
    box.setInformativeText(
        "选择处理方式：\n"
        "· 重启当前实例 —— 结束正在运行的实例，由本实例接管\n"
        "· 退出 —— 唤起已运行的窗口后关闭本实例\n"
        "· 保留两者 —— 允许两个实例同时运行（本次有效）"
    )
    restart_btn = box.addButton("重启当前实例", QMessageBox.ButtonRole.DestructiveRole)
    quit_btn = box.addButton("退出", QMessageBox.ButtonRole.RejectRole)
    multi_btn = box.addButton("保留两者", QMessageBox.ButtonRole.AcceptRole)
    box.setDefaultButton(quit_btn)
    box.exec()

    clicked = box.clickedButton()
    if clicked is restart_btn:
        # 请旧实例退出，然后等待它释放锁并接管
        instance.request_shutdown()
        if instance.take_over():
            return True
        QMessageBox.critical(
            None,
            "接管失败",
            "未能结束已运行的实例（可能被系统拒绝）。\n请手动从托盘退出旧实例后重新启动。",
        )
        return False
    if clicked is multi_btn:
        # 多开：本次不持有锁，退出时也不会解锁
        return True
    # 默认：唤起已有窗口后退出
    instance.request_activation()
    return False


def main() -> int:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("cftunfun")
    app.setOrganizationName("cftunfun")
    # 主窗口隐藏到托盘时不能因「无可见窗口」而退出
    app.setQuitOnLastWindowClosed(False)

    # 单实例：冲突时让用户决定重启接管 / 退出 / 多开
    instance = SingleInstance()
    if not instance.acquire():
        running = instance.query_running()
        if not _resolve_conflict(instance, running):
            return 0
        if not instance.is_primary:
            # 选择了「重启当前实例」但 take_over 内部已设 is_primary
            pass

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
