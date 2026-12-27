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


def _probe_now(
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


# ---- 会话级通道：启动时探测一次，之后整个进程固定复用 ----
#
# 一次探测要 1.4s 左右（三个域名并发，取最慢那个），而更新检查、cloudflared
# 下载、镜像清单、打赏名单各自都会调用 probe_channels——原来每次都重新探，
# 用户点一次「检查更新」就要等好几秒。这里把结果钉住：首次探测后整个会话
# 都用同一个通道，下次启动重新探测。
#
# 固定通道也带来一个好处：同一会话里所有请求都走同一条路，日志能对上，
# 不会出现「检查更新用直连、下载却换成镜像」这种前后不一致。
_session_choice: RouteChoice | None = None
_session_lock = threading.Lock()
# 正在探测时其它线程在这里等，而不是各探一遍。
# 用独立 Event 而不是长时间持有 _session_lock：探测要 1.4s，持锁期间
# reset_session_route() 之类的调用全被堵住，测试里会互相拖死。
_session_ready = threading.Event()
_session_probing = False


def session_route(*, cancel: threading.Event | None = None) -> RouteChoice:
    """取本会话固定的通道；尚未探测时先探测一次。

    多个线程同时首次调用时只有第一个真正探测，其余等它出结果，
    避免启动阶段并发拉起多轮探测。

    注意不要在 `_session_lock` 里做网络探测：探测 1.4s 起步，
    持锁会让所有取通道的调用（含测试清理）一起卡住。
    """
    global _session_choice, _session_probing

    while True:
        with _session_lock:
            if _session_choice is not None:
                return _session_choice
            if not _session_probing:
                _session_probing = True
                _session_ready.clear()
                break
        # 别人正在探测：等它完成再重试（期间可能已被 cancel）
        _session_ready.wait(timeout=PROBE_TIMEOUT + 2.0)
        if cancel is not None and cancel.is_set():
            # 取消时不能返回 None，给一个「全不可用」的结果让调用方走降级
            return _probe_now(cancel=cancel)

    try:
        choice = _probe_now(cancel=cancel)
    except BaseException:
        with _session_lock:
            _session_probing = False
        _session_ready.set()
        raise

    with _session_lock:
        _session_choice = choice
        _session_probing = False
    _session_ready.set()
    return choice


def probe_channels(
    *,
    timeout: float = PROBE_TIMEOUT,
    direct_limit: float = DIRECT_LATENCY_LIMIT,
    cancel: threading.Event | None = None,
    fresh: bool = False,
) -> RouteChoice:
    """返回通道选择结果。

    默认走会话缓存（启动后只真正探测一次）。`fresh=True` 强制重新探测，
    用于「用户手动重试」这类明确需要换通道的场景。
    """
    if fresh or timeout != PROBE_TIMEOUT or direct_limit != DIRECT_LATENCY_LIMIT:
        # 自定义阈值说明调用方要的是特例结果，不该被会话缓存污染
        return _probe_now(timeout=timeout, direct_limit=direct_limit, cancel=cancel)
    return session_route(cancel=cancel)


def warm_up(*, cancel: threading.Event | None = None) -> RouteChoice:
    """启动时预热通道，让后面的首次请求不必等探测。"""
    return session_route(cancel=cancel)


def reset_session_route() -> None:
    """清掉会话缓存（测试用；也用于用户手动切换网络后重新探测）。

    不等待正在进行的探测：那会让清理路径卡在网络超时上。
    缓存清空后，正在探测的那个线程写回结果也不会覆盖——它写完时
    `_session_choice` 可能已被置空，下次调用会重新探测，符合预期。
    """
    global _session_choice
    with _session_lock:
        _session_choice = None
        # 清掉「已完成」标记，让下一次调用重新走探测流程
        _session_ready.clear()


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
