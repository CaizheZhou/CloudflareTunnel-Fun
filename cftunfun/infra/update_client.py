"""GitHub Release 更新客户端：查询最新版、下载资产、强制校验。

安全约束（不可协商）：
  * 仅 HTTPS；
  * 只接受仓库自己的 Release 资产，且只下载白名单文件名；
  * 下载后必须同时通过 **SHA256 校验** 与 **字节数校验**，任一不符即删除临时文件并报错；
  * 校验依据来自 latest.json 清单（CI 生成）；清单缺失时回退 GitHub API 的
    `digest` 字段；两者都缺失 → 拒绝安装（不「无校验直接装」）。
"""

from __future__ import annotations

import hashlib
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import requests

from ..core.secret_masker import masker
from ..core.version import is_newer, normalize
from .net_probe import RouteChoice, probe_channels, resolve_url

REPO = "CaizheZhou/CloudflareTunnel-Fun"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
MANIFEST_NAME = "latest.json"
EXE_NAME = "cftunfun.exe"
MANIFEST_NAME = "latest.json"


def asset_name_for_platform() -> str:
    """当前平台对应的发布资产名。

    Release 会按平台分别上传（cftunfun-windows-x64.exe 等）；
    latest.json 里还保留一个 `cftunfun.exe` 键作为兼容默认值。
    """
    from ..core.platform_info import current

    info = current()
    if info.os_name == "windows":
        return f"cftunfun-windows-{info.arch}.exe"
    if info.os_name == "macos":
        return "cftunfun-macos-universal"
    return f"cftunfun-linux-{info.arch}"


def _pick_asset(assets: dict) -> tuple[str, dict] | tuple[str, None]:
    """在清单里挑出本平台资产；缺失时回退到 cftunfun.exe。"""
    if not isinstance(assets, dict):
        return "", None
    name = asset_name_for_platform()
    item = assets.get(name)
    if isinstance(item, dict):
        return name, item
    fallback = assets.get(EXE_NAME)
    if isinstance(fallback, dict):
        return EXE_NAME, fallback
    return name, None

CONNECT_TIMEOUT = 6.0
READ_TIMEOUT = 30.0
CHUNK = 65536


class UpdateError(RuntimeError):
    """更新流程中的任何失败（网络、清单、校验、文件）。"""


class ChecksumError(UpdateError):
    """下载内容与清单不符——必须视为安全事件，禁止继续安装。"""


@dataclass
class UpdateInfo:
    version: str
    notes: str = ""
    exe_url: str = ""
    exe_size: int = 0
    sha256: str = ""
    page_url: str = ""
    channel: str = ""
    source: str = "manifest"
    raw: dict[str, Any] = field(default_factory=dict)

    def is_newer_than(self, local: str) -> bool:
        return is_newer(self.version, local)


def _request(url: str, *, cancel: threading.Event | None, stream: bool = False) -> requests.Response:
    if not url.startswith("https://"):
        raise UpdateError("仅允许通过 HTTPS 访问更新源")
    if cancel is not None and cancel.is_set():
        raise UpdateError("操作已取消")
    try:
        response = requests.get(
            url,
            timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
            stream=stream,
            headers={"Accept": "application/json, application/octet-stream"},
        )
    except requests.exceptions.Timeout as exc:
        raise UpdateError("更新源请求超时，请检查网络") from exc
    except requests.exceptions.RequestException as exc:
        raise UpdateError(f"更新源请求失败：{masker.mask(str(exc))}") from exc
    if response.status_code == 404:
        response.close()
        raise UpdateError("未找到 Release（仓库可能尚无正式发布）")
    if response.status_code >= 400:
        status = response.status_code
        response.close()
        raise UpdateError(f"更新源返回 HTTP {status}")
    return response


def _parse_manifest(data: dict[str, Any], page_url: str, channel: str) -> UpdateInfo:
    """解析 latest.json 清单，字段缺失或非法直接报错（不猜测）。"""
    if not isinstance(data, dict):
        raise UpdateError("清单格式非法：顶层不是对象")
    version = str(data.get("version", "")).strip()
    if not version:
        raise UpdateError("清单缺少 version 字段")
    asset_name, exe = _pick_asset(data.get("assets", {}))
    if not isinstance(exe, dict):
        from ..core.platform_info import current

        raise UpdateError(
            f"清单中没有适用于当前平台（{current().display}）的资产：{asset_name}"
        )
    sha = str(exe.get("sha256", "")).strip().lower()
    size = exe.get("size", 0)
    url = str(exe.get("url", "")).strip()
    if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
        raise UpdateError("清单中的 SHA256 格式非法")
    if not isinstance(size, int) or size <= 0:
        raise UpdateError("清单中的文件大小非法")
    if not url.startswith("https://"):
        raise UpdateError("清单中的下载地址必须是 HTTPS")
    return UpdateInfo(
        version=normalize(version),
        notes=str(data.get("notes", "") or ""),
        exe_url=url,
        exe_size=size,
        sha256=sha,
        page_url=page_url,
        channel=channel,
        source="manifest",
        raw=data,
    )


