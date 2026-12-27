"""cloudflared CLI 封装：检测、能力探测、安装、隧道命令与 config.yml（CR-01 / CR-02 / 4.4）。"""

from __future__ import annotations

import os
import platform
import re
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from typing import Callable

import requests

from ..core import platform_info
from ..core.log_bus import LogBus
from ..core.models import BinaryStatus, Capabilities
from ..core.platform_paths import PlatformPaths, tighten_file
from ..core.secret_masker import masker
from ..core.validators import extract_uuid
from .process_runner import CommandResult, ManagedProcess, ProcessError, ProcessRunner

_VERSION_RE = re.compile(r"\b\d{4}\.\d+\.\d+\b")


class CapabilityError(RuntimeError):
    """能力探测失败或不支持所需参数（CR-02，绝不静默降级）。"""


class CloudflaredCli:
    def __init__(self, runner: ProcessRunner, paths: PlatformPaths, log_bus: LogBus) -> None:
        self.runner = runner
        self.paths = paths
        self.log_bus = log_bus
        self._cap_cache: dict[tuple[str, str], Capabilities] = {}

    def _run(
        self,
        binary: str,
        args: list[str],
        *,
        timeout: float = 60.0,
        cancel: threading.Event | None = None,
        log_cmd: bool = True,
    ) -> CommandResult:
        return self.runner.run([binary, *args], timeout=timeout, cancel=cancel, log_cmd=log_cmd)

    def _probe_capabilities(self, binary: str, version: str) -> Capabilities:
        key = (binary, version)
        if key in self._cap_cache:
            return self._cap_cache[key]
        result = self._run(binary, ["tunnel", "help"], timeout=5.0, log_cmd=False)
        text = (result.stdout + "\n" + result.stderr) if result.ok else ""
        if not text.strip():
            result = self._run(binary, ["tunnel", "--help"], timeout=5.0, log_cmd=False)
            text = (result.stdout + "\n" + result.stderr) if result.ok else ""
        if not text.strip():
            caps = Capabilities(probed=False, error=(result.stderr or "能力探测命令无有效输出").strip())
            self.log_bus.warn(f"cloudflared 能力探测失败：{caps.error}")
        else:
            # 部分版本将 --protocol 等参数作为隐藏 flag 接受但不在 help 中列出，
            # 用「带参数 --help 是否报 flag provided but not defined」做二次确认，避免误判。
            def accepts_flag(flag: str, value: str) -> bool:
                check = self._run(binary, ["tunnel", flag, value, "--url", "http://localhost:1", "--help"], timeout=5.0, log_cmd=False)
                combined = (check.stdout + "\n" + check.stderr).lower()
                return "flag provided but not defined" not in combined

            caps = Capabilities(
                http_host_header=bool(re.search(r"--http-host-header\b", text)),
                edge_ip_version=bool(re.search(r"--edge-ip-version\b", text)) or accepts_flag("--edge-ip-version", "4"),
                protocol=bool(re.search(r"--protocol\b", text)) or accepts_flag("--protocol", "http2"),
                probed=True,
            )
            self.log_bus.info(
                "能力探测：--http-host-header="
                f"{caps.http_host_header}, --edge-ip-version={caps.edge_ip_version}, --protocol={caps.protocol}"
            )
        self._cap_cache[key] = caps
        return caps

    def detect(self, *, cancel: threading.Event | None = None) -> BinaryStatus:
        """PATH + 常见位置检测、版本查询、能力探测（FR-02/03，CR-02）。"""
        binary = self.paths.resolve_in_path()
        if not binary:
            for candidate in self.paths.common_locations():
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    binary = str(candidate)
                    break
        if not binary:
            status = BinaryStatus(found=False, error="PATH 与常见安装位置均未找到 cloudflared")
            self.log_bus.warn(status.error + "，可点击底部「一键安装」")
            return status

        result = self._run(binary, ["--version"], timeout=10.0, cancel=cancel)
        version = ""
        if result.ok:
            match = _VERSION_RE.search(result.stdout + result.stderr)
            version = match.group(0) if match else (result.stdout + result.stderr).strip().splitlines()[0]
        else:
            error = (result.stderr or result.stdout or "版本查询失败").strip()
            status = BinaryStatus(found=True, path=binary, version="", error=error)
            self.log_bus.warn(f"已找到 cloudflared（{binary}），但版本查询失败：{error}")
            return status

        caps = self._probe_capabilities(binary, version)
        status = BinaryStatus(found=True, path=binary, version=version, capabilities=caps)
        self.log_bus.ok(f"已检测到 cloudflared · {version} · {binary}")
        return status

    def fetch_latest_version(self, *, cancel: threading.Event | None = None) -> str:
        """查询官方 cloudflared 最新版本号（走与程序更新相同的通道选择）。

        失败时抛异常由调用方记录；不猜测版本号。
        """
        from .net_probe import probe_channels, resolve_url

        choice = probe_channels(cancel=cancel)
        if not choice.available:
            raise CapabilityError(choice.reason)
        url = resolve_url(
            "https://api.github.com/repos/cloudflare/cloudflared/releases/latest",
            choice.use_mirror,
            choice.mirror_prefix,
        )
        self.log_bus.info(f"查询 cloudflared 最新版本（{choice.channel_name}）")
        try:
            response = requests.get(url, timeout=(6.0, 20.0))
        except requests.exceptions.RequestException as exc:
            raise CapabilityError(f"最新版本查询失败：{masker.mask(str(exc))}") from exc
        try:
            if response.status_code != 200:
                raise CapabilityError(f"最新版本查询失败：HTTP {response.status_code}")
            data = response.json()
        except ValueError as exc:
            raise CapabilityError("最新版本响应不是合法 JSON") from exc
        finally:
            response.close()
        tag = str(data.get("tag_name", "") if isinstance(data, dict) else "").strip()
        match = _VERSION_RE.search(tag)
        if not match:
            raise CapabilityError(f"无法从 tag 解析版本号：{tag!r}")
        return match.group(0)

    def ensure_capabilities(self, status: BinaryStatus, *, require_host_header: bool = False) -> None:
        """快速隧道启动门禁：能力缺失或探测失败明确报错，绝不静默丢弃参数（CR-02）。"""
        caps = status.capabilities
        version = status.version or "未知版本"
        if require_host_header and (not caps.probed or not caps.http_host_header):
            reason = caps.error or "探测未发现该参数"
            raise CapabilityError(
                f"当前 cloudflared（版本 {version}）不支持 --http-host-header，无法应用 Host 请求头"
                f"（{reason}）；请升级 cloudflared 或清空 Host 头后重试"
            )
        for flag, enabled in (
            ("--edge-ip-version", caps.edge_ip_version),
            ("--protocol", caps.protocol),
        ):
            if not caps.probed or not enabled:
                reason = caps.error or "探测未发现该参数"
                raise CapabilityError(
                    f"当前 cloudflared（版本 {version}）不支持默认优化参数 {flag}（{reason}）；"
                    "请升级 cloudflared 后重试，程序不会静默丢弃优化参数"
                )

    def quick_tunnel_args(
        self,
        port: int,
        host_header: str = "",
        *,
        ipv4: bool = True,
        http2: bool = True,
    ) -> list[str]:
        args = [
            "tunnel",
            "--url",
            f"http://localhost:{port}",
            "--edge-ip-version",
            "4",
            "--protocol",
            "http2",
        ]
        if host_header:
            args.extend(["--http-host-header", host_header])
        return args

    def start_process(
        self,
        binary: str,
        args: list[str],
        *,
        label: str = "cloudflared",
        on_line: Callable[[str], None] | None = None,
    ) -> ManagedProcess:
        return self.runner.start([binary, *args], label=label, on_line=on_line)

    def login(self, binary: str, *, cancel: threading.Event | None = None) -> CommandResult:
        return self._run(binary, ["tunnel", "login"], timeout=300.0, cancel=cancel)

    def create_tunnel(self, binary: str, name: str, *, cancel: threading.Event | None = None) -> str:
        result = self._run(binary, ["tunnel", "create", name], timeout=90.0, cancel=cancel)
        if not result.ok:
            raise ProcessError(result.text or f"cloudflared tunnel create {name} 失败")
        self.log_bus.info(result.text)
        return extract_uuid(result.text)

    def list_tunnels(self, binary: str, *, cancel: threading.Event | None = None) -> CommandResult:
        return self._run(binary, ["tunnel", "list"], timeout=45.0, cancel=cancel)

    def delete_tunnel(self, binary: str, target: str, *, cancel: threading.Event | None = None) -> CommandResult:
        return self._run(binary, ["tunnel", "delete", target], timeout=90.0, cancel=cancel)

    def run_named_tunnel(
        self,
        binary: str,
        name: str,
        *,
        on_line: Callable[[str], None] | None = None,
    ) -> ManagedProcess:
        return self.start_process(binary, ["tunnel", "run", name], label=f"tunnel:{name}", on_line=on_line)

    def install_service(
        self,
        binary: str,
        config_path: Path,
        *,
        cancel: threading.Event | None = None,
    ) -> CommandResult:
        return self._run(
            binary,
            ["--config", str(config_path), "service", "install"],
            timeout=120.0,
            cancel=cancel,
        )

    def write_config(
        self,
        uuid: str,
        domain: str,
        local_port: int,
        host_header: str = "",
    ) -> Path:
        """生成 ~/.cloudflared/config.yml；已存在先备份（4.2 / 风险 11）。"""
        self.paths.ensure_dirs()
        cred_file = (self.paths.cloudflared_dir / f"{uuid}.json").resolve()
        config_path = self.paths.cloudflared_config_path
        if config_path.exists():
            backup = config_path.with_name(
                f"config.yml.bak-{__import__('datetime').datetime.now():%Y%m%d-%H%M%S}"
            )
            shutil.copy2(config_path, backup)
            self.log_bus.warn(f"已有 config.yml，已备份至 {backup}")

        def scalar(value: str) -> str:
            value = value.replace("\\", "\\\\").replace('"', '\\"')
            return f'"{value}"' if any(c in value for c in ' :#{}[],&*?|<>=!%@`"\'') or value.startswith("-") else value

        lines = [
            f"tunnel: {uuid}",
            f"credentials-file: {scalar(cred_file.as_posix())}",
            "",
            "ingress:",
            f"  - hostname: {scalar(domain)}",
            f"    service: http://localhost:{local_port}",
        ]
        if host_header:
            lines.append("    originRequest:")
            lines.append(f"      httpHostHeader: {scalar(host_header)}")
        lines.append("  - service: http_status:404")
        lines.append("")
        tmp_fd, tmp_name = tempfile.mkstemp(prefix=".config-", suffix=".yml", dir=str(config_path.parent))
        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write("\n".join(lines))
                handle.flush()
                os.fsync(handle.fileno())
            tighten_file(Path(tmp_name))
            os.replace(tmp_name, config_path)
        finally:
            if os.path.exists(tmp_name):
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
        self.log_bus.ok(f"已生成配置：{config_path}")
        return config_path

    def install(self, *, cancel: threading.Event | None = None) -> None:
        """按平台一键安装 cloudflared（FR-04~06）。"""
        system = sys.platform
        if system == "win32":
            self._install_windows(cancel=cancel)
        elif system == "darwin":
            self._install_macos(cancel=cancel)
        else:
            self._install_linux(cancel=cancel)

    def _install_windows(self, *, cancel: threading.Event | None = None) -> None:
        winget = shutil.which("winget")
        if winget:
            self.log_bus.info("尝试使用 winget 安装 cloudflared ...")
            result = self.runner.run(
                [
                    winget,
                    "install",
                    "--id",
                    "Cloudflare.cloudflared",
                    "--exact",
                    "--accept-source-agreements",
                    "--accept-package-agreements",
                ],
                timeout=300.0,
                cancel=cancel,
            )
            if result.ok:
                self.log_bus.ok("winget 安装完成")
                return
            self.log_bus.warn("winget 安装失败，回退下载官方 Windows 二进制 ...")
        info = platform_info.current()
        self._download_for_platform(info, self.paths.bin_dir / "cloudflared.exe", cancel=cancel)

    def _install_macos(self, *, cancel: threading.Event | None = None) -> None:
        brew = shutil.which("brew")
        if not brew:
            raise ProcessError("未检测到 Homebrew，请先安装 Homebrew 或手动安装 cloudflared")
        result = self.runner.run(
            [brew, "install", "cloudflare/cloudflare/cloudflared"],
            timeout=300.0,
            cancel=cancel,
        )
        if not result.ok:
            raise ProcessError(result.text or "Homebrew 安装 cloudflared 失败")
        self.log_bus.ok("Homebrew 安装完成")

    def _install_linux(self, *, cancel: threading.Event | None = None) -> None:
        machine = platform.machine().lower()
        info = platform_info.current()
        if info.arch == platform_info.ARCH_UNKNOWN:
            # armv7l 等 32 位 ARM 走官方 armhf 包
            if machine in ("armv7l", "armv6l"):
                arch = "armhf"
            else:
                raise ProcessError(f"当前架构 {machine} 无对应的官方 cloudflared 二进制")
        else:
            arch = info.cloudflared_arch
        target = self.paths.home / ".local" / "bin" / "cloudflared"
        # 只有 armv7l 这类镜像里没有的架构才需要 fallback_arch；
        # 常规架构交给镜像清单决定资产名。
        fallback = arch if info.arch == platform_info.ARCH_UNKNOWN else ""
        self._download_for_platform(info, target, cancel=cancel, fallback_arch=fallback)
        os.chmod(target, 0o755)

    def _download_for_platform(
        self,
        info,
        target: Path,
        *,
        cancel: threading.Event | None = None,
        fallback_arch: str = "",
    ) -> None:
        """下载当前平台的 cloudflared：本仓库镜像优先，官方兜底。

        镜像带 SHA256 与大小，下载后强制校验——第三方镜像不可信，
        必须确认拿到的是官方二进制。
        """
        from .cloudflared_mirror import CloudflaredMirror

        asset = CloudflaredMirror(self.log_bus).pick(info, cancel)
        self.log_bus.info(f"cloudflared 来源：{asset.source} · {asset.name}")
        if asset.source == "official" and fallback_arch:
            # 官方只有 armhf 这类名字，按调用方给的架构重新拼 URL
            name = f"cloudflared-{info.os_name}-{fallback_arch}"
            if info.os_name == "windows":
                name += ".exe"
            asset.url = f"https://github.com/cloudflare/cloudflared/releases/latest/download/{name}"
        self._download_binary(
            asset.url,
            target,
            cancel=cancel,
            expected_size=asset.size,
            expected_sha256=asset.sha256,
        )

    def _download_binary(
        self,
        url: str,
        target: Path,
        *,
        cancel: threading.Event | None = None,
        expected_size: int = 0,
        expected_sha256: str = "",
    ) -> None:
        """下载二进制并（在给了期望值时）强制校验大小与 SHA256。

        镜像清单提供 size / sha256；第三方镜像不可信，校验不通过即拒绝安装。
        官方兜底路径没有哈希可对，只做大小 > 0 的检查。
        """
        if not url.startswith("https://"):
            raise ProcessError("仅允许通过 HTTPS 下载官方二进制")
        # 必须走通道选择：直连 github.com 在国内被 TLS 拦截，而本函数原先
        # 直接 requests.get(url)，导致「一键更新网关」永远失败。实测两个
        # 镜像都能正确返回二进制（56 MB，Content-Length 一致）。
        from .net_probe import probe_channels, resolve_url

        try:
            choice = probe_channels(cancel=cancel)
        except Exception as exc:
            self.log_bus.warn(f"下载通道探测失败（{exc}），尝试直连")
            choice = None

        if choice is not None and choice.available:
            attempts = [
                resolve_url(url, choice.use_mirror, choice.mirror_prefix),
            ]
            # 首选失败时用另一个通道兜底，而不是直接放弃
            for use_mirror, prefix in ((not choice.use_mirror, None), (True, None)):
                candidate = resolve_url(url, use_mirror, prefix)
                if candidate not in attempts:
                    attempts.append(candidate)
            self.log_bus.info(f"下载通道：{choice.channel_name}")
        else:
            attempts = [resolve_url(url, True, None)]
            self.log_bus.info("下载通道：加速镜像（直连不可用）")

        last_error = ""
        for index, candidate in enumerate(attempts):
            self.log_bus.info(f"下载官方二进制：{candidate}")
            try:
                self._stream_to(candidate, target, cancel=cancel)
                self._verify_download(target, expected_size, expected_sha256)
                self.log_bus.ok(f"已安装 cloudflared 至 {target}")
                return
            except (ProcessError, requests.exceptions.RequestException) as exc:
                last_error = str(exc)
                if index + 1 < len(attempts):
                    self.log_bus.warn(f"该通道失败（{last_error}），切换下一个通道")
        raise ProcessError(f"下载失败：{last_error}")

    def _verify_download(self, target: Path, expected_size: int, expected_sha256: str) -> None:
        """校验下载结果；不通过就删除文件并抛错，绝不留下坏二进制。"""
        import hashlib

        try:
            size = target.stat().st_size
        except OSError as exc:
            raise ProcessError(f"下载后无法读取文件：{exc}") from exc

        def reject(reason: str) -> None:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
            raise ProcessError(f"安全校验失败，已删除下载的文件：{reason}")

        if expected_size and size != expected_size:
            reject(f"大小不符（期望 {expected_size}，实际 {size}）")
        if expected_sha256:
            digest = hashlib.sha256()
            try:
                with open(target, "rb") as handle:
                    for chunk in iter(lambda: handle.read(1 << 20), b""):
                        digest.update(chunk)
            except OSError as exc:
                reject(f"读取文件失败：{exc}")
            actual = digest.hexdigest()
            if actual.lower() != expected_sha256.strip().lower():
                reject(f"SHA256 不符（期望 {expected_sha256[:16]}…，实际 {actual[:16]}…）")
            self.log_bus.ok("SHA256 与大小校验通过")

    def _stream_to(self, url: str, target: Path, *, cancel: threading.Event | None = None) -> None:
        """把 url 流式写入 target；失败抛 ProcessError，由调用方换通道重试。"""
        try:
            with requests.get(url, stream=True, timeout=(5.0, 30.0)) as response:
                if response.status_code != 200:
                    raise ProcessError(f"官方二进制下载失败：HTTP {response.status_code}")
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp = target.with_suffix(target.suffix + ".part")
                size = 0
                with open(tmp, "wb") as handle:
                    for chunk in response.iter_content(chunk_size=65536):
                        if cancel is not None and cancel.is_set():
                            handle.close()
                            tmp.unlink(missing_ok=True)
                            raise ProcessError("安装已取消")
                        if chunk:
                            handle.write(chunk)
                            size += len(chunk)
                if size == 0:
                    tmp.unlink(missing_ok=True)
                    raise ProcessError("下载的二进制为空文件")
                os.replace(tmp, target)
                tighten_file(target)
        except requests.exceptions.RequestException as exc:
            raise ProcessError(f"下载失败：{masker.mask(str(exc))}") from exc
