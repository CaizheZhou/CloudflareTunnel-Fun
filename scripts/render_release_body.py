#!/usr/bin/env python3
"""生成 GitHub Release 的 body（Markdown）。

在 CI 中由 release.yml 调用；也可本地预览：

    python scripts/render_release_body.py --tag v1.4.0 --out release_body.md
    python scripts/render_release_body.py --tag v1.4.0 --preview   # 只打印到 stdout

输入：
  * tag（决定版本号、下载链接、比较范围）
  * git 提交历史（自动按 feat / fix / perf / docs / refactor / test / ci 分类）
  * latest.json（若存在，用于展示 SHA256 前 16 位）

输出：Markdown 文本，供 softprops/action-gh-release 的 body_path 使用。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = "CaizheZhou/CloudflareTunnel-Fun"

# 发布资产与展示名；第三项标记该平台是否为默认下载目标
PLATFORM_ROWS: list[tuple[str, str, bool]] = [
    ("cftunfun-windows-x64.exe", "Windows 64 位（绝大多数电脑）", True),
    ("cftunfun-windows-arm64.exe", "Windows on ARM（骁龙笔记本）", False),
    ("cftunfun-linux-x64", "Linux x86_64", False),
    ("cftunfun-linux-arm64", "Linux ARM64", False),
]

# 提交标题 → 分类。按顺序匹配，先命中者生效。
CATEGORIES: list[tuple[str, str, str]] = [
    ("feat", "✨ 新功能", "新功能"),
    ("fix", "🐛 修复", "问题修复"),
    ("perf", "⚡ 性能", "性能优化"),
    ("refactor", "♻️ 重构", "代码重构"),
    ("docs", "📝 文档", "文档更新"),
    ("test", "✅ 测试", "测试"),
    ("ci", "🔧 构建", "构建与 CI"),
]

_CONVENTIONAL = re.compile(
    r"^(?P<type>[a-zA-Z]+)(?:\((?P<scope>[^)]*)\))?(?P<breaking>!)?:\s*(?P<subject>.+)$"
)
# 版本号前缀（如 "feat(v1.3.0): xxx"）在展示时剥掉，避免 changelog 里满是版本号
_VERSION_PREFIX = re.compile(r"^v?\d+\.\d+(?:\.\d+)*\s*[:：]\s*")


def git(*args: str, cwd: Path | None = None) -> str:
    result = subprocess.run(
        ["git", *args], capture_output=True, text=True, cwd=str(cwd) if cwd else None
    )
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 失败：{result.stderr.strip()}")
    return result.stdout.strip()


def previous_tag(tag: str, cwd: Path | None = None) -> str:
    """找到该 tag 之前最近的 tag；没有则返回空串（首次发布）。"""
    try:
        out = git("tag", "--sort=-v:refname", cwd=cwd)
    except RuntimeError:
        return ""
    tags = [t for t in out.splitlines() if t and t != tag]
    try:
        # 只取比当前 tag 更早的（按提交先后，而不是版本号排序）
        current_ts = git("log", "-1", "--format=%ct", tag, cwd=cwd)
        for candidate in tags:
            try:
                ts = git("log", "-1", "--format=%ct", candidate, cwd=cwd)
            except RuntimeError:
                continue
            if int(ts) < int(current_ts):
                return candidate
    except (RuntimeError, ValueError):
        pass
    return ""


def collect_commits(tag: str, since: str, cwd: Path | None = None) -> list[str]:
    rng = f"{since}..{tag}" if since else tag
    try:
        out = git("log", rng, "--pretty=%s", "--no-merges", cwd=cwd)
    except RuntimeError:
        return []
    return [line for line in out.splitlines() if line.strip()]


def clean_subject(subject: str) -> str:
    return _VERSION_PREFIX.sub("", subject).strip()


def classify(commits: list[str]) -> dict[str, list[str]]:
    """按 conventional commits 分类；未命中的归入「其他」。"""
    buckets: dict[str, list[str]] = {label: [] for _, label, _ in CATEGORIES}
    buckets["其他改进"] = []
    for raw in commits:
        match = _CONVENTIONAL.match(raw)
        if not match:
            buckets["其他改进"].append(clean_subject(raw))
            continue
        ctype = match.group("type").lower()
        subject = clean_subject(match.group("subject"))
        for key, label, _icon in CATEGORIES:
            if ctype == key:
                buckets[label].append(subject)
                break
        else:
            buckets["其他改进"].append(subject)
    return {k: v for k, v in buckets.items() if v}


def load_manifest(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def fetch_release_assets(tag: str) -> dict[str, dict]:
    """从 GitHub API 取该 tag 的真实资产列表（名称 → size/sha256）。

    用于回填旧版本的 SHA256 与文件大小，避免正文出现「—」或列出不存在的文件。
    失败返回空字典（正文降级但不报错）。
    """
    import urllib.error
    import urllib.request

    url = f"https://api.github.com/repos/{REPO}/releases/tags/{tag}"
    data = None
    for target in (url, "https://gh-proxy.com/" + url, "https://v4.gh-proxy.com/" + url):
        request = urllib.request.Request(target, headers={"Accept": "application/vnd.github+json"})
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                data = json.loads(response.read().decode("utf-8"))
            break
        except (urllib.error.URLError, ValueError, OSError):
            continue
    if not isinstance(data, dict):
        return {}
    assets: dict[str, dict] = {}
    for item in data.get("assets", []):
        if not isinstance(item, dict) or not item.get("name"):
            continue
        digest = str(item.get("digest", "") or "")
        assets[item["name"]] = {
            "size": item.get("size", 0),
            "sha256": digest.split(":", 1)[1].lower() if digest.startswith("sha256:") else "",
        }
    return assets


def _platform_badge(published: set[str]) -> str:
    """按实际发布的平台生成徽章文案，避免只发 Windows 时还写「Windows | Linux」。

    shields.io 的路径里空格与竖线要转义：`%20` 与 `%7C`。
    """
    has_win = any(a.startswith("cftunfun-windows-") for a in published)
    has_linux = any(a.startswith("cftunfun-linux-") for a in published)
    if has_win and has_linux:
        return "Windows%20%7C%20Linux"
    if has_win:
        return "Windows"
    if has_linux:
        return "Linux"
    return "Windows%20%7C%20Linux"


def _platform_subtitle(published: set[str]) -> str:
    """副标题里的平台列表同样跟着实际资产走。"""
    has_win = any(a.startswith("cftunfun-windows-") for a in published)
    has_linux = any(a.startswith("cftunfun-linux-") for a in published)
    if has_win and has_linux:
        return "Windows / Linux"
    if has_win:
        return "Windows"
    if has_linux:
        return "Linux"
    return "Windows / Linux"


def render(tag: str, cwd: Path | None = None, manifest_path: Path | None = None) -> str:
    version = tag.lstrip("v")
    since = previous_tag(tag, cwd=cwd)
    commits = collect_commits(tag, since, cwd=cwd)
    buckets = classify(commits)
    manifest = load_manifest(manifest_path) if manifest_path else None

    # 资产信息：优先 latest.json（本地 CI 场景），缺失则查 API（回填旧版本）
    exe = (manifest or {}).get("assets", {}).get("cftunfun.exe", {})
    sha256 = str(exe.get("sha256", ""))
    size = exe.get("size", 0)
    published_assets: set[str] = set((manifest or {}).get("assets", {}).keys())
    if not sha256 or not size or not published_assets:
        live = fetch_release_assets(tag)
        if live:
            published_assets = set(live.keys())
            if not sha256:
                sha256 = str(live.get("cftunfun.exe", {}).get("sha256", ""))
            if not size:
                size = live.get("cftunfun.exe", {}).get("size", 0)
    if not published_assets:
        # 拿不到真实列表时，保守列出前两个（v1.3.0 起必有）
        published_assets = {"cftunfun.exe", "cftunfun.exe.sha256"}
    size_mb = f"{size / 1048576:.1f} MB" if isinstance(size, int) and size else "—"
    # 正文里提到「下载哪个文件」时必须用真实资产名：多平台发布后主资产是
    # cftunfun-windows-x64.exe，写死 cftunfun.exe 会指向一个 404 链接。
    primary_asset = str((manifest or {}).get("default") or "")
    if not primary_asset or primary_asset not in published_assets:
        primary_asset = next(
            (a for a, _label, primary in PLATFORM_ROWS if primary and a in published_assets),
            "cftunfun.exe",
        )

    dl = f"https://github.com/{REPO}/releases/download/{tag}"
    lines: list[str] = []

    # ---- 头部：一句话定位 + 徽章 ----
    lines += [
        '<div align="center">',
        "",
        f'<img src="https://raw.githubusercontent.com/{REPO}/{tag}/assets/cftunfun_128.png" width="96" alt="CftunFun">',
        "",
        f"# CftunFun {version}",
        "",
        "把本机已运行的 HTTP 服务通过 Cloudflare Tunnel 暴露到公网",
        "",
        # 徽标必须写在同一行，否则 Markdown 会渲染成多行
        (
            f'<img src="https://img.shields.io/badge/platform-{_platform_badge(published_assets)}-0078D4?style=flat-square" alt="Platform">'
            '&nbsp;'
            '<img src="https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python">'
            '&nbsp;'
            '<img src="https://img.shields.io/badge/UI-PySide6%20%2B%20Fluent-0A84FF?style=flat-square" alt="UI">'
            '&nbsp;'
            '<img src="https://img.shields.io/badge/license-AGPL--3.0%20%2B%20Commercial-important?style=flat-square" alt="License">'
        ),
        "",
        f"<sub>{_platform_subtitle(published_assets)} · Python 3.12 · PySide6 + Fluent Widgets · AGPL-3.0 + 商业授权</sub>",
        "",
        "</div>",
        "",
    ]

    # ---- 下载区（最重要的信息放最前）----
    platform_rows = PLATFORM_ROWS
    rows = [
        "## 📦 下载",
        "",
        "| 平台 | 文件 |",
        "| --- | --- |",
    ]
    for asset, label, primary in platform_rows:
        if asset not in published_assets:
            continue
        name = f"**{asset}**" if primary else asset
        rows.append(f"| {label} | [{name}]({dl}/{asset}) |")
    if not any(a in published_assets for a, _, _ in platform_rows):
        # 旧版本只有单一资产
        rows.append(
            f"| Windows 单文件版 | **[cftunfun.exe]({dl}/cftunfun.exe)**（{size_mb}） |"
        )
    # 只列出该版本真实发布的附件，避免给出 404 链接
    rows.append("")
    rows.append(
        "> [!NOTE]"
    )
    rows.append(
        "> 32 位 Windows 系统不在支持范围（PySide6 不提供 win32 轮子）；"
        "Windows 11 已不支持 32 位系统。每个文件旁边都有同名 `.sha256` 校验文件。"
    )
    if "latest.json" in published_assets:
        rows.append(f'| [latest.json]({dl}/latest.json) | 版本清单（自动更新使用） |')
    rows.append("")
    lines += rows

    if sha256:
        lines += [
            "<details>",
            "<summary><b>🔐 校验下载的文件（强烈建议）</b></summary>",
            "",
            "本版本 `{}` 的 SHA256：".format(primary_asset),
            "",
            "```",
            sha256,
            "```",
            "",
            "**PowerShell：**",
            "",
            "```powershell",
            "Get-FileHash .\\{} -Algorithm SHA256 | Format-List".format(primary_asset),
            "```",
            "",
            "**CMD：**",
            "",
            "```bat",
            "certutil -hashfile {} SHA256".format(primary_asset),
            "```",
            "",
            "两者结果应与上面的值完全一致。不一致请**不要运行**，重新下载。",
            "",
            "也可以只下载 `.sha256` 文件后与自己的结果比对；程序内置的自动更新会在安装前强制校验，不通过即拒绝。",
            "",
            "</details>",
            "",
        ]

    # ---- 国内网络提示 ----
    lines += [
        "> [!TIP]",
        "> **国内网络**：GitHub 直连可能失败或很慢。程序内置了连通性探测，"
        "会在 `gh-proxy.com` 与 `v4.gh-proxy.com` 之间自动选延迟最低的镜像下载更新；",
        f"> 手动下载时可在链接前加任一前缀，例如 `https://gh-proxy.com/{dl}/cftunfun-windows-x64.exe`。",
        "",
    ]

    # ---- 本次更新内容 ----
    if buckets:
        lines += ["## 🚀 本版更新", ""]
        for _key, label, icon in CATEGORIES:
            items = buckets.get(label, [])
            if not items:
                continue
            lines.append(f"### {label}")
            lines.append("")
            lines += [f"- {item}" for item in items]
            lines.append("")
        if buckets.get("其他改进"):
            lines += ["### 其他改进", ""]
            lines += [f"- {item}" for item in buckets["其他改进"]]
            lines.append("")
    else:
        lines += ["## 🚀 本版更新", "", "- 例行维护与内部改进", ""]

    # ---- 安装说明 ----
    lines += [
        "## 💡 快速开始",
        "",
        "1. 下载上面的 `{}`，放到任意目录双击运行（无需安装）".format(primary_asset),
        "2. 先把你的本地 HTTP 服务跑起来，例如 `python -m http.server 8088`",
        "3. 打开程序 → **快速隧道** → 端口填 `8088` → 点「检测端口」确认能连通 → 点「启动快速隧道」",
        "4. 复制弹出的 `https://xxx.trycloudflare.com` 地址，这就是公网可访问的链接",
        "",
        "需要自有域名时用 **命名隧道** 页：填域名与端口，程序会自动建隧道、写 DNS、生成配置。",
        "",
        "## 🔄 自动更新",
        "",
        "程序启动时会自动检查新版本（可在设置页关闭）。发现新版本时可一键下载安装，",
        "下载后强制校验 SHA256 与文件大小，任一不符即拒绝安装。",
        "",
        "## 📄 许可",
        "",
        "本项目采用 **AGPL-3.0 + 商业授权** 双许可：",
        "",
        "- **开源使用**：可自由使用、修改、分发，但修改后分发或通过网络提供服务必须公开完整源代码",
        "- **商业授权**：如需闭源集成、SaaS 商用或免除 AGPL 义务，请联系作者取得书面授权",
        "",
        f"详见 [LICENSE](https://github.com/{REPO}/blob/main/LICENSE)。",
        "",
    ]

    # ---- 页脚 ----
    footer = [
        "---",
        "",
    ]
    if since:
        footer.append(f"**完整变更**：[`{since}...{tag}`](https://github.com/{REPO}/compare/{since}...{tag})")
    else:
        footer.append(f"**首次发布** · [查看全部提交](https://github.com/{REPO}/commits/{tag})")
    footer += [
        "",
        f"作者 [ZCZ.Fine](https://github.com/CaizheZhou) · 构建于 {datetime.now(timezone.utc).strftime('%Y-%m-%d')}",
        "",
    ]
    lines += footer

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 Release 说明 Markdown")
    parser.add_argument("--tag", required=True, help="发布 tag，例如 v1.4.0")
    parser.add_argument("--out", help="输出文件路径；省略则打印到 stdout")
    parser.add_argument("--manifest", default="dist/latest.json", help="latest.json 路径")
    parser.add_argument("--cwd", default=None, help="git 仓库目录")
    args = parser.parse_args()

    cwd = Path(args.cwd) if args.cwd else None
    manifest = Path(args.manifest)
    if not manifest.is_absolute() and cwd is not None:
        manifest = cwd / manifest

    body = render(args.tag, cwd=cwd, manifest_path=manifest if manifest.exists() else None)
    if args.out:
        Path(args.out).write_text(body, encoding="utf-8")
        print(f"已写入 {args.out}（{len(body)} 字符）", file=sys.stderr)
    else:
        print(body)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
