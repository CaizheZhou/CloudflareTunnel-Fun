"""连通性检测结果对话框。

每项一行：状态图标 + 名称 + 说明。失败项高亮，并在底部给可执行的处置建议
——用户要的是「怎么修好」，不是「检测失败」。
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, CaptionLabel, MessageBox, StrongBodyLabel

from .common import fill_message_box

# 每项的处置建议：按 key 给，缺失则用通用文案
_ADVICE = {
    "dns": "检查网络连接的 DNS 设置，或把 DNS 改成 1.1.1.1 / 223.5.5.5 后重试。",
    "api": "尝试关闭代理或切换网络。公司网络常在防火墙处拦截 Cloudflare。",
    "edge": "隧道流量走 443 端口。请确认防火墙/安全软件未拦截，或换用其它网络。",
    "github": "更新与 cloudflared 下载会受影响。可在设置中稍后重试，不影响已有隧道运行。",
}

_STATUS_TEXT = {"ok": "正常", "warn": "较慢", "fail": "失败"}


def build_connectivity_box(parent, result, danger: str, warning: str, success: str):
    """构建连通性结果对话框（不显示），便于测试与离屏渲染。

    返回 (box, container)；显示由调用方决定。
    """
    box = MessageBox("网络连通性检测", "", parent.window() if parent is not None else None)
    box.yesButton.setText("知道了")
    box.cancelButton.setText("重新检测")
    box.cancelButton.show()

    container = QWidget(box.widget)
    layout = QVBoxLayout(container)
    layout.setContentsMargins(0, 4, 0, 4)
    layout.setSpacing(10)

    colors = {"ok": success, "warn": warning, "fail": danger}
    headline = BodyLabel(result.summary(), container)
    headline.setWordWrap(True)
    headline.setStyleSheet(
        f"color: {danger if result.any_fail else warning}; font-weight: 600;"
    )
    layout.addWidget(headline)

    grid = QGridLayout()
    grid.setHorizontalSpacing(14)
    grid.setVerticalSpacing(8)
    for row, item in enumerate(result.items):
        icon = CaptionLabel("●", container)
        icon.setStyleSheet(f"color: {colors.get(item.status, warning)};")
        icon.setAlignment(Qt.AlignmentFlag.AlignTop)
        grid.addWidget(icon, row, 0)

        name = StrongBodyLabel(item.label, container)
        name.setFixedWidth(112)
        grid.addWidget(name, row, 1)

        detail = CaptionLabel(f"{_STATUS_TEXT.get(item.status, item.status)} · {item.detail}", container)
        detail.setWordWrap(True)
        detail.setStyleSheet(f"color: {colors.get(item.status, warning)};")
        grid.addWidget(detail, row, 2)
    grid.setColumnStretch(2, 1)
    layout.addLayout(grid)

    if result.any_fail:
        tips = [f"· {i.label}：{_ADVICE.get(i.key, '请检查网络后重试。')}" for i in result.failed]
        advice = CaptionLabel("\n".join(tips), container)
        advice.setWordWrap(True)
        layout.addWidget(advice)

    footer = CaptionLabel(
        f"检测耗时 {result.elapsed:.1f}s。可在「设置」中关闭启动时检测。", container
    )
    footer.setWordWrap(True)
    layout.addWidget(footer)

    fill_message_box(box, container, min_width=620)
    return box, container


def connectivity_box(parent, result, danger: str, warning: str, success: str) -> bool:
    """显示连通性结果对话框；返回 True 表示用户点了「重新检测」。

    danger / warning / success 由调用方传入，保持与主题色一致
    （这些常量在 common 里随主题变化，避免这里硬编码色值）。
    """
    box, _container = build_connectivity_box(parent, result, danger, warning, success)
    # MessageBox.exec() 返回 bool：True=yesButton（知道了），False=cancelButton
    # （重新检测）。这里返回 True 表示需要重跑一次检测。
    accepted = box.exec()
    return not accepted
