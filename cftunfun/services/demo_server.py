"""本地 Web 测试服务：给用户一个可穿透的演示页面。

用途：用户手上没有现成的 HTTP 服务时，也能立刻验证 cloudflare 隧道是否打通。

设计要点：
  * 纯标准库 `http.server`，零额外依赖，不需要安装任何东西；
  * 监听 127.0.0.1（不暴露到局域网，只给本机 cloudflared 转发）；
  * 页面显示访问时间、客户端地址、请求头，以及一条随机校验码——
    用它可以从公网地址回看「我看到的确实是本机这一份」；
  * 每个请求记入内存环形缓冲，供界面展示最近的访问记录；
  * 端口 0 表示由系统分配空闲端口，避免与用户已有服务冲突。
"""

from __future__ import annotations

import datetime
import html
import os
import secrets
import socket
import threading
from collections import deque
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Deque


@dataclass
class HitRecord:
    """一次访问记录。"""

    when: str
    method: str
    path: str
    client: str
    host_header: str
    ua: str = ""


@dataclass
class DemoState:
    """测试服务的共享状态（线程安全由锁保护）。"""

    token: str = field(default_factory=lambda: secrets.token_hex(4))
    hits: Deque[HitRecord] = field(default_factory=lambda: deque(maxlen=200))
    lock: threading.Lock = field(default_factory=threading.Lock)

    def record(self, hit: HitRecord) -> None:
        with self.lock:
            self.hits.append(hit)

    def snapshot(self) -> list[HitRecord]:
        with self.lock:
            return list(self.hits)

    def clear(self) -> None:
        with self.lock:
            self.hits.clear()


