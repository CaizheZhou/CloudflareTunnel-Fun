# CftunFun · Cloudflare Tunnel 桌面工具

<div align="center">

<img src="assets/cftunfun_128.png" width="96" alt="CftunFun">

**把本机已运行的 HTTP 服务通过 Cloudflare Tunnel 暴露到公网**

<img src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux-0078D4?style=flat-square" alt="Platform">&nbsp;<img src="https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python">&nbsp;<img src="https://img.shields.io/badge/UI-PySide6%20%2B%20Fluent-0A84FF?style=flat-square" alt="UI">&nbsp;<img src="https://img.shields.io/badge/license-AGPL--3.0%20%2B%20Commercial-important?style=flat-square" alt="License">

</div>

无需账号的临时 `trycloudflare.com` 快速隧道，以及基于自有域名的命名隧道、代理 CNAME 与隧道管理。界面采用 **PySide6 6.12 + PySide6-Fluent-Widgets 1.11**（Windows 11 Fluent 风格、Mica 背景、深色主题），六个功能页 + 常驻底部状态与运行日志区。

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

## 下载

到 [Releases](https://github.com/CaizheZhou/CloudflareTunnel-Fun/releases/latest) 下载对应平台的文件：

| 平台 | 文件 |
| --- | --- |
| Windows 64 位（绝大多数电脑） | `cftunfun-windows-x64.exe` |
| Windows on ARM（骁龙笔记本） | `cftunfun-windows-arm64.exe` |
| Linux x86_64 | `cftunfun-linux-x64` |
| Linux ARM64 | `cftunfun-linux-arm64` |

Windows 单文件版双击即用，无需安装。每个文件旁边都有同名 `.sha256` 校验文件。

> **关于 32 位 Windows**：不在支持范围。PySide6 官方不提供 `win32` 轮子，且 Windows 11 已不支持 32 位系统。
> 32 位 Windows 10 用户可使用 x64 包（通过 WOW64 运行）。

> **国内网络**：GitHub 直连可能失败或很慢，可在链接前加加速前缀，例如
> `https://gh-proxy.com/https://github.com/CaizheZhou/CloudflareTunnel-Fun/releases/download/v1.4.0/cftunfun-windows-x64.exe`

## 从源码运行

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

### 遇到 429 怎么办

`quick tunnel provisioning failed with status 429` 是 **Cloudflare 对无账号快速隧道的频率限制**，与本地端口无关。
等几分钟到一小时再试，或改用**命名隧道**——登录 Cloudflare 后创建的隧道不受此限制，且长期稳定。

程序会按 cloudflared 的实际输出识别 9 类失败原因（限流 / 服务端故障 / 超时 / TLS / 源站拒绝 / 授权失效 /
端口占用 / 权限不足等），给出针对性建议，不再把所有失败都归因于「端口没监听」。

### 附加实用功能

- 底部状态条：检测到 cloudflared 后自动查询官方最新版本，按状态切换按钮 —— 未安装为「一键安装」，有新版为「一键更新网关」，已是最新则禁用；可一键折叠日志到两行。
- 底部日志：按级别筛选、关键字搜索、一键导出已脱敏日志、清空、查看 cloudflared 参数能力探测详情。
- 快速隧道：启动命令实时预览、端口监听检测、启动后自动复制地址开关、地址一键在浏览器打开、本次会话地址历史（退出清空）。
- 本地测试服务：手头没有 HTTP 服务时，一键在本机启动演示页面（仅监听 `127.0.0.1`，纯标准库零依赖），点「填入本地端口」即可直接接上快速隧道。页面显示请求时间、路径、Host 请求头、客户端地址和一条会话校验码，用于确认公网访问到的确实是本机这一份服务；卡片下方实时显示最近访问记录。
- 命名隧道：创建前只读预览将生成的 ingress 规则、代理 CNAME 目标与运行方式；不提供在线编辑配置文件。
- 账号与凭据：cert.pem / 配置文件只读信息、打开本地配置目录、Token 轮换提示。「创建 Token」按钮直达 Cloudflare 后台并列出本程序需要的三项权限与勾选步骤；「检测权限」对 Zone:Read / DNS:Edit / Cloudflare Tunnel:Edit 逐项实测，缺哪项直接点名（Cloudflare 不允许普通 Token 读取自身权限声明，只能按端点实测，探测均为只读请求）。
- 隧道管理：本机隧道可直接**启动 / 停止 / 编辑**——选中本地记录后一键在 GUI 内运行（切换隧道会自动停掉上一条，避免共用 config.yml 冲突），编辑域名与本地端口会同步重写 `config.yml`（隧道在跑时提示需重启生效）；列表显示运行状态；另有域名解析检测（判断是否已指向 Cloudflare 网段）、本地记录一键导出 CSV。
- 设置：外观主题、关闭最小化到托盘、开机自启动、快速隧道默认端口、打开配置目录。
- 运行日志落盘：默认开启，写入 `~/.cftunfun/logs`。当天为 `cftunfun-YYYY-MM-DD.log`，过期后按天压成同名 `.gz`，默认只保留近 3 天（1–30 天可调），更早的自动清理。内容与底部日志一致且已脱敏（不含 Token 或凭据），出问题时把对应那天的 `.gz` 发出来即可。设置页可开关、改保留天数、立即归档今天、打开日志目录。
- 软件更新：入口在**关于页**；从 GitHub Release 检查新版本，国内自动选最快的加速镜像，下载后强制校验 SHA256。
- 单实例：**跨版本生效**（自动检查 v1.1.x / v1.2~v1.3 / v1.4+ 用过的全部锁路径与套接字名）。重复启动时弹出确认框，显示已运行实例的**实例名、PID、程序路径与版本**，可选择「重启当前实例」（接管）或「退出」（唤起已有窗口）。
- 多主题：跟随系统 / 明亮 / 暗黑，默认跟随系统。
- 快速隧道记忆上次使用的端口与 Host 头，下次打开自动回填（可在设置页关闭）。
- 开机自启动与「开机自启动后自动最小化到托盘」为两个独立开关（后者默认开启）。
- 关于页含打赏入口：收款码与打赏名单均从仓库 [`donate/`](donate/) 目录拉取，改文件即可更新名单。

## 自动更新

程序启动时（可在设置页关闭）通过 GitHub Release 检查新版本，也可在「设置 → 软件更新」手动检查。

**网络通道选择**：并发探测「GitHub 直连」与各加速镜像的延迟，自动选最快的一条：

| 情况 | 选择 |
| --- | --- |
| 直连可用且延迟 ≤ 2.5s | 直连 |
| 直连失败（TLS/超时）或延迟 > 2.5s | 延迟最低的可用镜像 |
| 所有镜像不可用但直连只是慢 | 回退直连 |
| 全部不可用 | 明确报错，不假装成功 |

镜像候选（均做前缀拼接）：

- `https://gh-proxy.com/`
- `https://v4.gh-proxy.com/`

镜像只对 `github.com` / `api.github.com` 域名做前缀拼接，其他域名绝不经过第三方。

**完整性校验（强制，不可跳过）**：

1. Release 附带 `latest.json` 清单（CI 自动生成），含版本、文件大小、SHA256；
2. 版本来源先用 GitHub API 取准确 tag，再按 tag 的精确地址取清单 —— 因为
   `/releases/latest/download/` 是 CDN 缓存路径，新版本发布后短时间仍可能返回上一版清单；
3. 清单版本与 API tag 不一致即判定清单不可信，回退 API 的 `digest` 字段；
4. 按当前平台选择对应资产（Windows / Linux、x64 / arm64）；
5. 下载过程实时计算 SHA256，同时校验字节数；
6. **任一不符即删除临时文件并拒绝安装**，报「安全校验失败」；
7. 若所有来源都没有可信 SHA256，直接拒绝自动更新，提示手动下载并核对 `.sha256`。

**安装方式**：已打包 EXE 会把新版本写为同目录的 `.new` 文件，退出后由批处理替换并重启；源码运行模式只提示到发布页下载。

## 目录结构

```text
main.py                     # 启动入口（单实例锁 + 冲突弹窗 + 本地套接字唤起）
cftunfun/
├── core/                   # 零 UI 依赖：模型、校验、脱敏、原子配置、LogBus、路径、
│                           #   端口探测、版本比较、失败诊断、平台识别、主题
├── infra/                  # ProcessRunner、cloudflared CLI、Cloudflare REST API、
│                           #   更新客户端、网络探测、打赏数据
├── services/               # 检测安装、授权、快速隧道、命名隧道、隧道管理、程序更新
└── ui/                     # Fluent 主窗口、任务控制器、底部状态/日志、六个页面
scripts/render_release_body.py  # 从提交历史生成 Release 说明
donate/                     # 收款码与打赏名单（改这里即更新名单）
tests/                      # 核心逻辑单测（unittest）
docs/screenshots/           # 界面截图
.github/workflows/          # CI 与多平台发布流水线
```

## 配置与凭据

- `~/.cftunfun/config.json`：API Token 与 `tunnels` 元数据数组（按清单保持明文，权限收紧为 POSIX `0600` / Windows 当前用户 ACL；Token 绝不写入日志或回显，建议每 90 天轮换）。
- `~/.cftunfun/settings.json`：桌面偏好（主题、托盘、开机自启动、默认端口、上次使用的端口）。
- `~/.cftunfun/app-<用户>.lock`：单实例锁（固定路径；PyInstaller 单文件 EXE 会改写 TMP，故不使用临时目录）。
- `~/.cftunfun/donate/`：打赏名单与收款码的本地缓存。
- `~/.cloudflared/cert.pem`、`~/.cloudflared/<UUID>.json`：由 cloudflared CLI 生成，禁止入库与打印。
- `~/.cloudflared/config.yml`：本工具生成，写入前自动备份已有文件。
- 运行日志最多保留 3000 行，统一经 `SecretMasker` 脱敏。

## 安全与边界

- 所有子进程使用参数数组 + `shell=False`，输入全部白名单校验；HTTPS 请求默认校验证书。
- 程序不启动本地服务、不做后台自动重连、系统服务承载的命名隧道不受 GUI 关闭影响。
- 快速隧道地址每次启动变化，停止或关闭程序即失效。
- 自动更新与打赏数据下载均强制校验 SHA256，校验失败即拒绝。

## 测试

```bash
python -m unittest discover -s tests -v
```

## 作者与版权

作者：**ZCZ.Fine**　|　Copyright © 2026 ZCZ.Fine.

程序内「关于」页面与 EXE 文件属性均标注作者与版权。

## 打赏

如果这个工具帮你省了时间，欢迎请作者喝杯咖啡 —— 完全自愿，不提供任何功能解锁。
收款码与打赏名单见 [`donate/`](donate/)，名单改文件即可更新，无需发版。

## 许可证

本项目采用**双许可**：

- **开源使用**：[GNU Affero General Public License v3.0](https://www.gnu.org/licenses/agpl-3.0.html)（AGPL-3.0）。
  可自由使用、修改、分发，但**任何修改后分发或通过网络提供服务的行为都必须公开完整源代码**。
- **商业授权**：如需闭源集成、SaaS 商用或免除 AGPL 开源义务，须取得著作权人的书面商业授权。

条款见 [LICENSE](LICENSE)（AGPL-3.0 全文 + 双许可说明），或在线查看 [AGPL-3.0 全文](https://www.gnu.org/licenses/agpl-3.0.html)。

商业授权咨询：<https://github.com/CaizheZhou/CloudflareTunnel-Fun/issues>（请注明「商业授权申请」）。
