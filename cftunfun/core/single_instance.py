"""单实例检测与唤起。

锁路径固定为 `~/.cftunfun/app.lock`（不使用 tempfile.gettempdir()——PyInstaller
单文件 EXE 启动时会改写 TMP/TEMP 为本次解压目录，导致每次启动锁路径不同、单实例
检测失效）。

第二个实例启动时通过本地套接字通知已运行实例把主窗口唤到前台，而不是弹「已在运行」
对话框。
"""

from __future__ import annotations

import getpass
import os
from pathlib import Path

from PySide6.QtCore import QLockFile, QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

SOCKET_NAME = "cftunfun-single-instance"
_NOTIFY_TIMEOUT_MS = 1200


def lock_path() -> Path:
    """固定锁路径，与 cloudflared 配置目录同级（~/.cftunfun/app.lock）。"""
    home = Path.home()
    base = home / ".cftunfun"
    # 多用户同一台机器时按用户隔离（POSIX 的 home 已隔离，Windows 同 home 概率低但仍加固）
    user = getpass.getuser()
    return base / f"app-{user}.lock" if os.name == "nt" else base / "app.lock"


class SingleInstance(QObject):
    """持有实例锁并提供「唤起已有窗口」的本地套接字通道。"""

    activation_requested = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._lock: QLockFile | None = None
        self._server: QLocalServer | None = None
        self._sockets: list[QLocalSocket] = []
        self.is_primary = False

    def acquire(self) -> bool:
        """尝试成为主实例。返回 False 表示已有实例在运行（并已通知其唤起窗口）。"""
        path = lock_path()
        path.parent.mkdir(parents=True, exist_ok=True)

        lock = QLockFile(str(path))
        # staleLockTime 默认 30s；QLockFile 会校验 PID，进程已退出时自动回收
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            self._request_activation()
            return False

        self._lock = lock
        self.is_primary = True
        self._start_server()
        return True

    def _start_server(self) -> None:
        server = QLocalServer(self)
        # 上一次崩溃可能残留套接字文件，先清理再监听
        QLocalServer.removeServer(SOCKET_NAME)
        if not server.listen(SOCKET_NAME):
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
            conn.readyRead.connect(lambda c=conn: self._drain(c))
            conn.disconnected.connect(lambda c=conn: self._forget(c))
            self.activation_requested.emit()

    def _drain(self, conn: QLocalSocket) -> None:
        conn.readAll()

    def _forget(self, conn: QLocalSocket) -> None:
        if conn in self._sockets:
            self._sockets.remove(conn)
        conn.deleteLater()

    @staticmethod
    def _request_activation() -> None:
        """通知已运行实例唤起窗口；连接失败说明对方正在退出，忽略即可。"""
        socket = QLocalSocket()
        socket.connectToServer(SOCKET_NAME)
        if socket.waitForConnected(_NOTIFY_TIMEOUT_MS):
            socket.write(b"activate")
            socket.flush()
            socket.waitForBytesWritten(_NOTIFY_TIMEOUT_MS)
            socket.disconnectFromServer()

    def release(self) -> None:
        """进程退出前释放锁与套接字。"""
        if self._server is not None:
            self._server.close()
            QLocalServer.removeServer(SOCKET_NAME)
            self._server = None
        if self._lock is not None:
            self._lock.unlock()
            self._lock = None
        self.is_primary = False
