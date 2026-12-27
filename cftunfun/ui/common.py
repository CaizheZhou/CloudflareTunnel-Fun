"""Fluent 风格公共组件与样式常量（颜色取自当前主题调色板）。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    FluentIcon,
    InfoBar,
    InfoBarPosition,
    StrongBodyLabel,
    SubtitleLabel,
    ToolButton,
    setFont,
)

from ..core.theme import palette

# 固定强调色（不随主题变化，保证品牌一致）
ACCENT = "#0A84FF"
SUCCESS = "#30C85E"
WARNING = "#F5A623"
DANGER = "#FF5C5C"


def current_palette():
    """当前主题调色板；界面在主题切换后重新调用以刷新颜色。"""
    return palette()


def card_qss() -> str:
    p = palette()
    return f"""
SimpleCardWidget, CardWidget {{
    background-color: {p.card_bg};
    border: 1px solid {p.card_border};
    border-radius: 12px;
}}
SimpleCardWidget:hover, CardWidget:hover {{
    border: 1px solid {p.card_border_hover};
}}
"""


# 兼容旧引用：模块级常量取导入时的主题
CARD_QSS = card_qss()


def _overlay_parent(parent: QWidget) -> QWidget:
    """把提示条挂到顶层窗口，而不是调用点传进来的局部控件。

    qfluentwidgets 的 BottomRightInfoBarManager 按 infoBar.parent() 的尺寸定位。
    从底部状态条（BottomPanel）弹提示时，父控件只有几十像素高，
    提示条就被挤到状态条上方叠成一条，看起来像压在状态框上。
    统一挂到顶层窗口，右下角才是「窗口」的右下角。
    """
    return parent.window() if parent is not None else parent


def fill_message_box(
    box,
    container: QWidget | None = None,
    *,
    min_width: int = 520,
    pad: int = 24,
) -> None:
    """把自定义内容装进 Fluent MessageBox，并按真实内容定尺寸。

    为什么不能直接用 MessageBox 的默认尺寸逻辑——两个独立缺陷叠加：

    1. `MessageBox.__init__` 末尾执行 `setFixedSize(...)`，尺寸按它自己的
       `contentLabel.y() + height() + 105` 算。调用方是之后才插入自己的表单，
       随后的 resize / setMinimumSize 全部被 fixed 挡住，widget 停在旧尺寸上。
    2. MessageBox 的 vBoxLayout 四个边距都是 0，buttonGroup 下边缘就是
       widget 下边缘（实测只差 1px）。150% DPI 下这 1px 被取整掉，按钮底部
       和圆角边框直接消失。

    所以这里先解掉 fixed，再补内边距，最后用布局跑完后的 sizeHint 定尺寸。
    手工相加各项高度会漏项（实测少算 50px，把内容挤扁）。

    `container` 传 None 表示保留 MessageBox 自带的 contentLabel（纯文本弹窗）。
    这类弹窗同样受上面两个缺陷影响——文字贴边、按钮贴边，所以也要走这里。
    """
    from PySide6.QtWidgets import QSizePolicy, QVBoxLayout

    # 关键：先解除 __init__ 里那次 setFixedSize（它同时设了 min 与 max，
    # 只解 max 的话 widget 仍被钉死，后面的 resize 全无效）
    box.widget.setMinimumSize(0, 0)
    box.widget.setMaximumSize(16777215, 16777215)
    box.widget.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)

    if container is not None:
        box.contentLabel.hide()
        box.vBoxLayout.removeWidget(box.contentLabel)
        container.setMinimumWidth(min_width - pad * 2)
        box.vBoxLayout.insertWidget(1, container)
        box.vBoxLayout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetNoConstraint)

    box.vBoxLayout.setContentsMargins(pad, pad, pad, pad)
    box.vBoxLayout.setSpacing(8)
    # buttonGroup 自带底色（浅色主题下是一块灰）。它原本贴住卡片下边缘充当
    # 页脚，加了内边距后就成了卡片中间一个孤立的灰框。只让它透明——必须用
    # ID 选择器限定作用域，裸 setStyleSheet 会级联到子按钮，把「取消」变灰底。
    box.buttonGroup.setObjectName("cftunfunDialogButtons")
    box.buttonGroup.setStyleSheet(
        "QFrame#cftunfunDialogButtons { background: transparent; border: none; }"
    )

    # 让布局真正跑一遍，sizeHint 才是按当前字体算出来的
    if container is not None:
        container.adjustSize()
        if container.layout() is not None:
            container.layout().activate()
    box.vBoxLayout.activate()
    if box.widget.layout() is not None:
        box.widget.layout().activate()

    hint = box.widget.sizeHint()
    box.widget.setFixedSize(max(hint.width(), min_width), hint.height())


def notify_success(parent: QWidget, title: str, content: str = "") -> None:
    InfoBar.success(title, content, orient=Qt.Orientation.Horizontal, isClosable=True, duration=3500, position=InfoBarPosition.BOTTOM_RIGHT, parent=_overlay_parent(parent))


def notify_error(parent: QWidget, title: str, content: str = "") -> None:
    InfoBar.error(title, content, orient=Qt.Orientation.Horizontal, isClosable=True, duration=6000, position=InfoBarPosition.BOTTOM_RIGHT, parent=_overlay_parent(parent))


def notify_warning(parent: QWidget, title: str, content: str = "") -> None:
    InfoBar.warning(title, content, orient=Qt.Orientation.Horizontal, isClosable=True, duration=4500, position=InfoBarPosition.BOTTOM_RIGHT, parent=_overlay_parent(parent))


def notify_info(parent: QWidget, title: str, content: str = "") -> None:
    InfoBar.info(title, content, orient=Qt.Orientation.Horizontal, isClosable=True, duration=3000, position=InfoBarPosition.BOTTOM_RIGHT, parent=_overlay_parent(parent))


class SectionCard(QWidget):
    """带标题、副标题与内容区的圆角卡片。"""

    def __init__(
        self,
        title: str,
        subtitle: str = "",
        parent: QWidget | None = None,
        icon: FluentIcon | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("sectionCard")
        from qfluentwidgets import SimpleCardWidget

        self.card = SimpleCardWidget(self)
        self.card.setStyleSheet(card_qss())
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.card)

        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(20, 16, 20, 18)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(10)
        if icon is not None:
            btn = ToolButton(icon)
            btn.setFixedSize(28, 28)
            btn.setEnabled(False)
            header.addWidget(btn)
        title_label = StrongBodyLabel(title, self.card)
        setFont(title_label, 16, QFont.Weight.DemiBold)
        header.addWidget(title_label)
        header.addStretch(1)
        layout.addLayout(header)

        if subtitle:
            desc = CaptionLabel(subtitle, self.card)
            desc.setWordWrap(True)
            layout.addWidget(desc)
        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(12)
        layout.addLayout(self.body)

    def refresh_theme(self) -> None:
        self.card.setStyleSheet(card_qss())


class PageHeader(QWidget):
    def __init__(self, title: str, subtitle: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        t = SubtitleLabel(title, self)
        setFont(t, 24, QFont.Weight.Bold)
        s = BodyLabel(subtitle, self)
        s.setWordWrap(True)
        self._subtitle = s
        self._apply_subtitle_color()
        layout.addWidget(t)
        layout.addWidget(s)

    def _apply_subtitle_color(self) -> None:
        self._subtitle.setStyleSheet(f"color: {palette().text_secondary};")

    def refresh_theme(self) -> None:
        self._apply_subtitle_color()


class StatusPill(QWidget):
    """圆点 + 文案的状态徽章。"""

    def __init__(self, text: str = "", color: str = ACCENT, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.dot = QLabel(self)
        self.dot.setFixedSize(8, 8)
        self.dot.setStyleSheet(f"background-color: {color}; border-radius: 4px;")
        self.label = CaptionLabel(text, self)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 10, 4)
        layout.setSpacing(7)
        layout.addWidget(self.dot)
        layout.addWidget(self.label)
        self.setStyleSheet("background-color: rgba(128,128,128,0.16); border-radius: 10px;")

    def set_status(self, text: str, color: str = ACCENT) -> None:
        self.label.setText(text)
        self.dot.setStyleSheet(f"background-color: {color}; border-radius: 4px;")


class LogHighlighter(QSyntaxHighlighter):
    def highlightBlock(self, text: str) -> None:
        p = palette()
        colors = {
            "[OK]": QColor(p.success),
            "[WARN]": QColor(p.warning),
            "[ERROR]": QColor(p.danger),
            "[CMD]": QColor(p.cmd_text),
        }
        for prefix, color in colors.items():
            if text.startswith(prefix) or f" {prefix}" in text:
                fmt = QTextCharFormat()
                fmt.setForeground(color)
                index = text.find(prefix)
                self.setFormat(index, len(prefix), fmt)
                break


def refresh_theme_tree(root: QWidget) -> None:
    """主题切换后递归刷新页面内的自定义样式。"""
    for widget in [root, *root.findChildren(QWidget)]:
        hook = getattr(widget, "refresh_theme", None)
        if callable(hook):
            try:
                hook()
            except Exception:
                pass
    highlighter = getattr(root, "highlighter", None)
    if highlighter is not None:
        try:
            highlighter.rehighlight()
        except Exception:
            pass


def query_latest_version_async(owner: QWidget, ctx, on_done=None) -> None:
    """后台查询 cloudflared 最新版本，不占用全局操作锁。

    该查询要探测多个镜像，弱网下可达数秒；若放进 controller 的全局锁，
    会让其它页面（如「检查更新」）长时间不可用。
    """
    from PySide6.QtCore import QThread, Signal

    if not getattr(ctx.binary_status, "found", False):
        return

    class _Thread(QThread):
        done = Signal()

        def run(self_inner) -> None:
            try:
                ctx.services.installer.check_latest()
            except Exception as exc:
                ctx.log_bus.warn(f"版本查询异常：{exc}")
            self_inner.done.emit()

    thread = _Thread(owner)
    if on_done is not None:
        thread.done.connect(on_done)
    thread.done.connect(thread.deleteLater)
    thread.start()
    # 保持引用，避免线程对象被 GC 回收
    owner._version_thread = thread
