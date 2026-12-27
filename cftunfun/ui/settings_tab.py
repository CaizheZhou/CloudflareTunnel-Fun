"""「设置」独立页面：外观 / 托盘 / 自启动 / 默认参数 / 更新 / 配置目录。"""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel,
    ComboBox,
    FluentIcon,
    LineEdit,
    PrimaryPushButton,
    PushButton,
    StrongBodyLabel,
    SwitchButton,
)

from ..core import autostart
from ..core.theme import MODE_LABELS, ThemeManager
from ..core.validators import ValidationError, validate_port
from .common import ACCENT, PageHeader, SectionCard, notify_error, notify_info, notify_success
from .update_dialog import UpdatePanel


class SettingsTab(QWidget):
    def __init__(self, ctx, controller, signals, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.controller = controller
        self.signals = signals
        self.theme: ThemeManager | None = getattr(ctx, "theme", None)
        self.setObjectName("settingsInterface")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(36, 28, 36, 24)
        outer.setSpacing(20)
        outer.addWidget(PageHeader("设置", "外观、桌面行为偏好与默认参数，修改后立即生效"))

        # ---- 外观 ----
        look_card = SectionCard("外观", "界面主题；跟随系统会随 Windows 深色模式自动切换", self, FluentIcon.PALETTE)
        theme_row = QHBoxLayout()
        theme_col = QVBoxLayout()
        theme_col.setSpacing(2)
        theme_col.addWidget(StrongBodyLabel("界面主题", look_card.card))
        theme_hint = CaptionLabel("默认「跟随系统」；选择后立即生效并记住", look_card.card)
        theme_hint.setWordWrap(True)
        theme_col.addWidget(theme_hint)
        theme_row.addLayout(theme_col, 1)
        self.theme_combo = ComboBox(look_card.card)
        self.theme_combo.addItems([label for _, label in MODE_LABELS])
        self.theme_combo.setFixedWidth(160)
        theme_row.addWidget(self.theme_combo)
        look_card.body.addLayout(theme_row)
        outer.addWidget(look_card)

        # ---- 窗口与托盘 ----
        tray_card = SectionCard("窗口与托盘", "控制关闭按钮的行为与托盘驻留", self, FluentIcon.SETTING)
        tray_row = QHBoxLayout()
        tray_col = QVBoxLayout()
        tray_col.setSpacing(2)
        tray_col.addWidget(StrongBodyLabel("关闭窗口时最小化到系统托盘", tray_card.card))
        desc = CaptionLabel(
            "开启后点关闭不退出程序，隧道继续运行；从托盘右键菜单「退出 CftunFun」才会真正退出并清理隧道。",
            tray_card.card,
        )
        desc.setWordWrap(True)
        tray_col.addWidget(desc)
        tray_row.addLayout(tray_col, 1)
        self.tray_switch = SwitchButton(tray_card.card)
        self.tray_switch.setOnText("开")
        self.tray_switch.setOffText("关")
        tray_row.addWidget(self.tray_switch)
        tray_card.body.addLayout(tray_row)
        outer.addWidget(tray_card)

        # ---- 开机自启动 ----
        auto_card = SectionCard("开机自启动", "写入当前用户注册表 Run 键（HKCU，无需管理员权限）", self, FluentIcon.POWER_BUTTON)
        auto_row = QHBoxLayout()
        auto_col = QVBoxLayout()
        auto_col.setSpacing(2)
        auto_col.addWidget(StrongBodyLabel("登录 Windows 后自动启动 CftunFun", auto_card.card))
        auto_desc = CaptionLabel("启动后自动检测 cloudflared 并检查更新", auto_card.card)
        auto_desc.setWordWrap(True)
        auto_col.addWidget(auto_desc)
        auto_row.addLayout(auto_col, 1)
        self.auto_switch = SwitchButton(auto_card.card)
        self.auto_switch.setOnText("开")
        self.auto_switch.setOffText("关")
        auto_row.addWidget(self.auto_switch)
        auto_card.body.addLayout(auto_row)

        # 仅在开启自启动时有意义，故单独一行、可独立关闭
        minimize_row = QHBoxLayout()
        minimize_col = QVBoxLayout()
        minimize_col.setSpacing(2)
        self.minimize_title = StrongBodyLabel("开机自启动后自动最小化到托盘", auto_card.card)
        minimize_col.addWidget(self.minimize_title)
        self.minimize_desc = CaptionLabel(
            "开启则开机后静默驻留托盘，不弹出主窗口；关闭则照常显示主窗口。",
            auto_card.card,
        )
        self.minimize_desc.setWordWrap(True)
        minimize_col.addWidget(self.minimize_desc)
        minimize_row.addLayout(minimize_col, 1)
        self.autostart_minimize_switch = SwitchButton(auto_card.card)
        self.autostart_minimize_switch.setOnText("开")
        self.autostart_minimize_switch.setOffText("关")
        minimize_row.addWidget(self.autostart_minimize_switch)
        auto_card.body.addLayout(minimize_row)

        self.auto_hint = CaptionLabel("", auto_card.card)
        self.auto_hint.setWordWrap(True)
        self.auto_hint.setStyleSheet(f"color: {ACCENT};")
        auto_card.body.addWidget(self.auto_hint)
        outer.addWidget(auto_card)

        # ---- 默认参数 ----
        default_card = SectionCard("默认参数", "快速隧道页的端口与 Host 头", self, FluentIcon.DOCUMENT)
        port_row = QHBoxLayout()
        port_col = QVBoxLayout()
        port_col.setSpacing(2)
        port_col.addWidget(StrongBodyLabel("默认端口", default_card.card))
        port_hint = CaptionLabel("未记住上次输入时使用的端口号", default_card.card)
        port_col.addWidget(port_hint)
        port_row.addLayout(port_col, 1)
        self.port_edit = LineEdit(default_card.card)
        self.port_edit.setFixedWidth(160)
        self.port_edit.setPlaceholderText("8088")
        port_row.addWidget(self.port_edit)
        self.port_save_btn = PushButton("保存", default_card.card)
        self.port_save_btn.clicked.connect(self._save_default_port)
        port_row.addWidget(self.port_save_btn)
        default_card.body.addLayout(port_row)

        remember_row = QHBoxLayout()
        remember_col = QVBoxLayout()
        remember_col.setSpacing(2)
        remember_col.addWidget(StrongBodyLabel("记住上次使用的端口与 Host 头", default_card.card))
        remember_hint = CaptionLabel(
            "开启后每次启动隧道都会记录本次输入，下次打开程序自动回填。",
            default_card.card,
        )
        remember_hint.setWordWrap(True)
        remember_col.addWidget(remember_hint)
        remember_row.addLayout(remember_col, 1)
        self.remember_switch = SwitchButton(default_card.card)
        self.remember_switch.setOnText("开")
        self.remember_switch.setOffText("关")
        remember_row.addWidget(self.remember_switch)
        default_card.body.addLayout(remember_row)
        outer.addWidget(default_card)

        # ---- 软件更新 ----
        update_card = SectionCard(
            "软件更新",
            "通过 GitHub Release 检查新版本；国内直连不可用时自动改用加速镜像，下载后强制校验 SHA256",
            self,
            FluentIcon.UPDATE,
        )
        auto_update_row = QHBoxLayout()
        auto_update_col = QVBoxLayout()
        auto_update_col.setSpacing(2)
        auto_update_col.addWidget(StrongBodyLabel("启动时自动检查更新", update_card.card))
        au_desc = CaptionLabel("发现新版本时弹窗提示；下载与安装始终需要你确认", update_card.card)
        au_desc.setWordWrap(True)
        auto_update_col.addWidget(au_desc)
        auto_update_row.addLayout(auto_update_col, 1)
        self.auto_update_switch = SwitchButton(update_card.card)
        self.auto_update_switch.setOnText("开")
        self.auto_update_switch.setOffText("关")
        auto_update_row.addWidget(self.auto_update_switch)
        update_card.body.addLayout(auto_update_row)

        self.update_panel = UpdatePanel(self.ctx, self.controller, update_card.card)
        update_card.body.addWidget(self.update_panel)
        outer.addWidget(update_card)

        # ---- 配置目录 ----
        path_card = SectionCard("配置文件位置", "本程序的本地配置存放目录", self, FluentIcon.FOLDER)
        path_row = QHBoxLayout()
        self.path_label = CaptionLabel(str(self.ctx.paths.cftunfun_dir), path_card.card)
        self.path_label.setWordWrap(True)
        path_row.addWidget(self.path_label, 1)
        self.open_dir_btn = PrimaryPushButton(FluentIcon.FOLDER, "打开目录", path_card.card)
        self.open_dir_btn.setFixedHeight(32)
        self.open_dir_btn.clicked.connect(self._open_config_dir)
        path_row.addWidget(self.open_dir_btn)
        path_card.body.addLayout(path_row)
        outer.addWidget(path_card)
        outer.addStretch(1)

        # ---- 初始化状态 ----
        self._loading = True
        self._sync_theme_combo()
        self.tray_switch.setChecked(bool(self.ctx.settings.get("close_to_tray")))
        self.port_edit.setText(str(self.ctx.settings.get("default_port") or 8088))
        self.auto_update_switch.setChecked(bool(self.ctx.settings.get("check_update_on_startup")))
        self.remember_switch.setChecked(bool(self.ctx.settings.get("remember_last_inputs")))
        self.autostart_minimize_switch.setChecked(
            bool(self.ctx.settings.get("autostart_minimize_to_tray"))
        )
        self._sync_autostart_ui()
        self._loading = False

        self.theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        self.tray_switch.checkedChanged.connect(self._on_tray_changed)
        self.auto_switch.checkedChanged.connect(self._on_autostart_changed)
        self.autostart_minimize_switch.checkedChanged.connect(self._on_autostart_minimize_changed)
        self.auto_update_switch.checkedChanged.connect(self._on_auto_update_changed)
        self.remember_switch.checkedChanged.connect(self._on_remember_changed)

    # ---------- 主题 ----------
    def _sync_theme_combo(self) -> None:
        mode = "system"
        if self.theme is not None:
            mode = self.theme.mode
        elif self.ctx.settings is not None:
            mode = str(self.ctx.settings.get("theme") or "system")
        index = next((i for i, (key, _) in enumerate(MODE_LABELS) if key == mode), 0)
        self.theme_combo.setCurrentIndex(index)

    def _on_theme_changed(self, index: int) -> None:
        if self._loading or not 0 <= index < len(MODE_LABELS):
            return
        mode = MODE_LABELS[index][0]
        if self.theme is not None:
            self.theme.apply(mode)
        else:
            try:
                self.ctx.settings.set("theme", mode)
            except OSError as exc:
                notify_error(self, "保存失败", str(exc))

    # ---------- 自动检查更新 ----------
    def _on_auto_update_changed(self, checked: bool) -> None:
        if self._loading:
            return
        self._save_bool("check_update_on_startup", checked, self.auto_update_switch)

    def _on_remember_changed(self, checked: bool) -> None:
        if self._loading:
            return
        self._save_bool("remember_last_inputs", checked, self.remember_switch)

    def _save_bool(self, key: str, checked: bool, switch) -> None:
        try:
            self.ctx.settings.set(key, bool(checked))
        except OSError as exc:
            notify_error(self, "保存设置失败", str(exc))
            self._loading = True
            switch.setChecked(not checked)
            self._loading = False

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
            ok = autostart.enable() if checked else autostart.disable()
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
        notify_success(self, f"开机自启动{state}", "下次登录将自动运行 CftunFun" if checked else "已从自启动项移除")

    def _on_autostart_minimize_changed(self, checked: bool) -> None:
        if self._loading:
            return
        self._save_bool("autostart_minimize_to_tray", checked, self.autostart_minimize_switch)

    def _sync_autostart_ui(self) -> None:
        self._loading = True
        enabled = autostart.is_enabled()
        self.auto_switch.setChecked(enabled)
        cmd = autostart.registered_command()
        self.auto_hint.setText(
            f"当前注册命令：{cmd}" if enabled else "未写入自启动项；开启后写入 HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run"
        )
        # 「开机后自动最小化」只在已开启自启动时才有意义
        self.autostart_minimize_switch.setEnabled(enabled)
        self.minimize_title.setEnabled(enabled)
        self.minimize_desc.setEnabled(enabled)
        self._loading = False

    # ---------- 默认端口 ----------
    def _save_default_port(self) -> None:
        try:
            port = validate_port(self.port_edit.text(), default=8088)
        except ValidationError as exc:
            notify_error(self, "端口非法", str(exc))
            return
        try:
            self.ctx.settings.set("default_port", port)
        except OSError as exc:
            notify_error(self, "保存失败", str(exc))
            return
        notify_success(self, "已保存", f"默认端口改为 {port}")
        self.ctx.log_bus.info(f"默认端口已更新为 {port}")

    def _open_config_dir(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        self.ctx.paths.ensure_dirs()
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.ctx.paths.cftunfun_dir)))
        notify_info(self, "已打开配置目录", str(self.ctx.paths.cftunfun_dir))
