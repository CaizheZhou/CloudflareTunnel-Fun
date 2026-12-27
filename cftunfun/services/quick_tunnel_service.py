"""快速隧道启停与 trycloudflare.com 地址解析（FR-07 ~ FR-09，CR-01/CR-02）。"""

from __future__ import annotations

import threading
import time
from typing import Callable

from ..core.port_probe import probe_local_port
from ..core.validators import extract_quick_url, validate_host_header, validate_port
from ..infra.process_runner import ManagedProcess, ProcessError
from .context import AppContext


class QuickTunnelService:
    def __init__(self, ctx: AppContext) -> None:
        self.ctx = ctx

    def start(
        self,
        port_value: object,
        host_value: object,
        cancel: threading.Event | None = None,
        on_url: Callable[[str], None] | None = None,
    ) -> str:
        port = validate_port(port_value, default=8088)
        host = validate_host_header(host_value)
        binary = self.ctx.require_binary()
        self.ctx.cli.ensure_capabilities(self.ctx.binary_status, require_host_header=bool(host))
        # 启动前预检本地端口：无监听时提前给出可读提示，而不是等 cloudflared 超时
        if self.ctx.settings.get("check_port_before_start"):
            probe = probe_local_port(port)
            if probe.listening:
                self.ctx.log_bus.info(f"端口预检通过：{probe.detail}")
            else:
                self.ctx.log_bus.warn(f"端口预检未通过：{probe.detail}；仍按用户操作继续启动")
        args = self.ctx.cli.quick_tunnel_args(port, host)
        self.ctx.log_bus.info(f"启动快速隧道 → 本地端口 {port}" + (f"，Host 头 {host}" if host else ""))

        url_holder: list[str] = []
        url_event = threading.Event()

        def on_line(line: str) -> None:
            found = extract_quick_url(line)
            if found and not url_event.is_set():
                url_holder.append(found)
                url_event.set()
                self.ctx.log_bus.ok(f"临时公网地址：{found}")
                if on_url:
                    try:
                        on_url(found)
                    except Exception:
                        pass

        proc: ManagedProcess = self.ctx.cli.start_process(binary, args, label="quick-tunnel", on_line=on_line)
        self.ctx.quick_process = proc
        self.ctx.quick_url = ""

        deadline = time.monotonic() + 35.0
        while not url_event.is_set():
            if cancel is not None and cancel.is_set():
                proc.stop()
                self.ctx.quick_process = None
                raise RuntimeError("启动已取消")
            if not proc.running:
                break
            if time.monotonic() >= deadline:
                break
            time.sleep(0.08)

        if url_event.is_set():
            url = url_holder[0]
            self.ctx.quick_url = url
            return url

        proc.stop()
        self.ctx.quick_process = None
        self.ctx.quick_url = ""
        reason = "超时未解析出 trycloudflare.com 临时地址"
        if not proc.running:
            reason = f"cloudflared 进程提前退出（退出码 {proc.popen.returncode}）"
        self.ctx.log_bus.error(
            f"快速隧道启动失败：{reason}。"
            f"程序不会替你启动本地 HTTP 服务，请确认 {port} 端口已有服务监听"
        )
        raise ProcessError(f"{reason}；请确认本地 {port} 端口已有 HTTP 服务监听（程序不会替你启动本地服务）")

    def stop(self) -> None:
        proc = self.ctx.quick_process
        if proc is None:
            self.ctx.quick_url = ""
            self.ctx.log_bus.warn("快速隧道已停止或未运行")
            return
        self.ctx.log_bus.info("正在停止快速隧道 ...")
        proc.stop()
        self.ctx.quick_process = None
        self.ctx.quick_url = ""
        self.ctx.log_bus.ok("快速隧道已停止，临时地址已失效")
