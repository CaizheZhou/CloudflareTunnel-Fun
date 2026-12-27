"""单实例检测、唤起与接管（跨版本兼容）。

## 为什么要兼容多套路径

历史版本用过不同的锁路径与套接字名，如果不全部检查，混跑时检测会失效：

| 版本 | 锁路径 | 套接字名 |
| --- | --- | --- |
| v1.1.x | `%TEMP%/cftunfun-app.lock` | 无（只有 QMessageBox） |
| v1.2.x–v1.3.x | `~/.cftunfun/app.lock` | `cftunfun-single-instance` |
| v1.4.0+ | `~/.cftunfun/app-<用户>.lock` | `cftunfun-single-instance-<用户>` |

实测问题：v1.3.2 与 v1.4.1 同时启动时互相看不见，可以同时开两个窗口。

因此本模块：
  1. 依次尝试**所有**历史锁路径，任何一个被占用即视为「已有实例」；
  2. 依次尝试**所有**历史套接字名做握手（whoami / activate / shutdown）；
  3. 成为主实例时，在全部路径上都持锁、在全部套接字名上监听，
     这样无论用户下次启动哪个版本都能被检测到。

第二个实例启动时，先向已运行实例握手读取 PID 与实例名，再由第二个实例弹窗
让用户选择：
  * 重启当前实例（终止旧进程，接管为新实例）
  * 退出（只唤起已有窗口）

不支持「保留两者」——单实例是本程序的明确约束。
"""

from __future__ import annotations

import getpass
import json
import os
import socket
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QLockFile, QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

# 当前版本的套接字名前缀（带用户后缀，见 socket_names()）
SOCKET_NAME = "cftunfun-single-instance"

_NOTIFY_TIMEOUT_MS = 1500
_HANDSHAKE_TIMEOUT_MS = 1500

# 陈旧锁回收阈值：进程被强杀/断电后留下的锁，超过该时间且 PID 已不存在时
# 由 QLockFile 自动回收。设为 0 会让陈旧锁永久阻塞启动（实测踩到的坑）。
STALE_LOCK_SECONDS = 30


def _user() -> str:
    try:
        return getpass.getuser()
    except Exception:
        return "default"


def lock_paths() -> list[Path]:
    """所有历史版本用过的锁路径（当前版本优先）。

    顺序即尝试顺序；第一个可用的会被本实例持有，其余若被占用也视为
    「已有实例在运行」。
    """
    home = Path.home()
    user = _user()
    paths: list[Path] = []
    # 当前版本
    if os.name == "nt":
        paths.append(home / ".cftunfun" / f"app-{user}.lock")
    else:
        paths.append(home / ".cftunfun" / "app.lock")
    # v1.2.x ~ v1.3.x（POSIX 与 Windows 都用 app.lock）
    paths.append(home / ".cftunfun" / "app.lock")
    # v1.1.x：临时目录。PyInstaller 单文件会改写 TMP/TEMP，故该路径对新版不可靠，
    # 但仍需检查——用户可能正跑着旧版 EXE。
    try:
        paths.append(Path(tempfile.gettempdir()) / "cftunfun-app.lock")
    except Exception:
        pass
    # 去重并保持顺序
    seen: set[str] = set()
    unique: list[Path] = []
    for path in paths:
        key = str(path).lower()
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def lock_path() -> Path:
    """当前版本使用的首选锁路径。"""
    return lock_paths()[0]


def socket_names() -> list[str]:
    """所有历史版本用过的套接字名（当前版本优先）。"""
    user = _user()
    names = [f"{SOCKET_NAME}-{user}", SOCKET_NAME]
    seen: set[str] = set()
    unique: list[str] = []
    for name in names:
        if name not in seen:
            seen.add(name)
            unique.append(name)
    return unique


def socket_name() -> str:
    """当前版本使用的首选套接字名。"""
    return socket_names()[0]


def instance_name() -> str:
    """本进程的实例名：<主机名>-<pid>，便于用户在弹窗里辨认。"""
    return f"{socket.gethostname()}-{os.getpid()}"


@dataclass
class RunningInstance:
    """已运行实例的握手信息。"""

    pid: int
    name: str
    exe: str = ""
    version: str = ""
    endpoint: str = ""  # 回复来自哪个套接字名，用于定向发送 shutdown

    @property
    def label(self) -> str:
        return f"{self.name}（PID：{self.pid}）"


def _new_lock(path: Path) -> QLockFile:
    lock = QLockFile(str(path))
    lock.setStaleLockTime(STALE_LOCK_SECONDS * 1000)
    return lock


