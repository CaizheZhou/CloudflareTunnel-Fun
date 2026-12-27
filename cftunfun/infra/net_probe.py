"""GitHub 连通性探测与国内加速镜像选择（零 UI 依赖）。

国内环境常出现 GitHub 直连 TLS 失败或延迟极高。策略：
  1. 并发探测「直连」与各加速镜像的延迟；
  2. 直连可用且延迟不超过阈值 → 用直连；
  3. 直连失败或延迟过高 → 用延迟最低的可用镜像；
  4. 全部不可用 → 明确报错，绝不静默假装成功。

镜像只做前缀拼接：`https://gh-proxy.com/https://github.com/...`，因此镜像
域名必须写在白名单里，避免任意 URL 被送到第三方。
"""

from __future__ import annotations

import socket
import threading
import time
from dataclasses import dataclass, field

import requests

# 加速镜像候选，按「通常可用性」排序；实际选择取决于探测到的延迟。
# gh-proxy.com 与 v4.gh-proxy.com 是同一服务的两个入口：
# v4 会 301 到 v4.gh-proxy.org，多一跳所以通常更慢，但部分地区 v4 更通。
MIRROR_PREFIXES: tuple[str, ...] = (
    "https://gh-proxy.com/",
    "https://v4.gh-proxy.com/",
)

# 兼容旧引用（单镜像时代的常量）
MIRROR_PREFIX = MIRROR_PREFIXES[0]

# 直连延迟超过该值视为「国内弱网」，改用镜像（秒）
DIRECT_LATENCY_LIMIT = 2.5
PROBE_TIMEOUT = 4.0
# 探针地址：必须与真实用途同域名族，才能反映真实可达性
DIRECT_PROBE = "https://api.github.com/zen"


@dataclass
class ProbeResult:
    """单个通道的探测结果。"""

    name: str
    ok: bool
    latency: float = 0.0
    error: str = ""
    prefix: str = ""  # 镜像通道对应的前缀，直连为空

    @property
    def label(self) -> str:
        if not self.ok:
            return f"{self.name} 不可用（{self.error}）"
        return f"{self.name} 可用 · {self.latency:.2f}s"


@dataclass
class RouteChoice:
    """最终选定的通道。"""

    direct: ProbeResult
    mirror: ProbeResult  # 被选中的镜像（或延迟最低的可用镜像）
    use_mirror: bool
    reason: str
    probes: list[ProbeResult] = field(default_factory=list)

    @property
    def available(self) -> bool:
        return self.direct.ok or self.mirror.ok

    @property
    def channel_name(self) -> str:
        if self.use_mirror and self.mirror.prefix:
            host = self.mirror.prefix.split("//", 1)[-1].strip("/")
            return f"加速镜像 {host}"
        return "GitHub 直连"

    @property
    def mirror_prefix(self) -> str:
        """当前应使用的镜像前缀（直连时为候选中的第一个，仅作占位）。"""
        return self.mirror.prefix or MIRROR_PREFIXES[0]

    def candidates(self) -> list[tuple[str, bool, str]]:
        """按优先顺序给出下载通道：首选在前，其余可用通道作为回退。

        探测用的是 `api.github.com/zen`（几十字节），大文件下载的可达性
        并不总与它一致——实测直连探测通过后，67MB 的 Release 资产仍被
        RST。因此下载端必须能逐通道重试，而不是一次失败就整单报错。
        返回 (channel_name, use_mirror, prefix) 三元组，去重保序。
        """
        ordered: list[tuple[str, bool, str]] = []
        if self.use_mirror:
            if self.mirror.ok:
                ordered.append((self.channel_name, True, self.mirror_prefix))
        elif self.direct.ok:
            ordered.append((self.channel_name, False, ""))

        # 其余已探测可用的通道作为回退；直连排在最后——它最容易在大文件上被掐
        for probe in self.probes:
            if not probe.ok:
                continue
            if probe.prefix:
                entry = (f"加速镜像 {_host_label(probe.prefix)}", True, probe.prefix)
            else:
                entry = ("GitHub 直连", False, "")
            if entry not in ordered:
                ordered.append(entry)

        if not ordered:
            ordered.append((self.channel_name, self.use_mirror, self.mirror_prefix))
        return ordered


def _host_label(prefix: str) -> str:
    return prefix.split("//", 1)[-1].strip("/") or prefix


