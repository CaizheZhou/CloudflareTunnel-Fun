"""「关于与设置」独立页面：应用信息、版权、通用偏好（托盘 / 自启动）。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import CaptionLabel, FluentIcon, StrongBodyLabel, SubtitleLabel, SwitchButton

from ..core import autostart
from .common import ACCENT, PageHeader, SectionCard, notify_error, notify_success
from .about import AUTHOR, COPYRIGHT, app_icon


class AboutTab(QWidget):
    def __init__(self, ctx, controller, signals, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.controller = controller
        self.signals = signals
        self.setObjectName("aboutInterface")

        from .. import __version__

        outer = QVBoxLayout(self)
        outer.setContentsMargins(36, 28, 36, 24)
        outer.setSpacing(20)
        outer.addWidget(PageHeader("关于与设置", "应用信息、版权声明与桌面行为偏好"))

        # ---- 应用信息卡 ----
        info_card = SectionCard("应用信息", "CftunFun 是 cloudflared 的图形化管理工具：快速隧道、命名隧道、DNS 精确清理一站式完成", self, FluentIcon.INFO)
        top = QHBoxLayout()
        top.setSpacing(20)
        icon = QLabel(info_card.card)
        icon.setPixmap(app_icon().pixmap(88, 88))
        icon.setFixedSize(88, 88)
        top.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)

        col = QVBoxLayout()
        col.setSpacing(6)
        col.addWidget(SubtitleLabel(f"CftunFun · Cloudflare Tunnel 桌面工具 v{__version__}", info_card.card))
        author = StrongBodyLabel(f"作者：{AUTHOR}", info_card.card)
        col.addWidget(author)
        cp = CaptionLabel(COPYRIGHT, info_card.card)
        col.addWidget(cp)
        tech = CaptionLabel(
            "基于 PySide6 6.12 + PySide6-Fluent-Widgets 1.11 构建 · Fluent 深色主题",
            info_card.card,
        )
        col.addWidget(tech)
        top.addLayout(col, 1)
        info_card.body.addLayout(top)

        scope = CaptionLabel(
            "功能边界遵循《CftunFun 完整文档》：不包含主题切换、流量监控、在线编辑 config.yml 等；"
            "所有配置经原子写入并脱敏日志。",
            info_card.card,
        )
        scope.setWordWrap(True)
        scope.setStyleSheet("color: rgba(255,255,255,0.5);")
        info_card.body.addWidget(scope)
        outer.addWidget(info_card)

        # ---- 通用设置卡 ----
        settings_card = SectionCard("通用设置", "桌面行为偏好，立即生效并保存到 ~/.cftunfun/settings.json", self, FluentIcon.SETTING)

        tray_row = QHBoxLayout()
        tray_col = QVBoxLayout()
        tray_col.setSpacing(2)
        tray_title = StrongBodyLabel("关闭窗口时最小化到系统托盘", settings_card.card)
        tray_desc = CaptionLabel(
            "开启后点关闭不退出程序，隧道继续运行；从托盘右键菜单「退出 CftunFun」才会真正退出并清理隧道。",
            settings_card.card,
        )
        tray_desc.setWordWrap(True)
        tray_col.addWidget(tray_title)
        tray_col.addWidget(tray_desc)
        tray_row.addLayout(tray_col, 1)
        self.tray_switch = SwitchButton(settings_card.card)
        self.tray_switch.setOnText("开")
        self.tray_switch.setOffText("关")
        tray_row.addWidget(self.tray_switch)
        settings_card.body.addLayout(tray_row)

        auto_row = QHBoxLayout()
        auto_col = QVBoxLayout()
        auto_col.setSpacing(2)
        auto_title = StrongBodyLabel("开机自启动", settings_card.card)
        auto_desc = CaptionLabel(
            "写入当前用户注册表 Run 键（HKCU，无需管理员权限）；启动后自动检测 cloudflared。",
            settings_card.card,
        )
        auto_desc.setWordWrap(True)
        auto_col.addWidget(auto_title)
        auto_col.addWidget(auto_desc)
        auto_row.addLayout(auto_col, 1)
        self.auto_switch = SwitchButton(settings_card.card)
        self.auto_switch.setOnText("开")
        self.auto_switch.setOffText("关")
        auto_row.addWidget(self.auto_switch)
        settings_card.body.addLayout(auto_row)

        self.auto_hint = CaptionLabel("", settings_card.card)
        self.auto_hint.setWordWrap(True)
        self.auto_hint.setStyleSheet(f"color: {ACCENT};")
        settings_card.body.addWidget(self.auto_hint)
        outer.addWidget(settings_card)
        outer.addStretch(1)

        # 初始化开关状态
        self._loading = False
        self.tray_switch.setChecked(bool(self.ctx.settings.get("close_to_tray")))
        self._sync_autostart_ui()
        self.tray_switch.checkedChanged.connect(self._on_tray_changed)
        self.auto_switch.checkedChanged.connect(self._on_autostart_changed)

    # ---------- 托盘 ----------
    def _on_tray_changed(self, checked: bool) -> None:
        if self._loading:
            return
        try:
            self.ctx.settings.set("close_to_tray", bool(checked))
        except OSError as exc:
            notify_error(self, "保存设置失败", str(exc))
            self._loading = True
            self.tray_switch.setChecked(not checked)
            self._loading = False
            return
        if checked:
            self.signals.tray_hint.emit("已开启最小化到托盘", "点关闭按钮后 CftunFun 将驻留托盘，从托盘菜单退出")
        else:
            self.signals.tray_hint.emit("已关闭最小化到托盘", "点关闭按钮将直接退出并清理隧道")

    # ---------- 开机自启动 ----------
    def _on_autostart_changed(self, checked: bool) -> None:
        if self._loading:
            return
        try:
            if checked:
                ok = autostart.enable()
            else:
                ok = autostart.disable()
        except OSError as exc:
            ok = False
            self.ctx.log_bus.error(f"设置开机自启动失败：{exc}")
        if not ok:
            self.ctx.log_bus.error("当前系统不支持开机自启动设置")
            notify_error(self, "设置失败", "当前系统不支持写入自启动项（仅支持 Windows）")
            self._loading = True
            self.auto_switch.setChecked(not checked)
            self._loading = False
            return
        state = "已开启" if checked else "已关闭"
        self.ctx.log_bus.info(f"开机自启动{state}：{autostart.registered_command() or '（已移除）'}")
        self._sync_autostart_ui()
        notify_success(self, f"开机自启动{state}", "下次开机将自动运行 CftunFun" if checked else "已从自启动项移除")

    def _sync_autostart_ui(self) -> None:
        self._loading = True
        enabled = autostart.is_enabled()
        self.auto_switch.setChecked(enabled)
        cmd = autostart.registered_command()
        self.auto_hint.setText(
            f"当前注册命令：{cmd}" if enabled else "未写入自启动项；开启后写入 HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run"
        )
        self._loading = False
