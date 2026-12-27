"""cloudflared 官方二进制的仓库镜像（优先于直连官方 Release）。

## 为什么需要

客户端原先直接请求 `https://github.com/cloudflare/cloudflared/releases/...`，
国内被 TLS 拦截，「一键安装 / 一键更新网关」永远失败。加速前缀能代理该
域名，但第三方镜像随时可能挂掉或限流。把二进制镜像到本仓库后，下载路径
与本程序自身的更新完全一致：同一套通道探测 + 加速前缀 + SHA256 校验。

## 优先级

1. 本仓库 `cloudflared` Release（有清单 `cloudflared.json`，可校验大小与哈希）
2. 官方 Release（兜底，海外用户通常直连更快）

镜像过期（官方发新版但 CI 还没镜像）时仍会回退官方——不会因为镜像旧就
让用户装不上新版。

## 命名映射

镜像资产名与官方资产名不同（官方 `cloudflared-windows-amd64.exe`，
镜像 `cloudflared-windows-x64.exe`）。这里的映射表与
`.github/workflows/mirror-cloudflared.yml` 中的 MAP 必须保持一致。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

import requests

from ..core.platform_info import ARCH_ARM64, ARCH_X64, ARCH_X86, PlatformInfo
from ..core.secret_masker import masker
from .net_probe import resolve_url

REPO = "CaizheZhou/CloudflareTunnel-Fun"
MIRROR_TAG = "cloudflared"
MIRROR_MANIFEST = "cloudflared.json"
OFFICIAL_REPO = "cloudflare/cloudflared"
TIMEOUT = (6.0, 20.0)


@dataclass
class MirrorAsset:
    """一个可下载的 cloudflared 二进制。"""

    name: str  # 镜像资产名，例如 cloudflared-windows-x64.exe
    url: str
    size: int = 0
    sha256: str = ""
    source: str = "mirror"  # mirror / official


@dataclass
class MirrorManifest:
    version: str = ""
    upstream_tag: str = ""
    assets: dict[str, MirrorAsset] = field(default_factory=dict)

    def get(self, info: PlatformInfo) -> MirrorAsset | None:
        name = mirror_asset_name(info)
        if name and name in self.assets:
            return self.assets[name]
        # Windows on ARM：官方从未发布 arm64 二进制，Windows 11 ARM 可用 x64
        # 仿真运行 amd64 版本，回退到它比直接失败有用。
        if info.os_name == "windows" and info.arch == ARCH_ARM64:
            return self.assets.get("cloudflared-windows-x64.exe")
        return None


def mirror_asset_name(info: PlatformInfo) -> str:
    """当前平台在镜像里的资产名；无对应资产时返回空串。"""
    if info.os_name == "windows":
        return {
            ARCH_X64: "cloudflared-windows-x64.exe",
            ARCH_ARM64: "cloudflared-windows-arm64.exe",
            ARCH_X86: "cloudflared-windows-x86.exe",
        }.get(info.arch, "")
    if info.os_name == "linux":
        return {
            ARCH_X64: "cloudflared-linux-x64",
            ARCH_ARM64: "cloudflared-linux-arm64",
            ARCH_X86: "cloudflared-linux-x86",
        }.get(info.arch, "")
    if info.os_name == "macos":
        # macOS 官方发的是 .tgz 包，解压后才是二进制
        return {
            ARCH_X64: "cloudflared-macos-x64.tgz",
            ARCH_ARM64: "cloudflared-macos-arm64.tgz",
        }.get(info.arch, "")
    return ""


def official_asset_name(info: PlatformInfo) -> str:
    """官方 Release 的资产名，用于镜像不可用时兜底。"""
    if info.os_name == "windows":
        # 官方从未发布 windows-arm64；ARM 设备用 x64 版本（Windows 11 ARM
        # 支持 x64 仿真），否则会拼出一个 404 的资产名。
        arch = "amd64" if info.arch == ARCH_ARM64 else info.cloudflared_arch
        return f"cloudflared-windows-{arch}.exe"
    if info.os_name == "macos":
        return f"cloudflared-darwin-{info.cloudflared_arch}.tgz"
    return f"cloudflared-linux-{info.cloudflared_arch}"


def _pick_mirror_url(choice, url: str) -> str:
    return resolve_url(url, choice.use_mirror, choice.mirror_prefix) if choice else url


class CloudflaredMirror:
    """读取本仓库的 cloudflared 镜像清单。"""

    def __init__(self, log_bus=None, route_choice=None) -> None:
        self.log_bus = log_bus
        self._route_choice = route_choice

    def _log(self, level: str, text: str) -> None:
        if self.log_bus is not None:
            getattr(self.log_bus, level, self.log_bus.info)(text)

    def _route(self, cancel: threading.Event | None):
        if self._route_choice is not None:
            return self._route_choice
        try:
            from .net_probe import probe_channels

            self._route_choice = probe_channels(cancel=cancel)
        except Exception:
            self._route_choice = None
        return self._route_choice

    def fetch(self, cancel: threading.Event | None = None) -> MirrorManifest:
        """读取镜像清单。拿不到返回空清单，由调用方回退官方。"""
        choice = self._route(cancel)
        # 固定按 tag 取，避免 /releases/latest/download 的 CDN 缓存返回旧清单
        url = f"https://github.com/{REPO}/releases/download/{MIRROR_TAG}/{MIRROR_MANIFEST}"
        target = _pick_mirror_url(choice, url)
        self._log("info", f"查询 cloudflared 镜像清单（{getattr(choice, 'channel_name', '直连')}）")
        try:
            response = requests.get(target, timeout=TIMEOUT)
        except requests.exceptions.RequestException as exc:
            self._log("warn", f"镜像清单获取失败：{masker.mask(str(exc))}")
            return MirrorManifest()
        try:
            if response.status_code != 200:
                self._log("warn", f"镜像清单获取失败：HTTP {response.status_code}")
                return MirrorManifest()
            data = response.json()
        except ValueError:
            self._log("warn", "镜像清单不是合法 JSON")
            return MirrorManifest()
        finally:
            response.close()

        if not isinstance(data, dict):
            return MirrorManifest()
        manifest = MirrorManifest(
            version=str(data.get("version", "")).strip(),
            upstream_tag=str(data.get("upstream_tag", "")).strip(),
        )
        base = f"https://github.com/{REPO}/releases/download/{MIRROR_TAG}"
        assets = data.get("assets")
        if isinstance(assets, dict):
            for name, item in assets.items():
                if not isinstance(item, dict):
                    continue
                manifest.assets[str(name)] = MirrorAsset(
                    name=str(name),
                    url=f"{base}/{name}",
                    size=int(item.get("size", 0) or 0),
                    sha256=str(item.get("sha256", "")).strip(),
                    source="mirror",
                )
        self._log("info", f"镜像清单：cloudflared {manifest.version or '未知版本'}，{len(manifest.assets)} 个资产")
        return manifest

    def pick(
        self,
        info: PlatformInfo,
        cancel: threading.Event | None = None,
    ) -> MirrorAsset:
        """返回当前平台应下载的资产：镜像优先，官方兜底。"""
        manifest = self.fetch(cancel)
        asset = manifest.get(info)
        if asset is not None and asset.size > 0:
            return asset
        name = official_asset_name(info)
        url = f"https://github.com/{OFFICIAL_REPO}/releases/latest/download/{name}"
        self._log("info", f"镜像无对应资产，回退官方：{name}")
        return MirrorAsset(name=name, url=url, source="official")
