"""本地端口监听探测（零 UI 依赖）。

仅做 TCP connect 判断，不区分协议；用于启动隧道前提示用户本地服务是否就绪。
"""

from __future__ import annotations

import socket
from dataclasses import dataclass


@dataclass
class PortProbeResult:
    listening: bool
    detail: str


def probe_local_port(port: int, host: str = "127.0.0.1", timeout: float = 0.8) -> PortProbeResult:
    """探测 127.0.0.1:port 是否可连接。"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return PortProbeResult(True, f"127.0.0.1:{port} 可连接")
    except ConnectionRefusedError:
        return PortProbeResult(False, f"127.0.0.1:{port} 拒绝连接（端口无服务监听）")
    except socket.timeout:
        return PortProbeResult(False, f"127.0.0.1:{port} 连接超时（可能被防火墙拦截）")
    except OSError as exc:
        return PortProbeResult(False, f"127.0.0.1:{port} 探测失败：{exc}")