class SingleInstance(QObject):
    """持有实例锁并提供与其它实例通信的本地套接字通道。"""

    activation_requested = Signal()
    shutdown_requested = Signal()  # 新实例要求本实例退出（接管）

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._locks: list[QLockFile] = []
        self._servers: list[QLocalServer] = []
        self._sockets: list[QLocalSocket] = []
        self.is_primary = False
        self.name = instance_name()

    # ---------- 抢占 / 接管 ----------
    def _try_acquire_all(self) -> tuple[bool, Path | None]:
        """尝试在全部历史路径上持锁。

        返回 (是否全部成功, 第一个失败的路径)。任一失败说明已有实例在跑。
        """
        acquired: list[QLockFile] = []
        for path in lock_paths():
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
            except OSError:
                # 目录不可写（权限/只读盘）时跳过该路径，不阻断启动
                continue
            lock = _new_lock(path)
            if lock.tryLock(0):
                acquired.append(lock)
            else:
                for held in acquired:
                    held.unlock()
                return False, path
        self._locks = acquired
        return True, None

    def acquire(self) -> bool:
        """尝试成为主实例。返回 False 表示已有实例在运行（并已尝试唤起它）。"""
        ok, _busy_path = self._try_acquire_all()
        if not ok:
            self.request_activation()
            return False
        self.is_primary = True
        self._start_servers()
        return True

    def query_running(self) -> RunningInstance | None:
        """询问已运行实例的 PID 与实例名；无响应返回 None。"""
        reply, endpoint = self._send_command("whoami")
        if not reply:
            return None
        try:
            data = json.loads(reply)
        except ValueError:
            return None
        if not isinstance(data, dict) or "pid" not in data:
            return None
        return RunningInstance(
            pid=int(data.get("pid", 0)),
            name=str(data.get("name", "")),
            exe=str(data.get("exe", "")),
            version=str(data.get("version", "")),
            endpoint=endpoint,
        )

    def request_activation(self) -> bool:
        """唤起已运行实例的窗口（向所有历史端点广播）。"""
        hit = False
        for name in socket_names():
            reply, _ = self._send_command("activate", endpoint=name)
            hit = hit or bool(reply)
        return hit

    def request_shutdown(self, endpoint: str = "") -> bool:
        """要求已运行实例退出（供新实例接管）。"""
        if endpoint:
            reply, _ = self._send_command("shutdown", endpoint=endpoint)
            return bool(reply)
        hit = False
        for name in socket_names():
            reply, _ = self._send_command("shutdown", endpoint=name)
            hit = hit or bool(reply)
        return hit

    def take_over(self) -> bool:
        """强制接管：等待旧实例释放锁后获取全部路径。"""
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            ok, _ = self._try_acquire_all()
            if ok:
                self.is_primary = True
                self._start_servers()
                return True
            time.sleep(0.15)
        return False

    # ---------- 服务端 ----------
    def _start_servers(self) -> None:
        for name in socket_names():
            server = QLocalServer(self)
            # 上一次崩溃可能残留套接字文件，先清理再监听
            QLocalServer.removeServer(name)
            if not server.listen(name):
                server.deleteLater()
                continue
            server.newConnection.connect(lambda s=server: self._on_new_connection(s))
            self._servers.append(server)

    def _on_new_connection(self, server: QLocalServer) -> None:
        while server.hasPendingConnections():
            conn = server.nextPendingConnection()
            if conn is None:
                break
            self._sockets.append(conn)
            conn.readyRead.connect(lambda c=conn: self._on_command(c))
            conn.disconnected.connect(lambda c=conn: self._forget(c))

    def _on_command(self, conn: QLocalSocket) -> None:
        payload = bytes(conn.readAll()).decode("utf-8", "replace").strip()
        if payload == "whoami":
            from .. import __version__

            info = {
                "pid": os.getpid(),
                "name": self.name,
                "exe": os.path.abspath(sys.executable),
                "version": __version__,
            }
            conn.write(json.dumps(info, ensure_ascii=False).encode("utf-8"))
            conn.flush()
        elif payload == "shutdown":
            conn.write(b"bye")
            conn.flush()
            self.shutdown_requested.emit()
        else:
            # 兼容旧客户端的空载荷握手：当作「唤起窗口」
            conn.write(b"ok")
            conn.flush()
            self.activation_requested.emit()

    def _forget(self, conn: QLocalSocket) -> None:
        if conn in self._sockets:
            self._sockets.remove(conn)
        conn.deleteLater()

    # ---------- 客户端 ----------
    def _send_command(self, command: str, endpoint: str = "") -> tuple[str, str]:
        """向已运行实例发送命令并读取回复。

        返回 (回复内容, 实际连上的端点名)；连不上返回 ("", "")。
        """
        candidates = [endpoint] if endpoint else socket_names()
        for name in candidates:
            socket_ = QLocalSocket()
            socket_.connectToServer(name)
            if not socket_.waitForConnected(_NOTIFY_TIMEOUT_MS):
                socket_.abort()
                continue
            socket_.write(command.encode("utf-8"))
            socket_.flush()
            socket_.waitForBytesWritten(_HANDSHAKE_TIMEOUT_MS)
            socket_.waitForReadyRead(_HANDSHAKE_TIMEOUT_MS)
            data = bytes(socket_.readAll()).decode("utf-8", "replace").strip()
            socket_.disconnectFromServer()
            if data:
                return data, name
        return "", ""

    def release(self) -> None:
        """进程退出前释放锁与套接字。"""
        for server in self._servers:
            name = server.serverName()
            server.close()
            if name:
                QLocalServer.removeServer(name)
        self._servers = []
        for lock in self._locks:
            lock.unlock()
        self._locks = []
        self.is_primary = False