def _page(token: str, host_header: str, client: str, path: str) -> bytes:
    """生成演示页面。token 让用户能确认访问的是本机这一份服务。"""
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    body = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>CftunFun 穿透测试</title>
<style>
  :root {{ color-scheme: dark; }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
    background: radial-gradient(circle at 30% 20%, #1b3a6b 0%, #0d1117 55%);
    font-family: "Segoe UI", "Microsoft YaHei", system-ui, sans-serif; color: #e6edf3;
  }}
  .card {{
    width: min(640px, 92vw); padding: 32px 34px; border-radius: 16px;
    background: rgba(255,255,255,.055); border: 1px solid rgba(255,255,255,.10);
    box-shadow: 0 18px 60px rgba(0,0,0,.45); backdrop-filter: blur(12px);
  }}
  h1 {{ margin: 0 0 4px; font-size: 26px; font-weight: 650; }}
  .ok {{ display: inline-flex; align-items: center; gap: 7px; margin-bottom: 22px;
        padding: 4px 12px; border-radius: 999px; font-size: 13px;
        background: rgba(48,200,94,.14); color: #4ade80; }}
  .dot {{ width: 8px; height: 8px; border-radius: 50%; background: #30c85e; }}
  dl {{ display: grid; grid-template-columns: 128px 1fr; gap: 10px 14px; margin: 0; }}
  dt {{ color: #8b949e; font-size: 13px; }}
  dd {{ margin: 0; font-size: 13px; font-family: "Cascadia Code", Consolas, monospace;
        word-break: break-all; }}
  .token {{ margin-top: 24px; padding: 14px 16px; border-radius: 10px;
           background: rgba(10,132,255,.12); border: 1px solid rgba(10,132,255,.28); }}
  .token .label {{ font-size: 12px; color: #8b949e; margin-bottom: 6px; }}
  .token .value {{ font-size: 22px; font-weight: 700; letter-spacing: 2px; color: #6cb6ff;
                  font-family: "Cascadia Code", Consolas, monospace; }}
  .hint {{ margin-top: 18px; font-size: 12px; line-height: 1.7; color: #8b949e; }}
</style>
</head>
<body>
  <div class="card">
    <h1>隧道穿透成功</h1>
    <div class="ok"><span class="dot"></span>请求已到达本地服务</div>
    <dl>
      <dt>服务器时间</dt><dd>{html.escape(now)}</dd>
      <dt>请求路径</dt><dd>{html.escape(path)}</dd>
      <dt>Host 请求头</dt><dd>{html.escape(host_header or '（空）')}</dd>
      <dt>客户端地址</dt><dd>{html.escape(client)}</dd>
    </dl>
    <div class="token">
      <div class="label">本次会话校验码（与本程序界面显示的一致即说明是同一次运行）</div>
      <div class="value">{html.escape(token)}</div>
    </div>
    <div class="hint">
      如果你在公网地址上看到这个页面，说明 cloudflare 隧道已经把请求转发到本机。<br>
      刷新页面会更新上面的服务器时间。
    </div>
  </div>
</body>
</html>
"""
    return body.encode("utf-8")


class _Handler(BaseHTTPRequestHandler):
    server_version = "CftunFunDemo/1.0"
    state: DemoState  # 由子类注入

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003 - 基类签名
        # 不往 stderr 刷屏；访问记录统一走 DemoState
        pass

    def do_GET(self) -> None:  # noqa: N802 - 基类要求的名字
        self._respond()

    def do_HEAD(self) -> None:  # noqa: N802
        self._respond(body=False)

    def do_POST(self) -> None:  # noqa: N802
        self._respond()

    def _respond(self, *, body: bool = True) -> None:
        host_header = self.headers.get("Host", "")
        client = "{}:{}".format(*self.client_address[:2])
        self.state.record(
            HitRecord(
                when=datetime.datetime.now().strftime("%H:%M:%S"),
                method=self.command,
                path=self.path,
                client=client,
                host_header=host_header,
                ua=self.headers.get("User-Agent", "")[:120],
            )
        )
        payload = _page(self.state.token, host_header, client, self.path)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if body:
            self.wfile.write(payload)


@dataclass
class DemoServiceInfo:
    """已启动的测试服务信息。"""

    port: int
    url: str
    token: str


class _ExclusiveHTTPServer(ThreadingHTTPServer):
    """端口占用时直接报错，不静默抢占。

    http.server 默认 allow_reuse_address=True。在 Windows 上 SO_REUSEADDR 的语义
    是「允许抢占已在监听的端口」，于是测试服务能悄悄绑到用户真实应用占用的端口上——
    隧道随后把请求送到演示页而不是用户的服务，用户会以为穿透失败。
    Windows 下关掉复用让绑定冲突立刻暴露；POSIX 保留复用，避免快速重启撞 TIME_WAIT。
    """

    allow_reuse_address = os.name != "nt"
    daemon_threads = True


class DemoServer:
    """本地测试 HTTP 服务的生命周期管理。"""

    def __init__(self) -> None:
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.state = DemoState()

    @property
    def running(self) -> bool:
        return self._httpd is not None

    @property
    def port(self) -> int:
        return self._httpd.server_address[1] if self._httpd else 0

    def start(self, port: int = 0) -> DemoServiceInfo:
        """启动服务。port=0 由系统分配空闲端口。"""
        if self._httpd is not None:
            return DemoServiceInfo(self.port, self._url(), self.state.token)

        state = self.state

        class _Bound(_Handler):
            pass

        _Bound.state = state
        try:
            httpd = _ExclusiveHTTPServer(("127.0.0.1", port), _Bound)
        except OSError as exc:
            target = f"127.0.0.1:{port}" if port else "随机端口"
            raise RuntimeError(
                f"无法在 {target} 启动测试服务：{exc}"
                + ("（端口已被其它程序占用，换一个端口或留空自动分配）" if port else "")
            ) from exc
        httpd.daemon_threads = True
        self._httpd = httpd
        self._thread = threading.Thread(
            target=httpd.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True, name="demo-http"
        )
        self._thread.start()
        return DemoServiceInfo(self.port, self._url(), state.token)

    def stop(self) -> None:
        httpd = self._httpd
        if httpd is None:
            return
        self._httpd = None
        try:
            httpd.shutdown()
        except Exception:
            pass
        try:
            httpd.server_close()
        except Exception:
            pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"


def find_free_port() -> int:
    """取一个当前空闲的端口（仅用于预填建议值）。

    只是「此刻空闲」：调用方真正绑定前，该端口可能已被别的程序抢走。
    """
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
