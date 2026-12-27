# CftunFun · Cloudflare Tunnel 桌面工具

把本机已运行的 HTTP 服务通过 Cloudflare Tunnel 暴露到公网：无需账号的临时 `trycloudflare.com` 快速隧道，以及基于自有域名的命名隧道、代理 CNAME 与隧道管理。

界面采用 **PySide6 6.12 + PySide6-Fluent-Widgets 1.11**（Windows 11 Fluent 风格、Mica 背景、深色主题），六个功能页 + 常驻底部状态与运行日志区。

![快速隧道](docs/screenshots/01-quick-tunnel.png)

<details>
<summary><b>更多界面截图</b></summary>

| 命名隧道与域名绑定 | 账号与凭据 |
| --- | --- |
| ![命名隧道](docs/screenshots/02-named-tunnel.png) | ![账号](docs/screenshots/03-account.png) |

| 隧道管理 | 设置 |
| --- | --- |
| ![隧道管理](docs/screenshots/04-manager.png) | ![设置](docs/screenshots/05-settings.png) |

![关于](docs/screenshots/06-about.png)

</details>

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

- 底部状态条：检测到 cloudflared 后自动查询官方最新版本，按状态切换按钮 —— 未安装为「一键安装」，有新版为「一键更新网关」，已是最新则禁用；可一键折叠日志到两行。
- 底部日志：按级别筛选、关键字搜索、一键导出已脱敏日志、清空、查看 cloudflared 参数能力探测详情。
- 快速隧道：启动命令实时预览、端口监听检测、启动后自动复制地址开关、地址一键在浏览器打开、本次会话地址历史（退出清空）。
- 命名隧道：创建前只读预览将生成的 ingress 规则、代理 CNAME 目标与运行方式；不提供在线编辑配置文件。
- 账号与凭据：cert.pem / 配置文件只读信息、打开本地配置目录、Token 轮换提示。
- 隧道管理：域名解析检测（判断是否已指向 Cloudflare 网段）、本地记录一键导出 CSV。
- 设置：关闭最小化到托盘、开机自启动（开启时自动同步开启托盘驻留）、快速隧道默认端口、打开配置目录。
- 软件更新：从 GitHub Release 检查新版本，国内自动走加速镜像，下载后强制校验 SHA256。
- 单实例：重复启动时弹出确认框，显示已运行实例的**实例名与 PID**，可选择「重启当前实例」（接管）、「退出」（唤起已有窗口）或「保留两者」。
- 多主题：跟随系统 / 明亮 / 暗黑，默认跟随系统。
- 快速隧道记忆上次使用的端口与 Host 头，下次打开自动回填。
- 开机自启动与「自动最小化到托盘」为两个独立开关（后者默认开启）。
- 关于页含打赏入口：收款码与打赏名单均从仓库 `donate/` 目录拉取，改文件即可更新名单。

## 自动更新

程序启动时（可在设置页关闭）通过 GitHub Release 检查新版本，也可在「设置 → 软件更新」手动检查。

**网络通道选择**：并发探测「GitHub 直连」与「加速镜像 gh-proxy.com」的延迟：

| 情况 | 选择 |
| --- | --- |
| 直连可用且延迟 ≤ 2.5s | 直连 |
| 直连失败（TLS/超时）或延迟 > 2.5s | 加速镜像 `https://gh-proxy.com/` |
| 镜像不可用但直连只是慢 | 回退直连 |
| 两者都不可用 | 明确报错，不假装成功 |

镜像只对 `github.com` / `api.github.com` 域名做前缀拼接，其他域名绝不经过第三方。

**完整性校验（强制，不可跳过）**：

1. Release 附带 `latest.json` 清单（CI 自动生成），含版本、文件大小、SHA256；
2. 版本来源先用 GitHub API 取准确 tag，再按 tag 的精确地址取清单 —— 因为
   `/releases/latest/download/` 是 CDN 缓存路径，新版本发布后短时间仍可能返回上一版清单；
3. 清单版本与 API tag 不一致即判定清单不可信，回退 API 的 `digest` 字段；
4. 下载过程实时计算 SHA256，同时校验字节数；
5. **任一不符即删除临时文件并拒绝安装**，报「安全校验失败」；
6. 若所有来源都没有可信 SHA256，直接拒绝自动更新，提示手动下载并核对 `.sha256`。

**安装方式**：已打包 EXE 会把新版本写为 `cftunfun.exe.new`，退出后由批处理替换并重启；源码运行模式只提示到发布页下载。

## 目录结构

```text
main.py                     # 启动入口（单实例锁 + 本地套接字唤起）
cftunfun/
├── core/                   # 零 UI 依赖：模型、校验、脱敏、原子配置、LogBus、路径、端口探测、版本比较
├── infra/                  # ProcessRunner、cloudflared CLI、Cloudflare REST API、更新客户端、网络探测
├── services/               # 检测安装、授权、快速隧道、命名隧道、隧道管理、程序更新
└── ui/                     # Fluent 主窗口、任务控制器、底部状态/日志、六个页面
tests/test_cftunfun.py      # 核心逻辑单测（unittest）
```

## 配置与凭据

- `~/.cftunfun/config.json`：API Token 与 `tunnels` 元数据数组（按清单保持明文，权限收紧为 POSIX `0600` / Windows 当前用户 ACL；Token 绝不写入日志或回显，建议每 90 天轮换）。
- `~/.cftunfun/settings.json`：桌面偏好（托盘、开机自启动、默认端口）。
- `~/.cftunfun/app-<用户>.lock`：单实例锁（固定路径；PyInstaller 单文件 EXE 会改写 TMP，故不使用临时目录）。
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

作者：**ZCZ.Fine**　|　Copyright © 2026 ZCZ.Fine.

程序内「关于」页面与 EXE 文件属性均标注作者与版权。

## 许可证

本项目采用**双许可**：

- **开源使用**：[GNU Affero General Public License v3.0](https://www.gnu.org/licenses/agpl-3.0.html)（AGPL-3.0）。
  可自由使用、修改、分发，但**任何修改后分发或通过网络提供服务的行为都必须公开完整源代码**。
- **商业授权**：如需闭源集成、SaaS 商用或免除 AGPL 开源义务，须取得著作权人的书面商业授权。

条款见 [LICENSE](LICENSE)（AGPL-3.0 全文 + 双许可说明），或在线查看 [AGPL-3.0 全文](https://www.gnu.org/licenses/agpl-3.0.html)。

商业授权咨询：<https://github.com/CaizheZhou/CloudflareTunnel-Fun/issues>（请注明「商业授权申请」）。
