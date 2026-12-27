#!/usr/bin/env python3
"""把历史 Release 正文里竖排的 Markdown 徽标改成单行 HTML。

背景：v1.1.0 ~ v1.3.2 的正文由旧版 render_release_body.py 生成，徽标写成
4 行独立的 Markdown 图片（中间无空行）。GitHub 在渲染 release / issue 正文时
把单个换行当作硬换行，于是 4 张图竖着堆叠。v1.4.0 起改为单行 HTML `<img>`。

本脚本只做一件事：定位那 4 行徽标，替换成单行 HTML + &nbsp; 分隔。
正文其余部分（下载表、校验段、更新日志）原样保留——不能用当前渲染脚本
整体重生成，因为脚本内容已变（macOS 已移除、资产名不同），重生成会让
历史页列出该 tag 根本没发布的文件。

用法：
    python scripts/fix_historical_badges.py --dry-run   # 只打印 diff
    python scripts/fix_historical_badges.py             # 实际写入
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = "CaizheZhou/CloudflareTunnel-Fun"

# 徽标文案保持该版本发布时的原样，只改排版方式（不篡改历史声明）
TAGS = ["v1.1.0", "v1.2.0", "v1.3.0", "v1.3.1", "v1.3.2"]

# 连续 N 行 ![alt](url)，行间无空行；末尾的换行（含徽标块与下一段之间的空行）
# 一并纳入匹配，替换时原样吐出，避免把原有的段落间距吃掉
_MD_BADGE_BLOCK = re.compile(
    r"(?:!\[[^\]]*\]\(https://img\.shields\.io/[^\)]+\)\n)+",
)
_MD_BADGE = re.compile(r"!\[(?P<alt>[^\]]*)\]\((?P<url>https://img\.shields\.io/[^\)]+)\)")


def gh(*args: str) -> str:
    result = subprocess.run(
        ["gh", *args], capture_output=True, text=True, encoding="utf-8"
    )
    if result.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args)} 失败：{result.stderr.strip()}")
    return result.stdout


def to_single_line(block: str) -> str:
    """4 行 Markdown 图片 → 一行 HTML，用 &nbsp; 分隔（无换行即不会换行）。

    匹配块末尾带着换行符，必须原样还回去，否则会吃掉徽标与下一段之间的空行。
    """
    trailing = block[len(block.rstrip("\n")):]
    badges = _MD_BADGE.findall(block)
    if len(badges) < 2:
        raise RuntimeError("徽标块解析结果少于 2 个，拒绝改写")
    parts = [
        '<img src="{}" alt="{}">'.format(url, alt)
        for alt, url in badges
    ]
    return "&nbsp;".join(parts) + trailing


def patch_body(body: str) -> tuple[str, int]:
    """返回 (新正文, 替换次数)。"""
    count = 0

    def repl(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return to_single_line(match.group(0))

    return _MD_BADGE_BLOCK.sub(repl, body), count


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="只打印将要改动的片段")
    parser.add_argument("--backup-dir", default="_relbak", help="旧正文备份目录")
    parser.add_argument(
        "--from-backup",
        action="store_true",
        help="从备份里的原始正文重新生成并推送（线上已被改过一次时用这个）",
    )
    args = parser.parse_args()

    backup = Path(args.backup_dir)
    backup.mkdir(parents=True, exist_ok=True)

    failures: list[str] = []
    for tag in TAGS:
        pristine_path = backup / f"{tag}.md"
        if args.from_backup:
            if not pristine_path.exists():
                failures.append(f"{tag}: 备份不存在 {pristine_path}，无法重放")
                continue
            body = pristine_path.read_text(encoding="utf-8")
        else:
            try:
                body = gh(
                    "release", "view", tag, "--repo", REPO, "--json", "body", "-q", ".body"
                )
            except RuntimeError as exc:
                failures.append(f"{tag}: 读取失败 {exc}")
                continue
            if not body.strip():
                failures.append(f"{tag}: 正文为空，跳过")
                continue
            # 备份只在首次写入，避免第二次运行时用改过的正文覆盖掉原始版本
            if not pristine_path.exists():
                pristine_path.write_text(body, encoding="utf-8")
                print(f"{tag}: 已备份原始正文 → {pristine_path}")

        new_body, count = patch_body(body)
        if count == 0:
            print(f"{tag}: 已是单行徽标，无需改动")
            continue
        if count > 1:
            failures.append(f"{tag}: 匹配到 {count} 个徽标块，异常，跳过以免误改")
            continue

        # 安全校验：除了徽标块，正文其它字节必须完全一致
        old_tail = body[body.index("</div>"):]
        new_tail = new_body[new_body.index("</div>"):]
        if old_tail != new_tail:
            failures.append(f"{tag}: 徽标块之后的正文发生变化，已中止")
            continue

        out = backup / f"{tag}.patched.md"
        out.write_text(new_body, encoding="utf-8")

        if args.dry_run:
            print(f"\n===== {tag} =====")
            for line in new_body.splitlines():
                if "img.shields.io" in line:
                    print("NEW:", line[:160], "...")
            continue

        gh("release", "edit", tag, "--repo", REPO, "--notes-file", str(out))
        print(f"{tag}: 已更新")

    if failures:
        print("\n未处理的条目：", file=sys.stderr)
        for item in failures:
            print(" -", item, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