def _info_from_api(data: dict[str, Any], channel: str) -> UpdateInfo:
    """回退路径：从 GitHub API 的 release JSON 取资产信息。"""
    if not isinstance(data, dict):
        raise UpdateError("Release 响应格式非法")
    tag = str(data.get("tag_name", "")).strip()
    if not tag:
        raise UpdateError("Release 响应缺少 tag_name")
    assets = data.get("assets") if isinstance(data.get("assets"), list) else []
    wanted = asset_name_for_platform()
    exe_asset = next(
        (a for a in assets if isinstance(a, dict) and a.get("name") == wanted), None
    )
    if exe_asset is None:
        exe_asset = next(
            (a for a in assets if isinstance(a, dict) and a.get("name") == EXE_NAME), None
        )
    if exe_asset is None:
        from ..core.platform_info import current

        raise UpdateError(
            f"Release 中没有适用于当前平台（{current().display}）的资产"
        )
    digest = str(exe_asset.get("digest", "") or "")
    sha = digest.split(":", 1)[1].lower() if digest.startswith("sha256:") else ""
    size = int(exe_asset.get("size", 0) or 0)
    url = str(exe_asset.get("browser_download_url", "") or "")
    if len(sha) != 64 or size <= 0 or not url.startswith("https://"):
        # 缺少可信校验信息 → 明确拒绝，不提供「无校验安装」
        raise UpdateError(
            "Release 未提供可用的 SHA256 摘要，出于安全考虑拒绝自动更新；"
            "请到 Release 页面手动下载并核对对应的 .sha256 文件"
        )
    return UpdateInfo(
        version=normalize(tag),
        notes=str(data.get("body", "") or ""),
        exe_url=url,
        exe_size=size,
        sha256=sha,
        page_url=str(data.get("html_url", "") or ""),
        channel=channel,
        source="github-api",
        raw=data,
    )


