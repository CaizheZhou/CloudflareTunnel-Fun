"""启动阶段可用的 Fluent 风格对话框。

`main.py` 里的单实例冲突框、启动失败框都发生在 `MainWindow` 创建之前，
原先用的是原生 `QMessageBox`——Windows 系统灰白样式，与 Fluent 主界面
完全不是一回事（用户直接指出「样式这么不一致」）。

这里给出两个薄封装：
  * `ensure_fluent_theme()` 在任何窗口出现前套用已保存的主题偏好，
    否则 Fluent 控件会先按默认主题渲染再闪一下；
  * `fluent_message_box()` 构造与主界面同款外观的对话框。

注意 qfluentwidgets 的 MessageBox 是 MaskDialog（遮罩 + 居中卡片），
它按 parent 的尺寸铺遮罩，所以调用时尽量传顶层窗口；启动早期没有窗口，
传 None 也能独立显示。
"""

from __future__ import annotations

from PySide6.QtWidgets import QWidget

from ..core.app_settings import AppSettings
from ..core.platform_paths import PlatformPaths
from ..core.theme import ThemeManager


def ensure_fluent_theme(paths: PlatformPaths | None = None) -> ThemeManager:
    """在窗口创建前应用已保存的主题，返回管理器供后续复用。

    MainWindow 自己也会建 ThemeManager；这里单独建一个只为了让启动阶段的
    对话框也是正确配色。重复调用 setTheme 无副作用。
    """
    paths = paths or PlatformPaths()
    settings = AppSettings(paths.config_path.parent / "settings.json")
    manager = ThemeManager(settings)
    manager.restore()
    return manager


def shorten_path(path: str, keep: int = 72) -> str:
    """中间省略的长路径：保留盘符与文件名，便于确认是哪个程序。

    直接换行会让弹窗变很宽；截断尾部又看不出可执行文件名。
    """
    if len(path) <= keep:
        return path
    head = keep // 2
    tail = keep - head - 1
    return f"{path[:head]}…{path[-tail:]}"


# 启动早期没有主窗口，但 qfluentwidgets 的 MessageBox 是 MaskDialog：
# 它在 __init__ 里直接读 parent.width()，parent=None 会 AttributeError。
# 这里维持一个不可见的宿主窗口，只为给遮罩提供尺寸基准。
_host: QWidget | None = None


def _host_window() -> QWidget:
    """取/建启动阶段的对话框宿主窗口（不可见，尺寸接近主窗口）。

    MessageBox 的换行宽度按 parent 宽度算（_adjustText: chars = parent.width()/9），
    宿主太宽会让长路径把弹窗撑到屏幕外，所以这里给一个居中的常规尺寸。
    """
    global _host
    if _host is None:
        host = QWidget()
        host.setWindowTitle("CftunFun")
        host.resize(420, 240)
        # 不 show()：仅作为遮罩尺寸基准，避免闪一个空窗口
        _host = host
    return _host


def fluent_message_box(
    title: str,
    content: str = "",
    *,
    parent: QWidget | None = None,
    yes_text: str = "确定",
    cancel_text: str = "",
    max_width: int = 560,
):
    """构造 Fluent MessageBox：yes 按钮必填，cancel 为空则隐藏。

    返回 MessageBox 对象，由调用方决定是否 exec。

    qfluentwidgets 在 __init__ 里用 contentLabel.width() 定尺寸，但此时布局
    还没跑，读到的是无效值（实测 148x135）。这里在布局激活后按 sizeHint
    重算，并限制最大宽度——否则很长的程序路径会把弹窗撑到屏幕外。
    """
    from qfluentwidgets import MessageBox

    box = MessageBox(title, content, parent or _host_window())
    box.yesButton.setText(yes_text)
    if cancel_text:
        box.cancelButton.setText(cancel_text)
    else:
        box.cancelButton.hide()

    # 让布局跑完再量尺寸
    box.widget.layout().activate()
    box.vBoxLayout.activate()
    hint = box.widget.sizeHint()
    width = min(max(hint.width(), 320), max_width)
    height = hint.height()
    box.widget.setFixedSize(width, height)
    # 尺寸变了要重新折行，否则文本按旧宽度换行后溢出
    box._adjustText()
    return box


def set_app_icon(box) -> None:
    """给对话框套上程序图标，避免任务栏出现无图标窗口。"""
    try:
        from .about import app_icon

        box.setWindowIcon(app_icon())
    except Exception:
        pass