def _probe_one(name: str, url: str, timeout: float, prefix: str = "") -> ProbeResult:
    start = time.monotonic()
    try:
        # allow_redirects=True：v4.gh-proxy.com 会 301 到 v4.gh-proxy.org，
        # 不跟随的话会误判为不可用。
        response = requests.get(url, timeout=(timeout, timeout), stream=True, allow_redirects=True)
        elapsed = time.monotonic() - start
        response.close()
        if response.status_code >= 400:
            return ProbeResult(name, False, elapsed, f"HTTP {response.status_code}", prefix)
        return ProbeResult(name, True, elapsed, "", prefix)
    except requests.exceptions.Timeout:
        return ProbeResult(name, False, time.monotonic() - start, "超时", prefix)
    except requests.exceptions.SSLError:
        return ProbeResult(name, False, time.monotonic() - start, "TLS 握手失败", prefix)
    except requests.exceptions.ConnectionError as exc:
        detail = "连接失败"
        if isinstance(getattr(exc.args[0], "reason", None), socket.gaierror):
            detail = "DNS 解析失败"
        return ProbeResult(name, False, time.monotonic() - start, detail, prefix)
    except requests.exceptions.RequestException as exc:
        return ProbeResult(name, False, time.monotonic() - start, type(exc).__name__, prefix)


def probe_channels(
    *,
    timeout: float = PROBE_TIMEOUT,
    direct_limit: float = DIRECT_LATENCY_LIMIT,
    cancel: threading.Event | None = None,
) -> RouteChoice:
    """并发探测直连与所有镜像，返回通道选择结果。"""
    results: dict[str, ProbeResult] = {}
    keys = ["direct", *(f"mirror{i}" for i in range(len(MIRROR_PREFIXES)))]

    def worker(key: str, name: str, url: str, prefix: str = "") -> None:
        if cancel is not None and cancel.is_set():
            return
        results[key] = _probe_one(name, url, timeout, prefix)

    threads = [threading.Thread(target=worker, args=("direct", "直连", DIRECT_PROBE), daemon=True)]
    for index, prefix in enumerate(MIRROR_PREFIXES):
        threads.append(
            threading.Thread(
                target=worker,
                args=(f"mirror{index}", _host_label(prefix), prefix + DIRECT_PROBE, prefix),
                daemon=True,
            )
        )
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout + 1.0)

    direct = results.get("direct", ProbeResult("直连", False, 0.0, "探测未完成"))
    mirrors = [results.get(k) for k in keys[1:]]
    mirrors = [m for m in mirrors if m is not None]
    ok_mirrors = sorted((m for m in mirrors if m.ok), key=lambda m: m.latency)
    # 未选中镜像时的占位：优先展示探测到的最快镜像，否则第一个候选
    fallback_mirror = ok_mirrors[0] if ok_mirrors else (
        mirrors[0] if mirrors else ProbeResult(_host_label(MIRROR_PREFIXES[0]), False, 0.0, "未探测", MIRROR_PREFIXES[0])
    )

    if direct.ok and direct.latency <= direct_limit:
        return RouteChoice(
            direct,
            fallback_mirror,
            False,
            f"直连延迟 {direct.latency:.2f}s 低于阈值 {direct_limit}s",
            [direct, *mirrors],
        )

    if ok_mirrors:
        best = ok_mirrors[0]
        if direct.ok:
            reason = (
                f"直连延迟 {direct.latency:.2f}s 超过阈值 {direct_limit}s，"
                f"改用最快的镜像 {_host_label(best.prefix)}（{best.latency:.2f}s）"
            )
        else:
            reason = f"直连不可用（{direct.error}），改用镜像 {_host_label(best.prefix)}（{best.latency:.2f}s）"
        return RouteChoice(direct, best, True, reason, [direct, *mirrors])

    if direct.ok:
        # 所有镜像都挂了但直连只是慢：慢也比不可用强
        return RouteChoice(
            direct,
            fallback_mirror,
            False,
            f"所有镜像不可用，回退直连（{direct.latency:.2f}s）",
            [direct, *mirrors],
        )
    return RouteChoice(
        direct,
        fallback_mirror,
        False,
        "直连与所有加速镜像均不可用，请检查网络后重试",
        [direct, *mirrors],
    )


def resolve_url(url: str, use_mirror: bool, prefix: str | None = None) -> str:
    """按通道改写 URL。镜像只允许用于 GitHub 自家域名。

    prefix 为空时使用 MIRROR_PREFIXES 中的第一个；调用方通常传入
    RouteChoice.mirror_prefix 以使用探测到的最快镜像。

    raw.githubusercontent.com 必须在白名单里：打赏收款码与名单都走它，
    而这个域名在国内同样会被 TLS 拦截。实测两个镜像都能正确代理 raw
    路径（返回 200 与原始字节数一致），放行后受限网络下才能拉到图。
    """
    if not use_mirror:
        return url
    if not url.startswith(
        (
            "https://github.com/",
            "https://api.github.com/",
            "https://raw.githubusercontent.com/",
        )
    ):
        # 非 GitHub 域名绝不经过第三方镜像
        return url
    return (prefix or MIRROR_PREFIX) + url
