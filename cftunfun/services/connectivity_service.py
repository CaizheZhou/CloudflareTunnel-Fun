"""启动连通性检测：确认本机能连上 Cloudflare，隧道才可能打通。

用户要求：「打开软件需要先进行的，测试能否连接到 cloudflare 服务之类的」。

检测四项，各自独立——一项失败不该掩盖其它项的真实状态：

1. **DNS**：解析 Cloudflare 边缘与 API 域名。DNS 被污染/劫持时会解析到
   错误地址（实测某网络下 api.github.com 被解析到 127.0.0.1）。
2. **Cloudflare API**：用 `/cdn-cgi/trace` 判断——它无需鉴权且必然回 200。
   `/client/v4/user/tokens/verify` 不带 token 会回 400，用它判断连通性
   会把「没填 token」误报成「连不上」。
3. **隧道边缘节点**：`region1/region2.v2.argotunnel.com` 是 cloudflared
   建立连接真正用的域名。只测 cloudflare.com 主站不够——主站通、边缘不通
   的网络上，隧道仍然打不开。
4. **GitHub 通道**：程序更新与 cloudflared 下载都依赖它，顺带复用会话
   通道结果，不额外耗时。

检测在后台线程跑，全部并发，总耗时约等于最慢一项。
"""

from __future__ import annotations

import socket
import threading
import time
from dataclasses import dataclass, field

import requests

from ..core.secret_masker import masker

# cloudflared 建立隧道真正连接的边缘域名。argotunnel.com 裸域不存在，
# 只有 regionN.v2 子域有记录——写成裸域会误报 DNS 失败。
EDGE_HOSTS = ("region1.v2.argotunnel.com", "region2.v2.argotunnel.com")
API_HOST = "api.cloudflare.com"
# 无需鉴权、必然 200 的探针；用它判断「能不能连到 Cloudflare」。
TRACE_URL = "https://www.cloudflare.com/cdn-cgi/trace"
TIMEOUT = 6.0

OK = "ok"
WARN = "warn"
FAIL = "fail"


@dataclass
class CheckItem:
    """单项检测结果。"""

    key: str
    label: str
    status: str = FAIL  # ok / warn / fail
    detail: str = ""
    latency: float = 0.0

    @property
    def ok(self) -> bool:
        return self.status == OK


@dataclass
class ConnectivityResult:
    items: list[CheckItem] = field(default_factory=list)
    elapsed: float = 0.0

    @property
    def all_ok(self) -> bool:
        return all(i.status == OK for i in self.items)

    @property
    def any_fail(self) -> bool:
        return any(i.status == FAIL for i in self.items)

    @property
    def failed(self) -> list[CheckItem]:
        return [i for i in self.items if i.status == FAIL]

    def summary(self) -> str:
        if self.all_ok:
            return "网络连通性正常，可以建立隧道"
        if self.any_fail:
            names = "、".join(i.label for i in self.failed)
            return f"以下项目连接失败：{names}。隧道可能无法建立"
        return "部分项目较慢，但可以尝试建立隧道"


def _check_dns() -> CheckItem:
    """解析边缘节点与 API 域名。"""
    start = time.monotonic()
    resolved: list[str] = []
    problems: list[str] = []
    for host in (*EDGE_HOSTS, API_HOST):
        try:
            ip = socket.gethostbyname(host)
        except OSError:
            problems.append(host)
            continue
        # 解析到 127.x / 0.0.0.0 说明被 DNS 劫持，而不是真的可达
        if ip.startswith("127.") or ip == "0.0.0.0":
            problems.append(f"{host}→{ip}（疑似被劫持）")
            continue
        resolved.append(host)

    elapsed = time.monotonic() - start
    if problems:
        return CheckItem(
            "dns",
            "域名解析",
            FAIL,
            f"解析异常：{'、'.join(problems)}。请检查 DNS 或 hosts 文件",
            elapsed,
        )
    return CheckItem(
        "dns", "域名解析", OK, f"{len(resolved)} 个域名解析正常", elapsed
    )


def _check_api() -> CheckItem:
    """Cloudflare API 连通性：/cdn-cgi/trace 无需鉴权。"""
    start = time.monotonic()
    try:
        response = requests.get(TRACE_URL, timeout=TIMEOUT)
        try:
            elapsed = time.monotonic() - start
            if response.status_code != 200:
                return CheckItem(
                    "api",
                    "Cloudflare 服务",
                    WARN,
                    f"返回 HTTP {response.status_code}",
                    elapsed,
                )
            return CheckItem(
                "api",
                "Cloudflare 服务",
                OK,
                f"连接正常（{elapsed * 1000:.0f} ms）",
                elapsed,
            )
        finally:
            response.close()
    except requests.exceptions.SSLError:
        return CheckItem(
            "api",
            "Cloudflare 服务",
            FAIL,
            "TLS 握手失败，连接可能被拦截",
            time.monotonic() - start,
        )
    except requests.exceptions.Timeout:
        return CheckItem(
            "api", "Cloudflare 服务", FAIL, "请求超时", time.monotonic() - start
        )
    except requests.exceptions.RequestException as exc:
        return CheckItem(
            "api",
            "Cloudflare 服务",
            FAIL,
            masker.mask(str(exc)) or type(exc).__name__,
            time.monotonic() - start,
        )


