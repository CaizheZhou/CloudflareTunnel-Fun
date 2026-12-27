"""Qt 后台任务控制器：非阻塞执行、防重复点击、统一错误提示与取消。"""

from __future__ import annotations

import threading
from typing import Callable

from PySide6.QtCore import QObject, QThread, Signal

from ..core.models import OpState
from ..services.context import AppContext


class _CancelProxy:
    def __init__(self, op_cancel: threading.Event, global_cancel: threading.Event) -> None:
        self._op = op_cancel
        self._global = global_cancel

    def is_set(self) -> bool:
        return self._op.is_set() or self._global.is_set()


class _OperationThread(QThread):
    succeeded = Signal(object, object)
    failed = Signal(object, str)

    def __init__(
        self,
        op_state: OpState,
        func: Callable[[_CancelProxy], object],
        cancel: _CancelProxy,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.op_state = op_state
        self.func = func
        self.cancel = cancel
        self.op_cancel = cancel._op

    def run(self) -> None:
        try:
            result = self.func(self.cancel)
            self.succeeded.emit(self.op_state, result)
        except Exception as exc:
            self.failed.emit(self.op_state, str(exc))


class OperationController(QObject):
    """所有耗时操作经此执行；同一时刻只允许一个互斥操作（FR-22）。"""

    stateChanged = Signal(object)
    finished = Signal(object, bool)  # op_state, success
    rejected = Signal(object)  # 请求的操作因互斥锁被占用而未启动
    callback_failed = Signal(str)  # on_success/on_error 回调自身抛异常（结果已产生，但界面没更新）

    def __init__(self, ctx: AppContext, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._thread: _OperationThread | None = None
        self._op_cancel: threading.Event | None = None

    @property
    def state(self) -> OpState:
        return self.ctx.op_state

    def is_busy(self) -> bool:
        return self.ctx.is_busy()

    def run(
        self,
        op_state: OpState,
        func: Callable[[_CancelProxy], object],
        *,
        on_success: Callable[[object], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> bool:
        if not self.ctx.state_lock.acquire(blocking=False):
            self.ctx.log_bus.warn("操作进行中，已忽略重复点击")
            # 通知界面恢复按钮，否则禁用态会永久保留。
            # 先发 rejected（供需要定制提示的页面使用），再重发一次当前状态，
            # 让所有订阅 stateChanged 的页面按真实状态重算按钮可用性。
            self.rejected.emit(op_state)
            self.stateChanged.emit(self.ctx.op_state)
            return False
        self.ctx.set_state(op_state)
        self.stateChanged.emit(op_state)
        op_cancel = threading.Event()
        self._op_cancel = op_cancel
        cancel = _CancelProxy(op_cancel, self.ctx.global_cancel)
        thread = _OperationThread(op_state, func, cancel, self)
        self._thread = thread

        def _done(_state: OpState, result: object) -> None:
            self._release()
            self.finished.emit(_state, True)
            if on_success:
                try:
                    on_success(result)
                except Exception as exc:
                    # 任务本身成功，但界面更新代码崩了。只写日志会让用户看到
                    # 「什么都没发生」——v1.3.0~v1.4.4 的更新对话框就因此一直
                    # 静默失败（回调读错字段名）。这里同时发出信号，供上层提示。
                    detail = f"操作已完成，但界面更新失败：{exc}"
                    self.ctx.log_bus.error(f"结果处理异常：{exc}")
                    self.callback_failed.emit(detail)

        def _fail(_state: OpState, message: str) -> None:
            self.ctx.log_bus.error(message)
            self._release()
            self.finished.emit(_state, False)
            if on_error:
                try:
                    on_error(message)
                except Exception as exc:
                    self.ctx.log_bus.error(f"错误处理回调异常：{exc}")
                    self.callback_failed.emit(f"错误处理回调异常：{exc}")

        thread.succeeded.connect(_done)
        thread.failed.connect(_fail)
        thread.finished.connect(lambda: setattr(self, "_thread", None))
        thread.start()
        return True

    def _release(self) -> None:
        try:
            self.ctx.set_state(OpState.IDLE)
            self.stateChanged.emit(OpState.IDLE)
        finally:
            try:
                self.ctx.state_lock.release()
            except RuntimeError:
                pass

    def shutdown(self, timeout_ms: int = 3000) -> None:
        self.ctx.global_cancel.set()
        thread = self._thread
        if thread is not None and thread.isRunning():
            thread.wait(timeout_ms)
