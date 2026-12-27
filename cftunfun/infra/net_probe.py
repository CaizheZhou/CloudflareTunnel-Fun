"""GitHub 连通性探测与国内加速镜像选择（零 UI 依赖）。

国内环境常出现 GitHub 直连 TLS 失败或延迟极高。策略：
  1. 并发探测「直连」与「加速镜像」的延迟；
  2. 直连可用且延迟不超过阈值 → 用直连；
  3. 直连失败或延迟过高 → 用加速镜像（gh-proxy.com）；
  4. 两者都不可用 → 明确报错，绝不静默假装成功。

镜像只做前缀拼接：`https://gh-proxy.com/https://github.com/...`，因此镜像
域名必须写在白名单里，避免任意 URL 被送到第三方。
"""

from __future__ import annotations

import socket
import threading
import time
from dataclasses import dataclass, field

import requests

MIRROR_PREFIX = "https://gh-proxy.com/"
# 直连延迟超过该值视为「国内弱网」，改用镜像（秒）
DIRECT_LATENCY_LIMIT = 2.5
PROBE_TIMEOUT = 4.0
# 探针地址：必须与真实用途同域名族，才能反映真实可达性
DIRECT_PROBE = "https://api.github.com/zen"
MIRROR_PROBE = MIRROR_PREFIX + "https://api.github.com/zen"


@dataclass
class ProbeResult:
    """单个通道的探测结果。"""

    name: str
    ok: bool
    latency: float = 0.0
    error: str = ""

    @property
    def label(self) -> str:
        if not self.ok:
            return f"{self.name} 不可用（{self.error}）"
        return f"{self.name} 可用 · {self.latency:.2f}s"


@dataclass
class RouteChoice:
    """最终选定的通道。"""

    direct: ProbeResult
    mirror: ProbeResult
    use_mirror: bool
    reason: str
    probes: list[ProbeResult] = field(default_factory=list)

    @property
    def available(self) -> bool:
        return self.direct.ok or self.mirror.ok

    @property
    def channel_name(self) -> str:
        if self.use_mirror:
            return "加速镜像 gh-proxy.com"
        return "GitHub 直连"


def _probe_one(name: str, url: str, timeout: float) -> ProbeResult:
    start = time.monotonic()
    try:
        response = requests.get(url, timeout=(timeout, timeout), stream=True)
        elapsed = time.monotonic() - start
        response.close()
        if response.status_code >= 400:
            return ProbeResult(name, False, elapsed, f"HTTP {response.status_code}")
        return ProbeResult(name, True, elapsed)
    except requests.exceptions.Timeout:
        return ProbeResult(name, False, time.monotonic() - start, "超时")
    except requests.exceptions.SSLError:
        return ProbeResult(name, False, time.monotonic() - start, "TLS 握手失败")
    except requests.exceptions.ConnectionError as exc:
        detail = "连接失败"
        if isinstance(getattr(exc.args[0], "reason", None), socket.gaierror):
            detail = "DNS 解析失败"
        return ProbeResult(name, False, time.monotonic() - start, detail)
    except requests.exceptions.RequestException as exc:
        return ProbeResult(name, False, time.monotonic() - start, type(exc).__name__)


def probe_channels(
    *,
    timeout: float = PROBE_TIMEOUT,
    direct_limit: float = DIRECT_LATENCY_LIMIT,
    cancel: threading.Event | None = None,
) -> RouteChoice:
    """并发探测直连与镜像，返回通道选择结果。"""
    results: dict[str, ProbeResult] = {}

    def worker(name: str, url: str) -> None:
        if cancel is not None and cancel.is_set():
            return
        results[name] = _probe_one(name, url, timeout)

    threads = [
        threading.Thread(target=worker, args=("直连", DIRECT_PROBE), daemon=True),
        threading.Thread(target=worker, args=("加速镜像", MIRROR_PROBE), daemon=True),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout + 1.0)

    direct = results.get("直连", ProbeResult("直连", False, 0.0, "探测未完成"))
    mirror = results.get("加速镜像", ProbeResult("加速镜像", False, 0.0, "探测未完成"))

    if direct.ok and direct.latency <= direct_limit:
        return RouteChoice(direct, mirror, False, f"直连延迟 {direct.latency:.2f}s 低于阈值 {direct_limit}s", [direct, mirror])
    if mirror.ok:
        if direct.ok:
            reason = f"直连延迟 {direct.latency:.2f}s 超过阈值 {direct_limit}s，改用加速镜像"
        else:
            reason = f"直连不可用（{direct.error}），改用加速镜像"
        return RouteChoice(direct, mirror, True, reason, [direct, mirror])
    if direct.ok:
        # 镜像挂了但直连只是慢：慢也比不可用强
        return RouteChoice(direct, mirror, False, f"镜像不可用，回退直连（{direct.latency:.2f}s）", [direct, mirror])
    return RouteChoice(direct, mirror, False, "直连与加速镜像均不可用，请检查网络后重试", [direct, mirror])


def resolve_url(url: str, use_mirror: bool) -> str:
    """按通道改写 URL。镜像只允许用于 github.com / api.github.com。"""
    if not use_mirror:
        return url
    if not url.startswith(("https://github.com/", "https://api.github.com/")):
        # 非 GitHub 域名绝不经过第三方镜像
        return url
    return MIRROR_PREFIX + url
