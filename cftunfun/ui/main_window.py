"""主窗口：Win11 Fluent 导航 + 5 功能页 + 常驻底部状态/日志区。"""

from __future__ import annotations

import os
import sys

from PySide6.QtCore import QRect, QTimer, Qt
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import QFrame, QScrollArea, QSystemTrayIcon, QVBoxLayout, QWidget
from qfluentwidgets import FluentIcon, FluentWindow, MessageBox, setThemeColor

from ..core.models import OpState
from ..core.theme import ThemeManager
from ..services.context import AppContext
from .about import app_icon
from .about_tab import AboutTab
from .common import (
    ACCENT,
    fill_message_box,
    notify_error,
    notify_success,
    notify_warning,
    query_latest_version_async,
    refresh_theme_tree,
)
from .log_panel import BottomPanel
from .settings_tab import SettingsTab
from .signals import AppSignals
from .tabs.account_tab import AccountTab
from .tabs.home_tab import HomeTab
from .tabs.named_tunnel_tab import NamedTunnelTab
from .tabs.quick_tunnel_tab import QuickTunnelTab
from .tabs.tunnel_manager_tab import TunnelManagerTab
from .task_runner import OperationController
from .tray import TrayManager


class MainWindow(FluentWindow):
    def __init__(self, ctx: AppContext, instance=None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.instance = instance
        self.signals = AppSignals(self)
        self.controller = OperationController(ctx, self)
        # 回调自身抛异常时也要让用户看见，否则表现为「点了没反应」
        self.controller.callback_failed.connect(self._on_callback_failed)
        self._force_exit = False

        setThemeColor(ACCENT)
        # 主题由用户偏好决定（默认跟随系统）
        self.theme = ThemeManager(ctx.settings, self)
        ctx.theme = self.theme
        self.theme.restore()
        self.theme.changed.connect(self._on_theme_changed)
        self.setWindowIcon(app_icon())
        self.setWindowTitle("CftunFun · Cloudflare Tunnel 桌面工具")
        self._apply_screen_fit()
        self.navigationInterface.setExpandWidth(220)
        self.navigationInterface.setMinimumExpandWidth(220)

        self.home_tab = HomeTab(ctx, self.controller, self.signals, self)
        self.quick_tab = QuickTunnelTab(ctx, self.controller, self.signals, self)
        self.named_tab = NamedTunnelTab(ctx, self.controller, self.signals, self)
        self.account_tab = AccountTab(ctx, self.controller, self.signals, self)
        self.manager_tab = TunnelManagerTab(ctx, self.controller, self.signals, self)
        self.settings_tab = SettingsTab(ctx, self.controller, self.signals, self)
        self.about_tab = AboutTab(ctx, self.controller, self.signals, self)

        for tab in (self.home_tab, self.quick_tab, self.named_tab, self.account_tab, self.manager_tab, self.settings_tab, self.about_tab):
            self._wrap_scrollable(tab)

        self.addSubInterface(self.home_tab, FluentIcon.HOME, "首页")
        self.addSubInterface(self.quick_tab, FluentIcon.CLOUD, "快速隧道")
        self.addSubInterface(self.named_tab, FluentIcon.LINK, "命名隧道与域名绑定")
        self.addSubInterface(self.account_tab, FluentIcon.CERTIFICATE, "账号与凭据")
        self.addSubInterface(self.manager_tab, FluentIcon.FOLDER, "隧道管理")
        self.addSubInterface(self.settings_tab, FluentIcon.SETTING, "设置")
        self.addSubInterface(self.about_tab, FluentIcon.INFO, "关于")
        self.navigationInterface.expand(useAni=False)

        # 首页的快捷入口靠这个回调跳转，避免首页直接依赖 MainWindow 类型
        self.home_tab.on_navigate = self._navigate_by_key

        self.bottom_panel = BottomPanel(ctx, self.controller, self)
        self.bottom_panel.about_btn.clicked.connect(lambda: self.switchTo(self.about_tab))
        self.bottom_panel.settings_btn.clicked.connect(lambda: self.switchTo(self.settings_tab))
        central = QWidget(self)
        central.setObjectName("centralContainer")
        # Mica 是窗口背后的模糊层，只有上层控件真正透明才能透出。
        # 实测：仅设 QSS `background: transparent` 不够——WA_StyledBackground
        # 会让控件继续用调色板里的 #000000 填充，把 Mica 整块挡住。
        # 需要同时关闭 WA_StyledBackground 并让控件不绘制背景。
        self._make_transparent(central)
        self._make_transparent(self.stackedWidget)
        vbox = QVBoxLayout(central)
        vbox.setContentsMargins(0, 0, 0, 0)
        vbox.setSpacing(0)
        self.widgetLayout.removeWidget(self.stackedWidget)
        vbox.addWidget(self.stackedWidget, 1)
        vbox.addWidget(self.bottom_panel)
        self.widgetLayout.addWidget(central)

        # 系统托盘
        self.tray = TrayManager(self, self)
        self.tray.show_requested.connect(lambda: self.bottom_panel.refresh_status())
        self.tray.quit_requested.connect(self._quit_from_tray)
        self.tray.start()
        self.signals.tray_hint.connect(
            lambda title, content: self.tray.notify(title, content, QSystemTrayIcon.MessageIcon.Information)
        )

        # 第二个实例启动时唤起本窗口（单实例通道）
        if instance is not None:
            instance.activation_requested.connect(self._on_activation_requested)
            instance.shutdown_requested.connect(self._on_shutdown_requested)

        QTimer.singleShot(0, self._startup_detect)
        # 启动后延迟检查更新，避免与启动检测抢占带宽和日志
        QTimer.singleShot(4000, self._startup_update_check)

        # 开机自启动且用户选择「自动最小化到托盘」：静默驻留托盘
        if self._is_autostart_launch() and self.ctx.settings.get("autostart_minimize_to_tray"):
            QTimer.singleShot(600, self._start_hidden)

    def _start_hidden(self) -> None:
        """启动后直接隐藏到托盘，并在通知里说明如何唤回。"""
        if not self.tray.tray.isVisible():
            return
        self.hide()
        self.ctx.log_bus.info("开机自启动：已最小化到系统托盘")
        self.tray.notify(
            "CftunFun 已在后台运行",
            "由开机自启动启动，已驻留托盘。双击托盘图标或右键「显示主窗口」可打开。",
            QSystemTrayIcon.MessageIcon.Information,
        )

    def _startup_update_check(self) -> None:
        """启动静默检查更新；失败只记日志，不打扰用户。"""
        if not self.ctx.settings.get("check_update_on_startup"):
            return
        self.about_tab.update_panel.check(silent=True)

    def _navigate_by_key(self, key: str) -> None:
        """首页快捷入口的跳转：key → 页面。

        用 key 而不是直接传 widget，是为了让首页不必持有各页面的引用。
        """
        targets = {
            "home": self.home_tab,
            "quick": self.quick_tab,
            "named": self.named_tab,
            "account": self.account_tab,
            "manager": self.manager_tab,
            "settings": self.settings_tab,
            "about": self.about_tab,
        }
        target = targets.get(key)
        if target is not None:
            self.switchTo(target)

    def _on_theme_changed(self, _palette) -> None:
        """主题切换后刷新自定义样式（Mica 与 Fluent 控件由 setTheme 处理）。"""
        for tab in (
            self.home_tab,
            self.quick_tab,
            self.named_tab,
            self.account_tab,
            self.manager_tab,
            self.settings_tab,
            self.about_tab,
        ):
            refresh_theme_tree(tab)
        self.bottom_panel.refresh_theme()
        # 主题切换后重新应用 Mica（qfluentwidgets 会随主题改窗口底色）
        self._apply_mica()
        self.update()

    def _on_shutdown_requested(self) -> None:
        """另一个实例要求接管：清理后退出，让出锁。"""
        self.ctx.log_bus.info("新实例请求接管，正在退出当前实例 ...")
        self._force_exit = True
        self.close()
        from PySide6.QtWidgets import QApplication

        QApplication.quit()

    def _is_autostart_launch(self) -> bool:
        """判断本次启动是否来自开机自启动（注册表命令与当前进程一致）。"""
        try:
            from ..core import autostart

            registered = autostart.registered_command()
            if not registered:
                return False
            current = os.path.abspath(sys.executable).lower()
            return current in registered.lower()
        except Exception:
            return False

    def _on_activation_requested(self) -> None:
        """已有实例被再次启动：把窗口提到前台。"""
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.tray.notify("CftunFun 已在运行", "已将已打开的窗口切换到前台。", QSystemTrayIcon.MessageIcon.Information)

    def _apply_mica(self) -> None:
        """应用 Windows 11 Mica 云母效果，并给窗口一个跟随主题的兜底底色。

        三个要点：

        1. qfluentwidgets 给窗口设的 QSS 选择器是 `AcrylicWindow{...}`，而实际
           类名是 `FluentWindow`，选择器不匹配 → background:transparent 从未
           生效，窗口被不透明底色填满，Mica 完全看不到。按真实类名重写一遍。
        2. setMicaEffectEnabled 必须在窗口创建后（showEvent）调用，否则 DWM
           拿不到有效的窗口句柄。
        3. **必须设一个跟随主题的兜底底色**。窗口设成 transparent 后，Mica
           生效时背景由 DWM 绘制；但 Mica 在部分环境会失效（远程桌面、
           虚拟机、旧驱动、被其它程序的 DWM 钩子干扰），此时透明窗口直接
           露出黑色——导航栏按浅色主题画的深色文字就完全看不见了。
           给窗口一个和主题一致的底色，Mica 正常时它被模糊层覆盖，
           失效时也不会黑屏。

        注意：不能设 WA_NoSystemBackground —— 那会让 Qt 不再清除背景，
        页面切换时出现上一页残影（实测踩到）。
        """
        from ..core.theme import palette

        name = type(self).__name__
        p = palette()
        # 兜底底色与 qfluentwidgets 的窗口底色一致：浅色 #f3f3f3 / 深色 #202020
        fallback = "#202020" if p.dark else "#f3f3f3"
        self.setStyleSheet(
            f"{name}{{background:{fallback};}}"
            "AcrylicWindow{background:transparent}"
            "MSFluentWindow{background:transparent}"
            "FluentWindow{background:transparent}"
        )
        self.setAutoFillBackground(True)
        window_palette = self.palette()
        window_palette.setColor(window_palette.ColorRole.Window, QColor(fallback))
        self.setPalette(window_palette)

        # 导航面板必须单独处理：NavigationInterface 设了
        # WA_TranslucentBackground，NavigationPanel 走 paintEvent 时如果
        # acrylicBrush 不可用（远程桌面/虚拟机/旧驱动常见），就会回落到
        # 普通绘制——而它没有应用任何 qfluentwidgets 样式表，调色板 Window
        # 是 Qt 默认的 #000000。结果就是浅色主题下导航栏一片黑，深色的
        # 导航文字完全看不见（用户反馈「很多地方字都看不到」就是这个）。
        # 这里给面板一个跟随主题的实色底，acrylic 可用时会被模糊层覆盖。
        self._style_navigation_panel(fallback, p.dark)

        self.setMicaEffectEnabled(True)

    def _style_navigation_panel(self, background: str, dark: bool) -> None:
        """给导航面板设置跟随主题的底色，兜住 acrylic 不可用的情况。

        只设 NavigationPanel 本身不够：面板里套了 ScrollArea，它的 viewport
        和内部 scrollWidget 各有自己的背景。实测只改面板时，导航项下方那片
        空区域仍然是黑的（qfluentwidgets 没给它们应用样式表，Qt 默认填充
        #000000）。必须把整条链路都设成同一个底色。
        """
        nav = getattr(self, "navigationInterface", None)
        panel = getattr(nav, "panel", None) if nav is not None else None
        if panel is None:
            return

        text_color = "#ffffff" if dark else "#000000"
        try:
            panel.setStyleSheet(
                f"NavigationPanel{{background:{background};border:none;}}"
                f"ScrollArea{{background:{background};border:none;}}"
                f"QScrollArea{{background:{background};border:none;}}"
                f"QWidget#scrollWidget{{background:{background};}}"
            )
            panel_palette = panel.palette()
            for role in (
                panel_palette.ColorRole.Window,
                panel_palette.ColorRole.Base,
            ):
                panel_palette.setColor(role, QColor(background))
            panel_palette.setColor(
                panel_palette.ColorRole.WindowText, QColor(text_color)
            )
            panel_palette.setColor(panel_palette.ColorRole.Text, QColor(text_color))
            panel.setPalette(panel_palette)

            # 逐个兜住内部控件：ScrollArea / viewport / scrollWidget
            for attr in ("scrollArea", "scrollWidget"):
                child = getattr(panel, attr, None)
                if child is None:
                    continue
                child.setStyleSheet(f"background:{background};border:none;")
                child_palette = child.palette()
                child_palette.setColor(child_palette.ColorRole.Window, QColor(background))
                child_palette.setColor(child_palette.ColorRole.Base, QColor(background))
                child.setPalette(child_palette)
            scroll = getattr(panel, "scrollArea", None)
            viewport = getattr(scroll, "viewport", None)
            if callable(viewport):
                try:
                    view = viewport()
                    view.setStyleSheet(f"background:{background};border:none;")
                except RuntimeError:
                    pass

            # 标题栏同属导航区，一并处理，避免左上角留一块黑
            title_bar = self.titleBar if hasattr(self, "titleBar") else None
            if title_bar is not None:
                title_bar.setStyleSheet(
                    f"TitleBar{{background:{background};border:none;}}"
                )
            panel.update()
            if scroll is not None:
                scroll.update()
        except RuntimeError:
            pass

    @staticmethod
    def _make_transparent(widget: QWidget) -> None:
        """让控件背景透明，从而透出窗口背后的 Mica 模糊层。

        只用 QSS + WA_StyledBackground=False；不要设 WA_NoSystemBackground，
        否则 Qt 停止清除背景，页面切换会留下上一页残影。
        """
        widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        widget.setAutoFillBackground(False)
        palette = widget.palette()
        palette.setColor(palette.ColorRole.Window, Qt.GlobalColor.transparent)
        palette.setColor(palette.ColorRole.Base, Qt.GlobalColor.transparent)
        widget.setPalette(palette)
        widget.setStyleSheet("background: transparent;")

    def _on_callback_failed(self, message: str) -> None:
        """界面回调异常时给出可见提示：任务其实成功了，只是界面没更新。"""
        notify_error(self, "界面更新异常", message)

    def _apply_screen_fit(self) -> None:
        """按当前屏幕可用区域与 DPI 缩放自适应窗口尺寸并居中，避免高分屏下被裁切。"""
        screen = QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else QRect(0, 0, 1280, 900)
        margin = 40
        max_w = max(640, avail.width() - margin)
        max_h = max(480, avail.height() - margin)
        self.setMinimumSize(min(1020, max_w), min(700, max_h))
        width = min(1280, max(1020, int(avail.width() * 0.78)), max_w)
        height = min(900, max(700, int(avail.height() * 0.84)), max_h)
        self.resize(width, height)
        self.move(
            avail.x() + max(0, (avail.width() - width) // 2),
            avail.y() + max(0, (avail.height() - height) // 2),
        )

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # Mica 必须在窗口真正创建后应用（__init__ 里 winId 尚未生成，
        # 那时调用 setMicaEffect 不会生效）
        if not getattr(self, "_mica_applied", False):
            self._mica_applied = True
            self._apply_mica()
        # 多显示器 / 缩放比例变化后，若窗口越界则收回到可用区域内
        screen = QGuiApplication.screenAt(self.geometry().center()) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        geo = self.geometry()
        if geo.right() > avail.right() or geo.bottom() > avail.bottom() or geo.left() < avail.left() or geo.top() < avail.top():
            width = min(geo.width(), avail.width() - 20)
            height = min(geo.height(), avail.height() - 20)
            self.setMinimumSize(min(1020, avail.width() - 40), min(700, avail.height() - 40))
            self.resize(width, height)
            self.move(
                avail.x() + max(0, (avail.width() - width) // 2),
                avail.y() + max(0, (avail.height() - height) // 2),
            )

    @staticmethod
    def _wrap_scrollable(tab: QWidget) -> None:
        """把标签页内容放入滚动区，避免小窗口下卡片被垂直压缩。"""
        content_layout = tab.layout()
        if content_layout is None:
            return
        content = QWidget(tab)
        content.setObjectName("scrollContent")
        MainWindow._make_transparent(content)
        content.setLayout(content_layout)
        scroll = QScrollArea(tab)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        MainWindow._make_transparent(scroll)
        scroll.viewport().setStyleSheet("background: transparent;")
        scroll.setWidget(content)
        wrapper = QVBoxLayout(tab)
        wrapper.setContentsMargins(0, 0, 0, 0)
        wrapper.addWidget(scroll)

    def _startup_detect(self) -> None:
        import os

        # 测试环境跳过整条启动链：它会跑本地检测 → 联网查 cloudflared 版本
        # → 连通性检测（失败还 exec() 模态框）。构造 MainWindow 的用例因此
        # 会卡死，实测整个 discover 从 30s 拖到超时。
        if os.environ.get("CFTUNFUN_NO_WARMUP"):
            self.bottom_panel.refresh_status()
            return

        def work(cancel):
            self.ctx.log_bus.info("启动检测 cloudflared 与参数能力 ...")
            # 只做本地检测，不查最新版本——网络查询会拖长全局锁占用时间
            return self.ctx.services.installer.detect(cancel)

        def ok(_status) -> None:
            self.bottom_panel.refresh_status()
            # 版本查询放到独立线程，不占全局操作锁
            QTimer.singleShot(200, self._query_cloudflared_version)
            # 本地检测完再测网络：两者都要用全局锁，串行避免互相挤掉。
            # 延迟 1.2s 而不是 0——构造 MainWindow 的测试会 processEvents()
            # 几轮，延迟太短会在测试里真的跑网络检测并 exec() 出模态框，
            # 整个测试进程卡死在 exec()（实测卡住的位置就在这里）。
            QTimer.singleShot(1200, self._startup_connectivity)

        self.controller.run(
            OpState.DETECTING,
            work,
            on_success=ok,
            on_error=lambda msg: (self.bottom_panel.refresh_status(), notify_error(self, "启动检测异常", msg)),
        )

    def _startup_connectivity(self) -> None:
        """启动连通性检测：确认本机能连上 Cloudflare。

        用户要求「打开软件需要先进行的，测试能否连接到 cloudflare 服务」。
        只在**失败时**弹窗——全通时静默写日志，不打扰用户；但失败必须
        明确告知，否则用户会以为隧道打不开是程序的问题。

        测试环境跳过：构造 MainWindow 的用例会触发 QTimer(0) → 这里真的
        跑网络检测并 exec() 一个模态框，整个测试进程就卡死在 exec() 上。
        """
        import os

        if os.environ.get("CFTUNFUN_NO_WARMUP"):
            return
        if not self.ctx.settings.get("check_connectivity_on_startup"):
            return

        def work(cancel):
            return self.ctx.services.connectivity.check(cancel=cancel)

        def ok(result) -> None:
            self.bottom_panel.refresh_status()
            if result.all_ok:
                notify_success(
                    self, "网络连通", f"可以连接 Cloudflare，{result.elapsed:.1f}s 内完成检测"
                )
                return
            self._show_connectivity_box(result)

        def err(msg: str) -> None:
            self.bottom_panel.refresh_status()
            notify_warning(self, "连通性检测异常", msg)

        self.controller.run(OpState.DETECTING, work, on_success=ok, on_error=err)

    def _show_connectivity_box(self, result) -> None:
        """失败/部分失败时把每一项结果摊开，告诉用户该修哪里。"""
        from .common import DANGER, SUCCESS, WARNING
        from .dialogs import connectivity_box

        retry = connectivity_box(self, result, DANGER, WARNING, SUCCESS)
        if retry:
            # 用户点「重新检测」：先清掉会话通道，重新探测才有意义
            from ..infra import net_probe

            net_probe.reset_session_route()
            QTimer.singleShot(100, self._startup_connectivity)

    def _query_cloudflared_version(self) -> None:
        """后台查询 cloudflared 最新版本（不占用全局操作锁）。"""
        query_latest_version_async(self, self.ctx, self.bottom_panel.refresh_status)

    def closeEvent(self, event) -> None:
        running = self.controller.is_busy() or self.ctx.quick_process is not None or self.ctx.named_process is not None
        if (
            not self._force_exit
            and self.ctx.settings.get("close_to_tray")
            and self.tray.tray.isVisible()
        ):
            # 最小化到托盘：隧道与后台任务继续运行
            event.ignore()
            self.hide()
            self.tray.notify(
                "CftunFun 已最小化到托盘",
                "隧道仍在后台运行；双击托盘图标或右键「显示主窗口」可唤起，托盘菜单「退出 CftunFun」才真正退出。",
            )
            return
        if not self._force_exit and running:
            box = MessageBox(
                "退出 CftunFun",
                "当前有后台任务或由本程序启动的隧道正在运行。\n关闭窗口将终止这些隧道与任务（系统服务承载的命名隧道不受影响）。",
                self,
            )
            box.yesButton.setText("退出并终止")
            box.cancelButton.setText("取消")
            fill_message_box(box, min_width=520)
            if not box.exec():
                event.ignore()
                return
        if running:
            self.ctx.log_bus.info("正在退出 CftunFun，清理本程序启动的隧道与后台任务 ...")
        self.ctx.shutdown()
        self.controller.shutdown()
        self.tray.stop()
        event.accept()

    def _quit_from_tray(self) -> None:
        """托盘菜单退出：跳过最小化分支，走完整清理后退出应用。"""
        self._force_exit = True
        self.close()
        from PySide6.QtWidgets import QApplication

        QApplication.quit()