class ReleaseClient:
    """查询与下载 Release 资产。"""

    def __init__(self, log_bus=None) -> None:
        self.log_bus = log_bus
        self.route: RouteChoice | None = None

    def _log(self, level: str, text: str) -> None:
        if self.log_bus is None:
            return
        getattr(self.log_bus, level, self.log_bus.info)(text)

    def probe(self, *, cancel: threading.Event | None = None, fresh: bool = False) -> RouteChoice:
        """取通道并记录选择原因。

        通道在本会话内已固定（启动时探测一次），所以这里默认不重复打印
        每个探测项——那会让日志在每次检查更新时刷一遍同样的三行。
        只有真正重新探测（fresh=True）时才输出完整结果。
        """
        before = None
        if fresh:
            before = self.route
        choice = probe_channels(cancel=cancel, fresh=fresh)
        self.route = choice
        if fresh or before is None or before.channel_name != choice.channel_name:
            for probe in choice.probes:
                self._log("info", f"更新通道探测：{probe.label}")
        if choice.available:
            self._log("info", f"更新通道：{choice.channel_name}（{choice.reason}）")
        else:
            self._log("warn", choice.reason)
        return choice

    def fetch_latest(self, *, cancel: threading.Event | None = None) -> UpdateInfo:
        """获取最新版本信息。

        顺序很重要：`/releases/latest/download/<asset>` 是 CDN 缓存地址，新版本发布后
        短时间内仍可能返回上一个版本的清单。因此先用 API 拿准确 tag，再按 tag 的
        精确地址取 latest.json，最后才回退到 API 自带的资产信息。

        每一步都走逐通道重试：小请求能过不代表大请求能过，反之亦然
        （实测 API 直连正常，但按 tag 取 latest.json 直连会超时）。
        """
        choice = self.route or self.probe(cancel=cancel)
        if not choice.available:
            raise UpdateError(choice.reason)

        # 1) API 取准确 tag（不用 /releases/latest/download 这种带缓存的路径）
        api_data = self._fetch_json(API_LATEST, choice, cancel=cancel)
        tag = str(
            api_data.get("tag_name", "") if isinstance(api_data, dict) else ""
        ).strip()

        # 2) 按 tag 精确地址取清单（无 CDN 缓存问题）
        if tag:
            manifest_url = f"https://github.com/{REPO}/releases/download/{tag}/{MANIFEST_NAME}"
            data = self._fetch_json(manifest_url, choice, cancel=cancel)
            if data is not None:
                try:
                    info = _parse_manifest(
                        data,
                        page_url=f"https://github.com/{REPO}/releases/tag/{tag}",
                        channel=choice.channel_name,
                    )
                    if info.version != normalize(tag):
                        raise UpdateError(
                            f"清单版本 {info.version} 与 API tag {normalize(tag)} 不一致"
                        )
                    self._log("info", f"已从 {tag} 的 latest.json 读取版本 {info.version}")
                    return info
                except UpdateError as exc:
                    self._log("warn", f"{tag} 的 latest.json 不可用（{exc}），回退 API 资产信息")

        # 3) 回退：直接用 API 自带的资产大小与 digest
        if api_data is None:
            raise UpdateError("无法获取 Release 信息，请检查网络后重试")
        return _info_from_api(api_data, choice.channel_name)

    def _fetch_json(
        self,
        url: str,
        choice: RouteChoice,
        *,
        cancel: threading.Event | None = None,
    ) -> dict[str, Any] | None:
        """按通道顺序取一个 JSON；全部失败返回 None（由调用方决定是否降级）。"""
        errors: list[str] = []
        for label, use_mirror, prefix in choice.candidates():
            if cancel is not None and cancel.is_set():
                raise UpdateError("操作已取消")
            target = resolve_url(url, use_mirror, prefix)
            try:
                response = _request(target, cancel=cancel)
                try:
                    data = response.json()
                finally:
                    response.close()
            except (UpdateError, ValueError) as exc:
                errors.append(f"{label}：{exc}")
                continue
            if isinstance(data, dict):
                if use_mirror != choice.use_mirror:
                    self._log("info", f"{label} 可用，改走该通道获取版本信息")
                return data
            errors.append(f"{label}：响应不是 JSON 对象")
        if errors:
            self._log("warn", "；".join(errors))
        return None

    def download(
        self,
        info: UpdateInfo,
        target: Path,
        *,
        cancel: threading.Event | None = None,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> Path:
        """下载并校验，返回最终路径。校验失败抛 ChecksumError 且不留残留文件。

        逐通道重试：通道探测打的是 `api.github.com/zen`（几十字节），它通过
        不代表几十 MB 的资产能下完——实测直连探测通过后，下载仍在几十 KB 处
        被 RST。所以按 `RouteChoice.candidates()` 的顺序依次尝试，只有「网络/
        传输」类失败才换通道。

        **校验失败绝不换通道**：那说明清单与内容不符，是安全事件，换哪个通道
        都会拿到同样错的内容，必须立即中止。
        """
        choice = self.route or self.probe(cancel=cancel)
        candidates = choice.candidates()

        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".part")

        errors: list[str] = []
        for index, (label, use_mirror, prefix) in enumerate(candidates):
            if cancel is not None and cancel.is_set():
                tmp.unlink(missing_ok=True)
                raise UpdateError("下载已取消")
            url = resolve_url(info.exe_url, use_mirror, prefix)
            attempt = "首选通道" if index == 0 else f"第 {index + 1} 个通道"
            self._log("info", f"开始下载 {info.version}（{label}，{attempt}）")
            try:
                self._stream_once(
                    url, info, tmp, cancel=cancel, on_progress=on_progress
                )
            except ChecksumError:
                tmp.unlink(missing_ok=True)
                raise
            except UpdateError as exc:
                tmp.unlink(missing_ok=True)
                errors.append(f"· {label}：{exc}")
                if index + 1 < len(candidates):
                    self._log("warn", f"{label} 下载失败（{exc}），改用下一个通道")
                    continue
                raise UpdateError(
                    "所有下载通道都失败了，请检查网络后重试。\n" + "\n".join(errors)
                ) from exc
            else:
                os.replace(tmp, target)
                self._log("ok", f"下载完成并通过 SHA256 校验（{label}）：{target}")
                return target

        tmp.unlink(missing_ok=True)
        raise UpdateError("没有可用的下载通道，请检查网络后重试")

    def _stream_once(
        self,
        url: str,
        info: UpdateInfo,
        tmp: Path,
        *,
        cancel: threading.Event | None,
        on_progress: Callable[[int, int], None] | None,
    ) -> None:
        """单通道流式下载 + 强制校验；失败抛 UpdateError / ChecksumError。"""
        digest = hashlib.sha256()
        written = 0
        try:
            response = _request(url, cancel=cancel, stream=True)
            try:
                with open(tmp, "wb") as handle:
                    for chunk in response.iter_content(CHUNK):
                        if cancel is not None and cancel.is_set():
                            raise UpdateError("下载已取消")
                        if not chunk:
                            continue
                        handle.write(chunk)
                        digest.update(chunk)
                        written += len(chunk)
                        if on_progress is not None:
                            on_progress(written, info.exe_size)
                        # 超过声明大小说明清单与内容不符，立即中止
                        if info.exe_size and written > info.exe_size:
                            raise ChecksumError(
                                f"下载内容超过清单声明大小（>{info.exe_size} 字节），已中止"
                            )
                    handle.flush()
                    os.fsync(handle.fileno())
            finally:
                response.close()
        except (UpdateError, ChecksumError):
            raise
        except requests.exceptions.RequestException as exc:
            raise UpdateError(f"下载中断：{masker.mask(str(exc))}") from exc
        except OSError as exc:
            raise UpdateError(f"写入临时文件失败：{exc}") from exc

        # ---- 强制校验 ----
        actual = digest.hexdigest()
        if info.exe_size and written != info.exe_size:
            raise ChecksumError(f"大小不符：期望 {info.exe_size} 字节，实际 {written} 字节")
        if actual != info.sha256.lower():
            raise ChecksumError(
                f"SHA256 校验失败：期望 {info.sha256}，实际 {actual}；文件已删除，未做任何安装"
            )
