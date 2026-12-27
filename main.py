"""CftunFun 桌面工具入口。"""

from __future__ import annotations

import sys
import traceback

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

import cftunfun.resources_rc  # noqa: F401  内嵌应用图标资源
from cftunfun.core.platform_paths import PlatformPaths
from cftunfun.core.single_instance import RunningInstance, SingleInstance
from cftunfun.services.context import AppContext
from cftunfun.ui.main_window import MainWindow
from cftunfun.ui.startup_dialogs import (
    ensure_fluent_theme,
    fluent_message_box,
    set_app_icon,
    shorten_path,
)


def _resolve_conflict(instance: SingleInstance, running: RunningInstance | None) -> bool:
    """已有实例在运行：让用户选择重启接管或退出。

    本程序是单实例应用，不提供「保留两者」——两个实例会争抢同一条隧道、
    同一份配置，行为不可预期。
    返回 True 表示可以继续启动本实例（已完成接管）。
    """
    if running is not None:
        text = (
            "当前已有实例运行。\n\n"
            f"实例名称：{running.name}\n"
            f"进程 PID：{running.pid}\n"
            f"程序路径：{shorten_path(running.exe) if running.exe else '未知'}\n"
            f"程序版本：{running.version or '未知'}"
        )
    else:
        text = "当前已有实例运行，但未能获取它的详细信息（可能仍在启动中）。"

    # 用 Fluent MessageBox 而不是原生 QMessageBox：后者是 Windows 系统灰白
    # 样式，跟主界面完全不是一套外观。yesButton = 重启接管，cancel = 退出。
    box = fluent_message_box(
        "CftunFun 已在运行",
        text
        + "\n\n本程序只允许运行一个实例。\n"
        + "· 重启当前实例 —— 结束正在运行的实例，由本实例接管\n"
        + "· 退出 —— 唤起已运行的窗口后关闭本实例",
        yes_text="重启当前实例",
        cancel_text="退出",
    )
    set_app_icon(box)
    accepted = box.exec()

    if accepted:
        # 请旧实例退出，然后等待它释放锁并接管
        instance.request_shutdown(running.endpoint if running else "")
        if instance.take_over():
            return True
        fail = fluent_message_box(
            "接管失败",
            "未能结束已运行的实例（可能被系统拒绝）。\n"
            "请从托盘菜单退出旧实例，或手动结束该进程后重新启动。",
        )
        set_app_icon(fail)
        fail.exec()
        return False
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

    # 先套用已保存的主题：单实例冲突框等启动阶段对话框也要是主界面同款配色，
    # 否则会出现「弹窗跟主界面不是一套外观」的问题。
    ensure_fluent_theme()

    # 单实例：冲突时让用户决定重启接管或退出（不提供多开）
    instance = SingleInstance()
    if not instance.acquire():
        running = instance.query_running()
        if not _resolve_conflict(instance, running):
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
        msg = fluent_message_box(
            "CftunFun 启动失败",
            f"程序启动异常：{exc}\n\n详细堆栈：\n{detail}",
        )
        set_app_icon(msg)
        msg.exec()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
