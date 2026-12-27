"""打赏信息加载：收款码与打赏名单，均来自仓库内 donate/ 目录。

数据文件格式（仓库根目录 donate/）：

  donate/qrcode.png     收款码图片（你自己放，PNG/JPG 均可）
  donate/sponsors.json  打赏名单，格式见下

sponsors.json 示例：

  {
    "updated": "2026-12-27",
    "sponsors": [
      {"name": "张三", "amount": "¥50", "message": "好用！", "date": "2026-12-01"},
      {"name": "匿名", "amount": "¥20"}
    ]
  }

设计要点：
  * 名单从 GitHub 拉取（走与更新相同的直连/镜像通道），发布新名单只需改仓库文件；
  * 拉取失败时回退到程序内置的缓存副本，界面显示「名单未能刷新」而不是空白；
  * 打赏纯属自愿，不提供任何功能解锁——这一点在界面上明确说明。
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from pathlib import Path

import requests

from ..core.secret_masker import masker
from .net_probe import resolve_url

REPO = "CaizheZhou/CloudflareTunnel-Fun"
RAW_BASE = f"https://raw.githubusercontent.com/{REPO}/main/donate"
QR_URL = f"{RAW_BASE}/qrcode.png"
SPONSORS_URL = f"{RAW_BASE}/sponsors.json"
TIMEOUT = (5.0, 12.0)


@dataclass
class Sponsor:
    name: str
    amount: str = ""
    message: str = ""
    date: str = ""


@dataclass
class DonateInfo:
    sponsors: list[Sponsor] = field(default_factory=list)
    updated: str = ""
    error: str = ""
    qr_path: Path | None = None

    @property
    def has_sponsors(self) -> bool:
        return bool(self.sponsors)


class DonateService:
    """拉取打赏名单与收款码，缓存到本地目录。"""

    REPO_PATH = REPO

    def __init__(self, cache_dir: Path, log_bus=None, use_mirror: bool | None = None) -> None:
        self.cache_dir = Path(cache_dir)
        self.log_bus = log_bus
        self._use_mirror = use_mirror
        self._route_choice = None

    def _log(self, level: str, text: str) -> None:
        if self.log_bus is not None:
            getattr(self.log_bus, level, self.log_bus.info)(text)

    def _route(self, cancel: threading.Event | None):
        """取本会话固定的通道（启动时已探测），不再自己重探。

        原来这里独立缓存一份探测结果，可能和更新检查用到的通道不一致——
        同一份数据走两条路，日志对不上，也白白多探一次（约 1.4s）。
        """
        if self._route_choice is None:
            try:
                from .net_probe import session_route

                self._route_choice = session_route(cancel=cancel)
            except Exception:
                self._route_choice = None
        return self._route_choice

    def _fetch_bytes(self, url: str, cancel: threading.Event | None = None) -> bytes:
        """按会话通道下载；首选失败就换下一个通道。

        打赏图/名单都是小文件，但国内直连 raw.githubusercontent.com 常被 TLS
        拦截——所以必须逐通道回退，不能试一次就报「未能刷新」。
        """
        choice = self._route(cancel)
        if choice is None:
            candidates = [(url, True, None)]
        else:
            candidates = [
                (url, use_mirror, prefix)
                for _label, use_mirror, prefix in choice.candidates()
            ]

        errors: list[str] = []
        for raw_url, use_mirror, prefix in candidates:
            target = resolve_url(raw_url, use_mirror, prefix)
            try:
                response = requests.get(target, timeout=TIMEOUT, stream=True)
                try:
                    if response.status_code != 200:
                        errors.append(f"HTTP {response.status_code}")
                        continue
                    return response.content
                finally:
                    response.close()
            except requests.exceptions.RequestException as exc:
                errors.append(masker.mask(str(exc)))
        raise OSError("；".join(errors) or "所有通道均不可用")

    def load(self, *, cancel: threading.Event | None = None, refresh: bool = True) -> DonateInfo:
        """读取打赏信息：refresh=True 时先尝试从 GitHub 拉取，失败用本地缓存。"""
        info = DonateInfo()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        cache_json = self.cache_dir / "sponsors.json"
        cache_qr = self.cache_dir / "qrcode.png"

        if refresh:
            try:
                raw = self._fetch_bytes(SPONSORS_URL, cancel)
                cache_json.write_bytes(raw)
                self._log("info", "打赏名单已更新")
            except (OSError, requests.exceptions.RequestException) as exc:
                info.error = f"名单未能刷新：{masker.mask(str(exc))}"
                self._log("warn", info.error)

        if cache_json.exists():
            try:
                data = json.loads(cache_json.read_text(encoding="utf-8"))
                info.sponsors = _parse_sponsors(data)
                info.updated = str(data.get("updated", ""))
            except (OSError, ValueError, UnicodeDecodeError) as exc:
                self._log("warn", f"打赏名单解析失败：{exc}")

        # 收款码：本地缓存优先，其次网络
        if cache_qr.exists() and cache_qr.stat().st_size > 0:
            info.qr_path = cache_qr
        elif refresh:
            try:
                raw = self._fetch_bytes(QR_URL, cancel)
                if raw:
                    cache_qr.write_bytes(raw)
                    info.qr_path = cache_qr
            except (OSError, requests.exceptions.RequestException):
                info.qr_path = None
        return info


def _parse_sponsors(data: object) -> list[Sponsor]:
    if not isinstance(data, dict):
        return []
    items = data.get("sponsors")
    if not isinstance(items, list):
        return []
    result: list[Sponsor] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).strip()
        if not name:
            continue
        result.append(
            Sponsor(
                name=name[:40],
                amount=str(item.get("amount", ""))[:20],
                message=str(item.get("message", ""))[:200],
                date=str(item.get("date", ""))[:20],
            )
        )
    return result
