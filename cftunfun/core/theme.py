"""主题管理：跟随系统 / 明亮 / 暗黑。

qfluentwidgets 的 setTheme 会自动更新所有 Fluent 控件与 Mica 背景；
自定义 QSS 里写死的颜色需要跟随主题切换，所以这里集中给出两套调色板，
UI 层通过 palette() 取值，避免在界面代码里散落硬编码颜色。
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal
from qfluentwidgets import Theme, setTheme

MODE_SYSTEM = "system"
MODE_LIGHT = "light"
MODE_DARK = "dark"

MODE_LABELS: list[tuple[str, str]] = [
    (MODE_SYSTEM, "跟随系统"),
    (MODE_LIGHT, "明亮"),
    (MODE_DARK, "暗黑"),
]

_ACCENT = "#0A84FF"
_SUCCESS = "#30C85E"
_WARNING = "#F5A623"
_DANGER = "#FF5C5C"


@dataclass(frozen=True)
class Palette:
    """当前主题下的调色板（供自定义 QSS 使用）。"""

    dark: bool
    accent: str
    success: str
    warning: str
    danger: str
    card_bg: str
    card_border: str
    card_border_hover: str
    text_primary: str
    text_secondary: str
    log_bg: str
    log_border: str
    log_text: str
    cmd_text: str
    code_bg: str
    panel_bg: str
    panel_border: str


_DARK_PALETTE = Palette(
    dark=True,
    accent=_ACCENT,
    success=_SUCCESS,
    warning=_WARNING,
    danger=_DANGER,
    card_bg="rgba(255, 255, 255, 0.045)",
    card_border="rgba(255, 255, 255, 0.08)",
    card_border_hover="rgba(255, 255, 255, 0.14)",
    text_primary="rgba(255, 255, 255, 0.92)",
    text_secondary="rgba(255, 255, 255, 0.58)",
    log_bg="rgba(0, 0, 0, 0.28)",
    log_border="rgba(255, 255, 255, 0.08)",
    log_text="rgba(255, 255, 255, 0.88)",
    cmd_text="#8AB4F8",
    code_bg="rgba(0, 0, 0, 0.25)",
    panel_bg="rgba(0, 0, 0, 0.14)",
    panel_border="rgba(255, 255, 255, 0.08)",
)

_LIGHT_PALETTE = Palette(
    dark=False,
    accent=_ACCENT,
    success="#0F8A3C",
    warning="#A35B00",
    danger="#C42B1C",
    card_bg="rgba(255, 255, 255, 0.72)",
    card_border="rgba(0, 0, 0, 0.09)",
    card_border_hover="rgba(0, 0, 0, 0.18)",
    text_primary="rgba(0, 0, 0, 0.90)",
    text_secondary="rgba(0, 0, 0, 0.58)",
    log_bg="rgba(255, 255, 255, 0.88)",
    log_border="rgba(0, 0, 0, 0.10)",
    log_text="rgba(0, 0, 0, 0.88)",
    cmd_text="#1F5FBF",
    code_bg="rgba(0, 0, 0, 0.05)",
    panel_bg="rgba(255, 255, 255, 0.72)",
    panel_border="rgba(0, 0, 0, 0.09)",
)


class ThemeManager(QObject):
    """应用主题并在切换时广播调色板。"""

    changed = Signal(object)  # Palette

    def __init__(self, settings=None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._mode = MODE_SYSTEM
        self._palette = _DARK_PALETTE

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def palette(self) -> Palette:
        return self._palette

    def apply(self, mode: str, *, notify: bool = True) -> None:
        """应用主题；mode 为 system/light/dark。"""
        if mode not in (MODE_SYSTEM, MODE_LIGHT, MODE_DARK):
            mode = MODE_SYSTEM
        self._mode = mode
        if mode == MODE_LIGHT:
            setTheme(Theme.LIGHT)
        elif mode == MODE_DARK:
            setTheme(Theme.DARK)
        else:
            # setTheme(Theme.AUTO) 让 qfluentwidgets 跟随系统深色模式设置
            setTheme(Theme.AUTO)

        self._palette = _DARK_PALETTE if is_dark_active() else _LIGHT_PALETTE
        if self._settings is not None:
            try:
                self._settings.set("theme", mode)
            except OSError:
                pass
        if notify:
            self.changed.emit(self._palette)

    def restore(self) -> None:
        """启动时按已保存的偏好应用主题。"""
        mode = MODE_SYSTEM
        if self._settings is not None:
            try:
                mode = str(self._settings.get("theme") or MODE_SYSTEM)
            except (KeyError, OSError):
                mode = MODE_SYSTEM
        self.apply(mode, notify=False)


def is_dark_active() -> bool:
    """当前是否处于深色外观（跟随系统模式下查询 Windows 主题设置）。"""
    from qfluentwidgets.common.style_sheet import isDarkTheme

    try:
        return bool(isDarkTheme())
    except Exception:
        return True


def palette() -> Palette:
    return _DARK_PALETTE if is_dark_active() else _LIGHT_PALETTE


def label_for(mode: str) -> str:
    for key, label in MODE_LABELS:
        if key == mode:
            return label
    return MODE_LABELS[0][1]
