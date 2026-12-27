# CftunFun · Cloudflare Tunnel 桌面工具

把本机已运行的 HTTP 服务通过 Cloudflare Tunnel 暴露到公网：无需账号的临时 `trycloudflare.com` 快速隧道，以及基于自有域名的命名隧道、代理 CNAME 与隧道管理。

界面采用 **PySide6 6.12 + PySide6-Fluent-Widgets 1.11**（Windows 11 Fluent 风格、Mica 背景、深色主题），四个功能页 + 常驻底部状态与运行日志区。

## 快速开始

```bash
pip install -r requirements.txt
python main.py
```

Windows 可直接双击 `run_gui.bat`；双击 `build_exe.bat` 可重新打包单文件 EXE（含应用图标与版本版权信息）：

```bash
pip install pyinstaller
pyinstaller --noconfirm --clean --onefile --windowed --name cftunfun --icon assets/cftunfun.ico --version-file version_info.txt --collect-all qfluentwidgets main.py
```

成品位于 `dist/cftunfun.exe`。图标源文件为 `assets/cftunfun.svg`，可用 `assets/build_icon.py` 重新生成多尺寸 PNG 与 ICO。

## 前置条件

| 编号 | 条件 |
| --- | --- |
| P-01 | 目标端口已有本地 HTTP 服务监听（程序**不会**替你启动本地服务） |
| P-02 | 命名隧道需 `cloudflared tunnel login` 生成 `~/.cloudflared/cert.pem` |
| P-03 | 命名隧道需具备 `Zone:Read`、`DNS:Edit`、`Cloudflare Tunnel:Edit` 权限的 API Token |
| P-04 | 完整域名已托管在 Cloudflare（存在对应 Zone） |
| P-05 | 一键安装依赖 winget / Homebrew / 网络可用 |
| P-06 | 快速隧道不需要账号、Token 或自有域名 |

## 基本用法

1. **快速隧道**：底部确认 cloudflared 状态 → 填端口（默认 `8088`）与可选 Host 请求头 → 点「启动」→ 复制临时 `trycloudflare.com` 地址 → 用完点「停止」。默认启用 `--edge-ip-version 4 --protocol http2`，能力探测不通过时明确报错中止，不静默降级。
2. **账号与凭据**：触发 `cloudflared tunnel login` 完成浏览器授权；保存 API Token（仅显示「已配置」，不回显明文）。
3. **命名隧道与域名绑定**：填隧道名、完整域名、本地端口，按需勾选系统服务 → 一键完成创建隧道、解析 UUID、生成 `~/.cloudflared/config.yml`（含 `http_status:404` 兜底）、识别 Zone、创建代理 CNAME、保存本地元数据，并按选项启动。
4. **隧道管理**：刷新 `cloudflared tunnel list` 并对照本地记录；点选记录可查看 Zone ID、CNAME 目标等元数据并一键复制；按名称删除前弹确认框。对本工具记录的隧道严格按「精确匹配 `<UUID>.cfargotunnel.com` 的 CNAME → 删除隧道 → 移除本地元数据」执行，绝不按域名误删；非本工具记录的隧道仍尝试删除，但明确提示需手工检查 DNS。

### 附加实用功能

- 底部日志：按级别筛选、关键字搜索、一键导出已脱敏日志、清空、查看 cloudflared 参数能力探测详情。
- 快速隧道：启动命令实时预览、启动后自动复制地址开关、本次会话地址历史（退出清空）。
- 命名隧道：创建前只读预览将生成的 ingress 规则、代理 CNAME 目标与运行方式；不提供在线编辑配置文件。
- 账号与凭据：cert.pem / 配置文件只读信息、打开本地配置目录、Token 轮换提示。

## 目录结构

```text
main.py                     # 启动入口
cftunfun/
├── core/                   # 零 UI 依赖：模型、校验、脱敏、原子配置、LogBus、路径
├── infra/                  # ProcessRunner、cloudflared CLI、Cloudflare REST API
├── services/               # 检测安装、授权、快速隧道、命名隧道、隧道管理
└── ui/                     # Fluent 主窗口、任务控制器、底部状态/日志、四个标签页
tests/test_cftunfun.py         # 核心逻辑单测（unittest）
```

## 配置与凭据

- `~/.cftunfun/config.json`：API Token 与 `tunnels` 元数据数组（按清单保持明文，权限收紧为 POSIX `0600` / Windows 当前用户 ACL；Token 绝不写入日志或回显，建议每 90 天轮换）。
- `~/.cloudflared/cert.pem`、`~/.cloudflared/<UUID>.json`：由 cloudflared CLI 生成，禁止入库与打印。
- `~/.cloudflared/config.yml`：本工具生成，写入前自动备份已有文件。
- 运行日志最多保留 3000 行，统一经 `SecretMasker` 脱敏。

## 安全与边界

- 所有子进程使用参数数组 + `shell=False`，输入全部白名单校验；HTTPS 请求默认校验证书。
- 程序不启动本地服务、不做后台自动重连、系统服务承载的命名隧道不受 GUI 关闭影响。
- 快速隧道地址每次启动变化，停止或关闭程序即失效。

## 测试

```bash
python -m unittest discover -s tests -v
```

## 作者与版权

作者：**ZCZ.Fine**　|　Copyright © 2026 ZCZ.Fine. All rights reserved.

程序内「关于」入口（底部状态区右侧 ⓘ 按钮）与 EXE 文件属性均标注作者与版权。

## 许可证

版权归 ZCZ.Fine 所有；未选定开源许可证前不授权第三方分发或修改。
