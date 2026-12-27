"""版本号解析与比较（零 UI 依赖）。

支持 `1.2.3`、`v1.2.3`、`1.2.3.4`、带预发布后缀 `1.2.3-beta.1`。
语义化比较：主版本 > 次版本 > 补丁 > 预发布（预发布低于同号正式版）。
"""

from __future__ import annotations

import re

_VERSION_RE = re.compile(
    r"^[vV]?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:\.(\d+))?(?:[-+]([0-9A-Za-z.\-]+))?$"
)


class VersionParseError(ValueError):
    """版本号无法解析。"""


def parse_version(text: str) -> tuple[tuple[int, int, int, int], str]:
    """解析版本号，返回 ((major, minor, patch, build), prerelease)。

    无法解析时抛 VersionParseError，绝不猜测。
    """
    raw = (text or "").strip()
    match = _VERSION_RE.match(raw)
    if not match:
        raise VersionParseError(f"无法解析版本号：{text!r}")
    numbers = tuple(int(g) if g is not None else 0 for g in match.groups()[:4])
    prerelease = match.group(5) or ""
    return (numbers[0], numbers[1], numbers[2], numbers[3]), prerelease


def is_newer(remote: str, local: str) -> bool:
    """remote 是否比 local 新。

    数字段逐位比较；数字相同时，正式版高于预发布版。
    任一版本无法解析时返回 False（宁可提示「已是最新」，不误报可更新）。
    """
    try:
        remote_num, remote_pre = parse_version(remote)
        local_num, local_pre = parse_version(local)
    except VersionParseError:
        return False
    if remote_num != local_num:
        return remote_num > local_num
    # 数字相同：有预发布后缀的一方更旧
    if bool(remote_pre) != bool(local_pre):
        return not remote_pre
    return remote_pre > local_pre


def normalize(text: str) -> str:
    """去掉 v 前缀，便于展示与比较。"""
    raw = (text or "").strip()
    return raw[1:] if raw[:1] in ("v", "V") else raw
