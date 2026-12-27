"""平台与 CPU 架构识别（零 UI 依赖）。

统一给出：
  * 当前运行的平台（windows / macos / linux）
  * 当前进程的架构（x64 / arm64 / x86）
  * 打包产物命名（cftunfun-windows-x64.exe 等）
  * cloudflared 官方二进制的架构后缀（amd64 / arm64 / armhf / 386）

Windows 上区分 x86 与 x64 必须用 `platform.architecture()` 或
`PROCESSOR_ARCHITECTURE`：在 32 位进程里 `platform.machine()` 可能仍返回
ARM64/AMD64（WoW64 下的父进程架构），直接用会下载错架构的二进制。
"""

from __future__ import annotations

import os
import platform
import struct
import sys
from dataclasses import dataclass

ARCH_X64 = "x64"
ARCH_ARM64 = "arm64"
ARCH_X86 = "x86"
ARCH_UNKNOWN = "unknown"


@dataclass(frozen=True)
class PlatformInfo:
    os_name: str  # windows / macos / linux
    arch: str  # x64 / arm64 / x86 / unknown
    bits: int  # 32 / 64

    @property
    def asset_suffix(self) -> str:
        """发布资产名的平台后缀，例如 windows-x64。"""
        return f"{self.os_name}-{self.arch}"

    @property
    def display(self) -> str:
        return f"{self.os_name} {self.arch} ({self.bits}-bit)"

    @property
    def cloudflared_arch(self) -> str:
        """cloudflared 官方二进制文件的架构后缀。"""
        if self.os_name == "windows":
            return {
                ARCH_X64: "amd64",
                ARCH_ARM64: "arm64",
                ARCH_X86: "386",
            }.get(self.arch, "amd64")
        if self.os_name == "macos":
            return "arm64" if self.arch == ARCH_ARM64 else "amd64"
        return {
            ARCH_X64: "amd64",
            ARCH_ARM64: "arm64",
            ARCH_X86: "386",
        }.get(self.arch, "amd64")


def _detect_os() -> str:
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def _detect_arch(os_name: str) -> tuple[str, int]:
    """返回 (arch, bits)。优先用进程位宽，避免 WoW64 下误判。"""
    bits = struct.calcsize("P") * 8

    machine = platform.machine().lower()

    if os_name == "windows":
        # PROCESSOR_ARCHITECTURE 反映的是当前进程视角
        env_arch = os.environ.get("PROCESSOR_ARCHITECTURE", "").upper()
        if bits == 32:
            return ARCH_X86, 32
        if machine in ("arm64", "aarch64") or env_arch == "ARM64":
            return ARCH_ARM64, bits
        if machine in ("amd64", "x86_64", "x64") or env_arch in ("AMD64", "X86_64"):
            return ARCH_X64, bits
        # 64 位 Python 在未知机器名时按 x64 处理（绝大多数 Windows 机器）
        return (ARCH_X64 if bits == 64 else ARCH_X86), bits

    if machine in ("arm64", "aarch64"):
        return ARCH_ARM64, bits
    if machine in ("x86_64", "amd64"):
        return ARCH_X64, bits
    if machine in ("i386", "i686", "x86"):
        return ARCH_X86, 32
    return ARCH_UNKNOWN, bits


def current() -> PlatformInfo:
    os_name = _detect_os()
    arch, bits = _detect_arch(os_name)
    return PlatformInfo(os_name=os_name, arch=arch, bits=bits)


def is_supported() -> bool:
    """当前平台是否在官方构建覆盖范围内。"""
    info = current()
    return info.arch in (ARCH_X64, ARCH_ARM64, ARCH_X86)


def supported_matrix() -> list[str]:
    """CI 构建矩阵（与 release.yml 保持一致）。

    仅 Windows 与 Linux：PySide6 无 win32(x86) 轮子，Windows 11 也已不支持
    32 位系统；macOS 未纳入官方构建。
    """
    return [
        "windows-x64",
        "windows-arm64",
        "linux-x64",
        "linux-arm64",
    ]
