# ADR-0006 本实现采用 Python + PySide6 6.12 + Fluent Widgets

- **状态**：接受（按本次交付指令覆盖文档 TS-01 / ADR-0005 的 .NET 8 + Avalonia 栈绑定）
- **背景**：`cftun-完整文档.md` 的功能口径、验收标准、CR-01/CR-02/CR-03 与配置/命令/API 契约均为权威；本次交付明确要求用 Python 最新 UI 组件实现，工作区目录为 `CloudflareTunnelTool-PySide6`。
- **备选方案**：① 按文档 TS-01 使用 .NET 8 + Avalonia（与用户明确要求不符）；② Python + PyQt5（旧栈，Windows Qt 插件冲突与陈旧控件）；③ Python + PySide6 6.12 + PySide6-Fluent-Widgets 1.11（选定）。
- **决策**：GUI 采用 PySide6 6.12.1 + PySide6-Fluent-Widgets 1.11.3（FluentWindow、Mica、深色主题、圆角卡片、侧边导航、InfoBar、MessageBox），HTTP 采用 requests（强制 HTTPS 与默认证书校验），子进程采用 `subprocess.Popen` 参数数组 + `shell=False`，后台任务采用 QThread + `threading.Event` 取消 + 单一操作锁。功能、界面分区、配置布局、命令参数、能力探测与 DNS 精确清理边界完全保持文档口径不变。
- **后果**：正面——满足用户指定的 Python 最新 UI 栈，Win11 原生观感，无 Qt 插件隔离问题，Core 层零 UI 依赖可独立单测；负面——与文档 TS-01 的技术栈措辞不同，分发入口由 `dotnet publish` 改为 `pyinstaller`，已在 README 与本 ADR 记录。
