"""子进程统一入口：ArgumentList 逐项传参、shell=False、异步流式读、进程树清理。"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable, Iterable, Sequence

from ..core.log_bus import LogBus
from ..core.secret_masker import masker

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


@dataclass
class CommandResult:
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False
    cancelled: bool = False

    @property
    def text(self) -> str:
        return (self.stdout + "\n" + self.stderr).strip()

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out and not self.cancelled


class ProcessError(RuntimeError):
    """命令执行失败。"""


class ManagedProcess:
    """持有长运行 cloudflared 子进程与逐行读取线程。"""

    def __init__(
        self,
        popen: subprocess.Popen[str],
        log_bus: LogBus,
        label: str = "cloudflared",
        on_line: Callable[[str], None] | None = None,
    ) -> None:
        self.popen = popen
        self.log_bus = log_bus
        self.label = label
        self.on_line = on_line
        self._stopped = threading.Event()
        self._threads: list[threading.Thread] = []
        if popen.stdout is not None:
            self._threads.append(
                threading.Thread(target=self._pump, args=(popen.stdout,), daemon=True, name=f"{label}-stdout")
            )
        if popen.stderr is not None:
            self._threads.append(
                threading.Thread(target=self._pump, args=(popen.stderr,), daemon=True, name=f"{label}-stderr")
            )
        for thread in self._threads:
            thread.start()

    @property
    def pid(self) -> int:
        return self.popen.pid

    @property
    def running(self) -> bool:
        return self.popen.poll() is None

    def _pump(self, stream: Iterable[str]) -> None:
        try:
            for line in stream:
                if self._stopped.is_set():
                    break
                text = line.rstrip("\r\n")
                if not text:
                    continue
                self.log_bus.info(f"[{self.label}] {text}")
                if self.on_line:
                    try:
                        self.on_line(text)
                    except Exception:
                        pass
        except (OSError, ValueError):
            pass

    def stop(self, timeout: float = 4.0) -> None:
        if self.popen.poll() is not None:
            self._stopped.set()
            return
        try:
            self.popen.terminate()
        except OSError:
            pass
        deadline = time.monotonic() + timeout
        while self.popen.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        if self.popen.poll() is None:
            kill_process_tree(self.popen.pid)
            try:
                self.popen.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
        self._stopped.set()


def kill_process_tree(pid: int) -> None:
    """终止进程树（不使用 shell 字符串拼接）。"""
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(pid)],
            check=False,
            capture_output=True,
            creationflags=_CREATE_NO_WINDOW,
        )
        return
    try:
        os.killpg(os.getpgid(pid), signal.SIGKILL)
    except (OSError, ProcessLookupError):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


class ProcessRunner:
    def __init__(self, log_bus: LogBus) -> None:
        self.log_bus = log_bus

    @staticmethod
    def _popen(args: Sequence[str], *, capture: bool = True) -> subprocess.Popen[str]:
        if not args:
            raise ProcessError("命令为空")
        return subprocess.Popen(
            list(args),
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
            stderr=subprocess.PIPE if capture else subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=_CREATE_NO_WINDOW,
            start_new_session=sys.platform != "win32",
        )

    def run(
        self,
        args: Sequence[str],
        *,
        timeout: float = 60.0,
        cancel: threading.Event | None = None,
        log_cmd: bool = True,
    ) -> CommandResult:
        """同步执行命令并流式收集输出；超时或取消即终止进程树。"""
        safe_args = [masker.mask(a) for a in args]
        if log_cmd:
            self.log_bus.cmd("$ " + " ".join(safe_args))
        try:
            proc = self._popen(args)
        except OSError as exc:
            raise ProcessError(f"无法启动命令 {safe_args[0]}：{exc}") from exc

        out: list[str] = []
        err: list[str] = []

        def drain(stream, sink: list[str]) -> None:
            try:
                assert stream is not None
                for line in stream:
                    sink.append(line.rstrip("\r\n"))
            except (OSError, ValueError):
                pass

        threads = []
        if proc.stdout is not None:
            threads.append(threading.Thread(target=drain, args=(proc.stdout, out), daemon=True))
        if proc.stderr is not None:
            threads.append(threading.Thread(target=drain, args=(proc.stderr, err), daemon=True))
        for thread in threads:
            thread.start()

        deadline = time.monotonic() + timeout
        timed_out = False
        cancelled = False
        while proc.poll() is None:
            if cancel is not None and cancel.is_set():
                cancelled = True
                break
            if time.monotonic() >= deadline:
                timed_out = True
                break
            time.sleep(0.03)

        if cancelled or timed_out:
            kill_process_tree(proc.pid)
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
        else:
            try:
                proc.wait(timeout=max(1.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                timed_out = True
                kill_process_tree(proc.pid)

        for thread in threads:
            thread.join(timeout=1.0)
        return CommandResult(
            returncode=proc.returncode if proc.returncode is not None else -1,
            stdout="\n".join(out),
            stderr="\n".join(err),
            timed_out=timed_out,
            cancelled=cancelled,
        )

    def start(
        self,
        args: Sequence[str],
        *,
        label: str = "cloudflared",
        on_line: Callable[[str], None] | None = None,
    ) -> ManagedProcess:
        safe_args = [masker.mask(a) for a in args]
        self.log_bus.cmd("$ " + " ".join(safe_args))
        try:
            proc = self._popen(args)
        except OSError as exc:
            raise ProcessError(f"无法启动命令 {safe_args[0]}：{exc}") from exc
        return ManagedProcess(proc, self.log_bus, label=label, on_line=on_line)
