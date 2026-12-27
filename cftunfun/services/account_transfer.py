"""账号数据一键导出 / 导入：把一份配置搬到另一台电脑继续用。

导出的东西
----------
账号相关的全部状态一共散在三个文件里：

| 文件 | 内容 | 是否账号数据 |
|---|---|---|
| `~/.cftunfun/config.json` | API Token、命名隧道记录（UUID / 域名 / 端口） | 是 |
| `~/.cloudflared/cert.pem` | `cloudflared tunnel login` 的 CLI 授权 | 是 |
| `~/.cloudflared/config.yml` | 命名隧道的 ingress 规则 | 是 |
| `~/.cftunfun/settings.json` | 主题、托盘、端口等界面偏好 | **否** |

`settings.json` 刻意不导出：它跟着「这台机器」走（默认端口、是否最小化到
托盘、上次用的端口），搬到另一台电脑只会造成困惑。导出包里只放账号数据，
再附一份可读的 `manifest.json` 说明来源与时间。

导出包格式
----------
一个 `.zip`，根目录三个固定文件名 + 一个 manifest：

```
cftunfun-account-20261227-1500.zip
├── manifest.json     # 格式版本、导出时间、条目清单
├── config.json       # 原样复制（api_token + tunnels）
├── cert.pem          # 原样复制（可能不存在）
└── config.yml        # 原样复制（可能不存在）
```

用 zip 而不是单文件 JSON：`cert.pem` 是 PEM 文本、`config.yml` 是 YAML，
混进 JSON 字符串再转义一次既难读也容易在跨平台换行上出问题。

安全边界
--------
- 导出文件包含 **API Token 明文** 与 **CLI 授权私钥**，打开它等于拿到账号
  控制权。所以：默认写到用户选的路径并 `tighten_file`（POSIX 0600 /
  Windows 仅当前用户 ACL），界面和日志里都不回显 Token 内容。
- 导入是「整份替换」，不是合并。覆盖前先把现有三个文件各备份一份
  （`*.bak-<时间戳>`），并写回滚脚本所需的信息，避免误覆盖后无法恢复。
"""

from __future__ import annotations

import json
import os
import shutil
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from ..core.platform_paths import tighten_file

if TYPE_CHECKING:
    from .context import AppContext

FORMAT_VERSION = 1
MANIFEST_NAME = "manifest.json"
CONFIG_NAME = "config.json"
CERT_NAME = "cert.pem"
YAML_NAME = "config.yml"

# 导出包里的固定成员；顺序即写包顺序
MEMBER_ORDER = (MANIFEST_NAME, CONFIG_NAME, CERT_NAME, YAML_NAME)


class AccountExportError(RuntimeError):
    """导出失败（写文件 / 权限 / 磁盘等）。"""


class AccountImportError(RuntimeError):
    """导入失败（包损坏 / 格式不符 / 写入失败）。"""


@dataclass
class AccountSnapshot:
    """一次导出/导入涉及的文件清单，用于界面展示与测试断言。"""

    files: dict[str, Path] = field(default_factory=dict)

    @property
    def has_token(self) -> bool:
        return "api_token" in self._config_keys()

    @property
    def tunnel_count(self) -> int:
        return len(self._tunnels())

    @property
    def has_cert(self) -> bool:
        return CERT_NAME in self.files and self.files[CERT_NAME].is_file()

    @property
    def has_yaml(self) -> bool:
        return YAML_NAME in self.files and self.files[YAML_NAME].is_file()

    def _config_keys(self) -> set[str]:
        path = self.files.get(CONFIG_NAME)
        if path is None or not path.is_file():
            return set()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return set()
        return {k for k in ("api_token", "tunnels") if k in data}

    def _tunnels(self) -> list[dict]:
        path = self.files.get(CONFIG_NAME)
        if path is None or not path.is_file():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        tunnels = data.get("tunnels", [])
        return tunnels if isinstance(tunnels, list) else []