def _check_edge() -> CheckItem:
    """隧道边缘节点：TCP 443 可达才算能建隧道。"""
    start = time.monotonic()
    reachable: list[str] = []
    for host in EDGE_HOSTS:
        try:
            with socket.create_connection((host, 443), timeout=TIMEOUT):
                reachable.append(host)
        except OSError:
            continue
    elapsed = time.monotonic() - start
    if reachable:
        return CheckItem(
            "edge",
            "隧道边缘节点",
            OK,
            f"{len(reachable)}/{len(EDGE_HOSTS)} 个节点可连接（443 端口）",
            elapsed,
        )
    return CheckItem(
        "edge",
        "隧道边缘节点",
        FAIL,
        "无法连接 443 端口。防火墙或网络策略可能拦截了隧道流量",
        elapsed,
    )


def _check_github() -> CheckItem:
    """GitHub 通道：程序更新与 cloudflared 下载依赖它。"""
    start = time.monotonic()
    try:
        from ..infra.net_probe import session_route

        choice = session_route()
    except Exception as exc:  # 探测自身异常不该让整项报错
        return CheckItem(
            "github", "更新通道", WARN, f"探测异常：{exc}", time.monotonic() - start
        )
    elapsed = time.monotonic() - start
    if choice.available:
        return CheckItem(
            "github",
            "更新通道",
            OK,
            f"可用：{choice.channel_name}",
            elapsed,
        )
    return CheckItem(
        "github",
        "更新通道",
        FAIL,
        "直连与加速镜像均不可用。程序更新与 cloudflared 下载会失败",
        elapsed,
    )


_CHECKS = (
    ("dns", "_check_dns"),
    ("api", "_check_api"),
    ("edge", "_check_edge"),
    ("github", "_check_github"),
)


def run_connectivity_check(
    *, cancel: threading.Event | None = None
) -> ConnectivityResult:
    """并发执行全部检测项，返回汇总结果。

    并发是为了让总耗时约等于最慢一项（而不是四项相加）。单项异常被隔离，
    不会让整次检测失败——那正是用户最需要知道「哪一项挂了」的时候。
    """
    start = time.monotonic()
    results: dict[str, CheckItem] = {}
    labels = {
        "dns": "域名解析",
        "api": "Cloudflare 服务",
        "edge": "隧道边缘节点",
        "github": "更新通道",
    }

    def worker(key: str, func) -> None:
        if cancel is not None and cancel.is_set():
            return
        try:
            results[key] = func()
        except Exception as exc:  # 单项兜底，避免整次检测中断
            results[key] = CheckItem(
                key, labels[key], FAIL, f"检测异常：{type(exc).__name__}"
            )

    # 按名字在运行时取函数：_CHECKS 只存名字，这样 mock.patch.object 替换
    # 模块属性时能真正生效（直接存函数引用会把绑定固化，测试无法打桩）
    threads = [
        threading.Thread(
            target=worker,
            args=(key, globals()[func_name]),
            daemon=True,
            name=f"conn-{key}",
        )
        for key, func_name in _CHECKS
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(TIMEOUT + 4)

    items = []
    for key, _func_name in _CHECKS:
        item = results.get(key)
        if item is None:
            # 线程没在超时内返回：明确标记，不静默当成成功
            items.append(
                CheckItem(key, labels[key], FAIL, "检测超时未返回结果")
            )
        else:
            items.append(item)

    return ConnectivityResult(items=items, elapsed=time.monotonic() - start)


class ConnectivityService:
    """挂在 AppContext.services 上的薄封装，便于统一调用与记录日志。"""

    def __init__(self, ctx=None) -> None:
        self.ctx = ctx
        self._last: ConnectivityResult | None = None

    @property
    def last(self) -> ConnectivityResult | None:
        return self._last

    def check(self, *, cancel: threading.Event | None = None) -> ConnectivityResult:
        """跑一次检测并把结果写进日志。"""
        result = run_connectivity_check(cancel=cancel)
        self._last = result
        if self.ctx is not None:
            bus = self.ctx.log_bus
            for item in result.items:
                line = f"连通性检测 · {item.label}：{item.detail}"
                if item.status == OK:
                    bus.ok(line)
                elif item.status == WARN:
                    bus.warn(line)
                else:
                    bus.error(line)
            bus.info(f"连通性检测完成（{result.elapsed:.1f}s）：{result.summary()}")
        return result
