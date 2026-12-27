"""单实例检测、唤起与接管。

锁路径固定为 `~/.cftunfun/app-<用户>.lock`（不使用 tempfile.gettempdir()——
PyInstaller 单文件 EXE 启动时会改写 TMP/TEMP 为本次解压目录，导致每次启动
锁路径不同、单实例检测失效）。

第二个实例启动时，先向已运行实例发送「activate」握手，读取对方的 PID 与实例名，
再由第二个实例弹窗让用户选择：
  * 重启当前实例（终止旧进程，接管为新实例）
  * 退出（只唤起已有窗口）
  * 保留两者（多开，仅本次，不接管锁）
"""

from __future__ import annotations

import getpass
import json
import os
import socket
import uuid
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QLockFile, QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

SOCKET_NAME = "cftunfun-single-instance"


def socket_name() -> str:
    """套接字名按当前用户区分，避免多用户/多配置目录互相抢占同名端点。"""
    return f"{SOCKET_NAME}-{getpass.getuser()}"
_NOTIFY_TIMEOUT_MS = 1500
_HANDSHAKE_TIMEOUT_MS = 1500


def lock_path() -> Path:
    """固定锁路径，与配置目录同级（~/.cftunfun/app-<user>.lock）。"""
    home = Path.home()
    base = home / ".cftunfun"
    user = getpass.getuser()
    return base / f"app-{user}.lock" if os.name == "nt" else base / "app.lock"


# 陈旧锁回收阈值：进程被强杀/断电后留下的锁，超过该时间且 PID 已不存在时
# 由 QLockFile 自动回收。设为 0 会让陈旧锁永久阻塞启动（实测踩到的坑）。
STALE_LOCK_SECONDS = 30


def _new_lock(path: Path) -> QLockFile:
    lock = QLockFile(str(path))
    lock.setStaleLockTime(STALE_LOCK_SECONDS * 1000)
    return lock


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

    @property
    def label(self) -> str:
        return f"{self.name}（PID：{self.pid}）"


class SingleInstance(QObject):
    """持有实例锁并提供与其它实例通信的本地套接字通道。"""

    activation_requested = Signal()
    shutdown_requested = Signal()  # 新实例要求本实例退出（接管）

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._lock: QLockFile | None = None
        self._server: QLocalServer | None = None
        self._sockets: list[QLocalSocket] = []
        self.is_primary = False
        self.name = instance_name()
        self._session = uuid.uuid4().hex[:8]
        self._port = 0

    # ---------- 抢占 / 接管 ----------
    def acquire(self) -> bool:
        """尝试成为主实例。返回 False 表示已有实例在运行（并已尝试唤起它）。"""
        path = lock_path()
        path.parent.mkdir(parents=True, exist_ok=True)

        lock = _new_lock(path)
        if not lock.tryLock(0):
            self._send_command("activate")
            return False

        self._lock = lock
        self.is_primary = True
        self._start_server()
        return True

    def query_running(self) -> RunningInstance | None:
        """询问已运行实例的 PID 与实例名；无响应返回 None。"""
        reply = self._send_command("whoami")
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
        )

    def request_activation(self) -> bool:
        """唤起已运行实例的窗口。"""
        return bool(self._send_command("activate"))

    def request_shutdown(self) -> bool:
        """要求已运行实例退出（供新实例接管）。"""
        return bool(self._send_command("shutdown"))

    def take_over(self) -> bool:
        """强制接管：等待旧实例释放锁后获取。"""
        import time

        path = lock_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        lock = _new_lock(path)
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            if lock.tryLock(0):
                self._lock = lock
                self.is_primary = True
                self._start_server()
                return True
            time.sleep(0.15)
        return False

    # ---------- 服务端 ----------
    def _start_server(self) -> None:
        server = QLocalServer(self)
        # 上一次崩溃可能残留套接字文件，先清理再监听
        QLocalServer.removeServer(socket_name())
        if not server.listen(socket_name()):
            return
        server.newConnection.connect(self._on_new_connection)
        self._server = server

    def _on_new_connection(self) -> None:
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            conn = self._server.nextPendingConnection()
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
                "exe": os.path.abspath(__import__("sys").executable),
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
    @staticmethod
    def _send_command(command: str) -> str:
        """向已运行实例发送命令并读取回复；连接失败返回空串。"""
        socket_ = QLocalSocket()
        socket_.connectToServer(socket_name())
        if not socket_.waitForConnected(_NOTIFY_TIMEOUT_MS):
            return ""
        socket_.write(command.encode("utf-8"))
        socket_.flush()
        socket_.waitForBytesWritten(_HANDSHAKE_TIMEOUT_MS)
        if command == "whoami":
            socket_.waitForReadyRead(_HANDSHAKE_TIMEOUT_MS)
            data = bytes(socket_.readAll()).decode("utf-8", "replace")
            socket_.disconnectFromServer()
            return data.strip()
        socket_.waitForReadyRead(_HANDSHAKE_TIMEOUT_MS)
        socket_.disconnectFromServer()
        return "ok"

    def release(self) -> None:
        """进程退出前释放锁与套接字。"""
        if self._server is not None:
            self._server.close()
            QLocalServer.removeServer(socket_name())
            self._server = None
        if self._lock is not None:
            self._lock.unlock()
            self._lock = None
        self.is_primary = False