class AccountTransferService:
    """账号数据导出 / 导入。挂在 AppContext.services.transfer。"""

    def __init__(self, ctx: "AppContext") -> None:
        self.ctx = ctx

    # ---------- 源文件路径 ----------
    def _source_paths(self) -> dict[str, Path]:
        paths = self.ctx.paths
        return {
            CONFIG_NAME: paths.config_path,
            CERT_NAME: paths.cert_path,
            YAML_NAME: paths.cloudflared_config_path,
        }

    # ---------- 导出 ----------
    def export_to(self, target: Path) -> AccountSnapshot:
        """把当前账号数据打成一个 zip。

        返回值里带着打进包的源文件路径，界面用它显示「导出了什么」。
        """
        target = Path(target)
        sources = self._source_paths()
        snapshot = AccountSnapshot(files=dict(sources))

        # 先写临时文件再原子替换：中途失败不会留下半个包
        tmp = target.with_suffix(target.suffix + ".tmp")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr(MANIFEST_NAME, self._build_manifest(sources))
                for name in (CONFIG_NAME, CERT_NAME, YAML_NAME):
                    src = sources[name]
                    if src.is_file():
                        zf.write(src, name)
            tighten_file(tmp)
            os.replace(tmp, target)
            tighten_file(target)
        except OSError as exc:
            self._cleanup(tmp)
            raise AccountExportError(f"写入导出包失败：{exc}") from exc
        except Exception:
            self._cleanup(tmp)
            raise
        self.ctx.log_bus.ok(
            f"账号数据已导出：{target}（含 {snapshot.tunnel_count} 条隧道记录）"
        )
        return snapshot

    def _build_manifest(self, sources: dict[str, Path]) -> str:
        present = [name for name, path in sources.items() if path.is_file()]
        manifest = {
            "schema": FORMAT_VERSION,
            "kind": "cftunfun-account",
            "exported_at": datetime.now().replace(microsecond=0).isoformat(),
            "source_platform": os.name,
            "members": present,
            "note": "包含 API Token 与 cert.pem，请妥善保管；不要发给不可信的人。",
        }
        return json.dumps(manifest, ensure_ascii=False, indent=2)

    # ---------- 导入 ----------
    def preview(self, package: Path) -> dict:
        """读包但不落盘，供导入确认框展示「包里有什么」。"""
        package = Path(package)
        try:
            with zipfile.ZipFile(package) as zf:
                names = set(zf.namelist())
                if MANIFEST_NAME not in names:
                    raise AccountImportError("不是 CftunFun 导出的账号包：缺少 manifest.json")
                try:
                    manifest = json.loads(zf.read(MANIFEST_NAME).decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise AccountImportError(f"manifest.json 解析失败：{exc}") from exc
                if not isinstance(manifest, dict) or manifest.get("kind") != "cftunfun-account":
                    raise AccountImportError("manifest.json 不是账号导出包（kind 不符）")
                tunnels: list[dict] = []
                has_token = False
                if CONFIG_NAME in names:
                    try:
                        config = json.loads(zf.read(CONFIG_NAME).decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                        raise AccountImportError(f"config.json 解析失败：{exc}") from exc
                    if isinstance(config, dict):
                        has_token = bool(str(config.get("api_token", "") or ""))
                        items = config.get("tunnels", [])
                        if isinstance(items, list):
                            tunnels = [i for i in items if isinstance(i, dict)]
                return {
                    "exported_at": str(manifest.get("exported_at", "")),
                    "has_token": has_token,
                    "tunnel_count": len(tunnels),
                    "has_cert": CERT_NAME in names,
                    "has_yaml": YAML_NAME in names,
                }
        except zipfile.BadZipFile as exc:
            raise AccountImportError(f"不是有效的 zip 包：{exc}") from exc
        except OSError as exc:
            raise AccountImportError(f"读取导入包失败：{exc}") from exc

    def import_from(self, package: Path) -> AccountSnapshot:
        """用包里的账号数据整份替换本机数据。

        先备份现有三个文件，再解包覆盖；任何一步失败都尽量回滚，
        避免出现「config.json 换了但 cert.pem 没换」的半套状态。
        """
        package = Path(package)
        self.preview(package)  # 先做格式校验，失败时不动本机文件

        targets = self._source_paths()
        backup_dir = self.ctx.paths.cftunfun_dir / "backup" / (
            "import-" + datetime.now().strftime("%Y%m%d-%H%M%S")
        )
        backup_dir.mkdir(parents=True, exist_ok=True)

        backups: dict[str, Path] = {}
        for name, path in targets.items():
            if path.is_file():
                dest = backup_dir / name
                shutil.copy2(path, dest)
                tighten_file(dest)
                backups[name] = dest

        written: list[str] = []
        try:
            with zipfile.ZipFile(package) as zf:
                for name, path in targets.items():
                    if name not in zf.namelist():
                        continue
                    data = zf.read(name)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
                    tighten_file(path)
                    written.append(name)
        except Exception as exc:
            # 回滚：把备份放回去，把没备份的新文件删掉
            for name, path in targets.items():
                try:
                    if name in backups:
                        shutil.copy2(backups[name], path)
                        tighten_file(path)
                    elif name in written and path.exists():
                        path.unlink()
                except OSError:
                    pass
            if isinstance(exc, AccountImportError):
                raise
            raise AccountImportError(f"导入写入失败（已回滚）：{exc}") from exc

        # 导入后让内存缓存失效：下次读取重新走磁盘
        self._reset_caches()

        snapshot = AccountSnapshot(files=dict(targets))
        self.ctx.log_bus.ok(
            f"账号数据已导入：{package}（{snapshot.tunnel_count} 条隧道记录，"
            f"备份在 {backup_dir}）"
        )
        return snapshot

    # ---------- 内部 ----------
    def _reset_caches(self) -> None:
        try:
            self.ctx.config._cache = None
        except Exception:
            pass
        try:
            self.ctx.settings._cache = None
        except Exception:
            pass

    @staticmethod
    def _cleanup(path: Path) -> None:
        try:
            if path.exists():
                path.unlink()
        except OSError:
            pass
