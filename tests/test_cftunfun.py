"""cftunfun 核心逻辑单测（不依赖网络与 Qt）。"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from cftunfun.core.config_store import ConfigCorruptedError, ConfigStore
from cftunfun.core.log_bus import LogBus
from cftunfun.core.models import BinaryStatus, Capabilities, DnsRecord, LogLevel, TunnelRecord
from cftunfun.core.platform_paths import PlatformPaths
from cftunfun.core.secret_masker import SecretMasker
from cftunfun.core.validators import (
    ValidationError,
    extract_quick_url,
    extract_uuid,
    longest_zone_match,
    validate_fqdn,
    validate_host_header,
    validate_port,
    validate_tunnel_name,
    validate_token,
)
from cftunfun.infra.cloudflare_api import exact_cname_matches
from cftunfun.infra.cloudflared_cli import CapabilityError
from cftunfun.services.context import AppContext
from cftunfun.services.tunnel_manager_service import TunnelManagerService


class TestValidators(unittest.TestCase):
    def test_port(self):
        self.assertEqual(validate_port("8088"), 8088)
        self.assertEqual(validate_port("1"), 1)
        self.assertEqual(validate_port("65535"), 65535)
        self.assertEqual(validate_port("", default=8088), 8088)
        for bad in ("0", "65536", "abc", "", "-1", "80.5"):
            with self.assertRaises(ValidationError):
                validate_port(bad)

    def test_host_header(self):
        self.assertEqual(validate_host_header(""), "")
        self.assertEqual(validate_host_header("localhost:8088"), "localhost:8088")
        self.assertEqual(validate_host_header("dev.example.com"), "dev.example.com")
        for bad in ("bad host", "localhost:8088\r\nX-Evil: 1", "http://localhost", "localhost:99999", "a/b"):
            with self.assertRaises(ValidationError):
                validate_host_header(bad)

    def test_tunnel_name(self):
        self.assertEqual(validate_tunnel_name("my-dev-tunnel"), "my-dev-tunnel")
        self.assertEqual(validate_tunnel_name("a1"), "a1")
        for bad in ("", "-abc", "abc-", "UPPER", "has space", "a/b", "a" * 64):
            with self.assertRaises(ValidationError):
                validate_tunnel_name(bad)

    def test_fqdn(self):
        self.assertEqual(validate_fqdn("dev.example.com"), "dev.example.com")
        for bad in ("", "https://dev.example.com", "dev.example.com/path", "localhost", "a b.com", "1.2.3.4"):
            with self.assertRaises(ValidationError):
                validate_fqdn(bad)

    def test_token_and_extract(self):
        self.assertEqual(validate_token("  abc123  "), "abc123")
        with self.assertRaises(ValidationError):
            validate_token("   ")
        uuid = "00000000-0000-0000-0000-000000000000"
        self.assertEqual(extract_uuid(f"Created tunnel {uuid}"), uuid)
        with self.assertRaises(ValidationError):
            extract_uuid("no uuid here")
        self.assertEqual(extract_quick_url("https://abc-123.trycloudflare.com"), "https://abc-123.trycloudflare.com")

    def test_longest_zone_match(self):
        zones = ["example.com", "dev.example.com"]
        self.assertEqual(longest_zone_match("a.dev.example.com", zones), "dev.example.com")
        self.assertEqual(longest_zone_match("other.com", zones), "")
        self.assertEqual(longest_zone_match("example.com", zones), "example.com")


class TestSecretMasker(unittest.TestCase):
    def test_mask(self):
        masker = SecretMasker()
        masker.register("SUPERSECRET123456")
        text = "Bearer SUPERSECRET123456 Authorization: Bearer SUPERSECRET123456"
        out = masker.mask(text)
        self.assertNotIn("SUPERSECRET123456", out)
        self.assertIn("***REDACTED***", out)
        pem = "-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----"
        self.assertNotIn("AAAA", masker.mask(pem))


class TestLogBus(unittest.TestCase):
    def test_cap_and_mask(self):
        bus = LogBus(max_lines=5)
        bus.info("hello")
        self.assertEqual(len(bus.snapshot()), 1)
        for i in range(10):
            bus.emit(LogLevel.OK, f"line {i}")
        snap = bus.snapshot()
        self.assertEqual(len(snap), 5)
        self.assertEqual(snap[0].text, "line 5")


class TestConfigStore(unittest.TestCase):
    def test_atomic_and_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = PlatformPaths(Path(tmp))
            store = ConfigStore(paths)
            store.set_api_token("TOKEN_ABCDEF123456")
            self.assertEqual(store.api_token, "TOKEN_ABCDEF123456")
            record = TunnelRecord("dev", "u-1", "dev.example.com", 8088, zone_id="z1")
            store.add_tunnel(record)
            self.assertEqual(len(store.tunnels()), 1)
            self.assertEqual(store.tunnels()[0].name, "dev")
            store.remove_tunnel("u-1")
            self.assertEqual(store.tunnels(), [])
            if os.name != "nt":
                self.assertEqual(os.stat(paths.config_path).st_mode & 0o777, 0o600)
            paths.config_path.write_text("{broken json", encoding="utf-8")
            with self.assertRaises(ConfigCorruptedError):
                store.read(refresh=True)


class TestCliAndDns(unittest.TestCase):
    def test_quick_args_and_capability_gate(self):
        ctx = AppContext(PlatformPaths(Path(tempfile.mkdtemp())))
        cli = ctx.cli
        self.assertEqual(
            cli.quick_tunnel_args(8088, "localhost:8088"),
            ["tunnel", "--url", "http://localhost:8088", "--edge-ip-version", "4", "--protocol", "http2", "--http-host-header", "localhost:8088"],
        )
        caps = Capabilities(http_host_header=False, edge_ip_version=True, protocol=True, probed=True)
        status = BinaryStatus(True, "cloudflared", "2024.1.0", caps)
        with self.assertRaises(CapabilityError):
            cli.ensure_capabilities(status, require_host_header=True)
        unprobed = BinaryStatus(True, "cloudflared", "2024.1.0", Capabilities())
        with self.assertRaises(CapabilityError):
            cli.ensure_capabilities(unprobed)
        cli.ensure_capabilities(BinaryStatus(True, "cloudflared", "2024.1.0", Capabilities(True, True, True, True)))
        ctx.shutdown()  # 释放日志文件句柄，否则临时目录删不掉

    def test_write_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = PlatformPaths(Path(tmp))
            ctx = AppContext(paths)
            path = ctx.cli.write_config("00000000-0000-0000-0000-000000000000", "dev.example.com", 8088, "localhost:8088")
            content = path.read_text(encoding="utf-8")
            self.assertIn("hostname: dev.example.com", content)
            self.assertIn("service: http://localhost:8088", content)
            self.assertIn('httpHostHeader: "localhost:8088"', content)
            self.assertIn("- service: http_status:404", content)
            ctx.cli.write_config("00000000-0000-0000-0000-000000000000", "dev.example.com", 9090)
            self.assertTrue(list(paths.cloudflared_dir.glob("config.yml.bak-*")))
            ctx.shutdown()  # 释放日志文件句柄，否则临时目录删不掉

    def test_exact_cname_matches(self):
        uuid = "00000000-0000-0000-0000-000000000000"
        target = f"{uuid}.cfargotunnel.com"
        records = [
            DnsRecord("1", "CNAME", "dev.example.com", target, True),
            DnsRecord("2", "CNAME", "dev.example.com", "other.cfargotunnel.com", True),
            DnsRecord("3", "A", "dev.example.com", "1.2.3.4", False),
            DnsRecord("4", "CNAME", "other.example.com", target, True),
        ]
        matches = exact_cname_matches(records, "dev.example.com", uuid)
        self.assertEqual([r.id for r in matches], ["1"])


class TestDeleteBranches(unittest.TestCase):
    def test_branch_b_no_dns_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx = AppContext(PlatformPaths(Path(tmp)))
            ctx.binary_status = BinaryStatus(True, "cloudflared", "2026.10.3")
            calls = []
            ctx.cli.delete_tunnel = lambda binary, target, cancel=None: calls.append(("delete", target)) or SimpleNamespace(ok=True, text="deleted")
            ctx.api.list_dns_records = lambda *a, **kw: calls.append(("dns",)) or []
            service = TunnelManagerService(ctx)
            service.delete("external-tunnel")
            self.assertEqual(calls, [("delete", "external-tunnel")])
            ctx.shutdown()  # 释放日志文件句柄，否则临时目录删不掉

    def test_branch_a_exact_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx = AppContext(PlatformPaths(Path(tmp)))
            ctx.binary_status = BinaryStatus(True, "cloudflared", "2026.10.3")
            uuid = "00000000-0000-0000-0000-000000000000"
            ctx.config.set_api_token("TOKEN_FOR_TEST_123456")
            ctx.config.add_tunnel(TunnelRecord("dev", uuid, "dev.example.com", 8088, zone_id="z1"))
            calls = []
            ctx.api.list_dns_records = lambda *a, **kw: calls.append("dns-query") or [
                DnsRecord("del", "CNAME", "dev.example.com", f"{uuid}.cfargotunnel.com", True),
                DnsRecord("keep", "A", "dev.example.com", "1.2.3.4", False),
            ]
            ctx.api.delete_dns_record = lambda token, zone, rid, cancel=None: calls.append(("dns-delete", rid))
            ctx.cli.delete_tunnel = lambda binary, target, cancel=None: calls.append(("tunnel-delete", target)) or SimpleNamespace(ok=True, text="ok")
            TunnelManagerService(ctx).delete("dev")
            self.assertEqual(
                calls,
                ["dns-query", ("dns-delete", "del"), ("tunnel-delete", uuid)],
            )
            self.assertEqual(ctx.config.tunnels(), [])
            ctx.shutdown()  # 释放日志文件句柄，否则临时目录删不掉

    def test_branch_b_non_tool_record_keeps_dns(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx = AppContext(PlatformPaths(Path(tmp)))
            ctx.binary_status = BinaryStatus(True, "cloudflared", "2026.10.3")
            uuid = "11111111-2222-3333-4444-555555555555"
            ctx.config.set_api_token("TOKEN_FOR_TEST_123456")
            ctx.config.add_tunnel(TunnelRecord("prod", uuid, "prod.example.com", 80, zone_id="z2"))
            calls = []
            ctx.api.list_dns_records = lambda *a, **kw: calls.append("dns-query") or [
                DnsRecord("keep", "CNAME", "prod.example.com", "other-target.example.com", True),
            ]
            ctx.api.delete_dns_record = lambda token, zone, rid, cancel=None: calls.append(("dns-delete", rid))
            ctx.cli.delete_tunnel = lambda binary, target, cancel=None: calls.append(("tunnel-delete", target)) or SimpleNamespace(ok=True, text="ok")
            TunnelManagerService(ctx).delete("prod")
            self.assertEqual(calls, ["dns-query", ("tunnel-delete", uuid)])
            self.assertEqual(ctx.config.tunnels(), [])
            ctx.shutdown()  # 释放日志文件句柄，否则临时目录删不掉


class TestAppSettings(unittest.TestCase):
    def test_defaults_and_roundtrip(self):
        from cftunfun.core.app_settings import DEFAULTS, AppSettings

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            settings = AppSettings(path)
            self.assertEqual(settings.read(), DEFAULTS)
            self.assertFalse(settings.get("close_to_tray"))
            self.assertFalse(path.exists())  # 读取不落盘

            settings.set("close_to_tray", True)
            self.assertTrue(settings.get("close_to_tray"))
            self.assertTrue(path.exists())

            # 重新实例化模拟重启后仍保留
            settings2 = AppSettings(path)
            self.assertTrue(settings2.get("close_to_tray"))

    def test_unknown_key_rejected(self):
        from cftunfun.core.app_settings import AppSettings

        with tempfile.TemporaryDirectory() as tmp:
            settings = AppSettings(Path(tmp) / "settings.json")
            with self.assertRaises(KeyError):
                settings.get("nope")
            with self.assertRaises(KeyError):
                settings.set("nope", True)

    def test_corrupted_file_falls_back_to_defaults(self):
        from cftunfun.core.app_settings import DEFAULTS, AppSettings

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text("{not json", encoding="utf-8")
            settings = AppSettings(path)
            self.assertEqual(settings.read(), DEFAULTS)
            # 损坏后写入即恢复
            settings.set("close_to_tray", True)
            self.assertTrue(AppSettings(path).get("close_to_tray"))

    def test_whitelist_keys_only(self):
        from cftunfun.core.app_settings import AppSettings

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text('{"close_to_tray": true, "evil_key": true}', encoding="utf-8")
            settings = AppSettings(path)
            self.assertEqual(settings.get("close_to_tray"), True)
            settings.set("close_to_tray", False)
            import json as _json

            data = _json.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn("evil_key", data)

    def test_default_port_coercion(self):
        from cftunfun.core.app_settings import AppSettings

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            settings = AppSettings(path)
            self.assertEqual(settings.get("default_port"), 8088)
            settings.set("default_port", 9000)
            self.assertEqual(AppSettings(path).get("default_port"), 9000)
            # 越界值回退默认
            settings.set("default_port", 99999)
            self.assertEqual(AppSettings(path).get("default_port"), 8088)
            # 非数字回退默认
            settings.set("default_port", "abc")
            self.assertEqual(AppSettings(path).get("default_port"), 8088)

    def test_corrupted_port_type_falls_back(self):
        from cftunfun.core.app_settings import AppSettings

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text('{"default_port": "not-a-number"}', encoding="utf-8")
            self.assertEqual(AppSettings(path).get("default_port"), 8088)


class TestPortProbe(unittest.TestCase):
    def test_closed_port_reports_not_listening(self):
        import socket

        from cftunfun.core.port_probe import probe_local_port

        # 绑定后立即释放，拿到一个当前无人监听的端口
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        result = probe_local_port(port, timeout=0.5)
        self.assertFalse(result.listening)
        self.assertTrue(result.detail)

    def test_open_port_reports_listening(self):
        import socket
        import threading

        from cftunfun.core.port_probe import probe_local_port

        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        stop = threading.Event()

        def serve():
            server.settimeout(0.3)
            while not stop.is_set():
                try:
                    conn, _ = server.accept()
                    conn.close()
                    return
                except OSError:
                    pass

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            result = probe_local_port(port, timeout=1.0)
            self.assertTrue(result.listening, result.detail)
        finally:
            stop.set()
            thread.join(timeout=2)
            server.close()


class TestSingleInstanceLockPath(unittest.TestCase):
    def test_lock_path_is_fixed_not_tempdir(self):
        """回归：PyInstaller 单文件会改写 TMP，锁路径不能落在临时目录。"""
        import tempfile

        from cftunfun.core.single_instance import lock_path

        path = lock_path()
        self.assertTrue(str(path).endswith(".lock"))
        self.assertIn(".cftunfun", str(path))
        self.assertNotEqual(Path(path).parent, Path(tempfile.gettempdir()))


class TestVersion(unittest.TestCase):
    def test_parse_and_normalize(self):
        from cftunfun.core.version import normalize, parse_version

        self.assertEqual(parse_version("1.2.3")[0], (1, 2, 3, 0))
        self.assertEqual(parse_version("v1.2.3")[0], (1, 2, 3, 0))
        self.assertEqual(parse_version("1.2.3.4")[0], (1, 2, 3, 4))
        self.assertEqual(normalize("v1.3.0"), "1.3.0")
        self.assertEqual(normalize("1.3.0"), "1.3.0")

    def test_invalid_version_raises(self):
        from cftunfun.core.version import VersionParseError, parse_version

        for bad in ("", "abc", "v", "1.x.3"):
            with self.assertRaises(VersionParseError):
                parse_version(bad)

    def test_is_newer(self):
        from cftunfun.core.version import is_newer

        self.assertTrue(is_newer("1.3.0", "1.2.0"))
        self.assertTrue(is_newer("v1.2.1", "1.2.0"))
        self.assertFalse(is_newer("1.2.0", "1.2.0"))
        self.assertFalse(is_newer("1.1.9", "1.2.0"))
        # 预发布低于同号正式版
        self.assertTrue(is_newer("1.2.0", "1.2.0-beta.1"))
        self.assertFalse(is_newer("1.2.0-beta.1", "1.2.0"))
        # 无法解析时不误报可更新
        self.assertFalse(is_newer("garbage", "1.2.0"))
        self.assertFalse(is_newer("1.3.0", "garbage"))


class TestManifestParsing(unittest.TestCase):
    def _valid(self) -> dict:
        return {
            "schema": 1,
            "version": "1.3.0",
            "notes": "测试说明",
            "assets": {
                "cftunfun.exe": {
                    "size": 1234,
                    "sha256": "a" * 64,
                    "url": "https://github.com/o/r/releases/download/v1.3.0/cftunfun.exe",
                }
            },
        }

    def test_valid_manifest(self):
        from cftunfun.infra.update_client import _parse_manifest

        info = _parse_manifest(self._valid(), "https://example", "直连")
        self.assertEqual(info.version, "1.3.0")
        self.assertEqual(info.exe_size, 1234)
        self.assertEqual(info.sha256, "a" * 64)
        self.assertEqual(info.source, "manifest")

    def test_rejects_missing_version(self):
        from cftunfun.infra.update_client import UpdateError, _parse_manifest

        data = self._valid()
        del data["version"]
        with self.assertRaises(UpdateError):
            _parse_manifest(data, "", "直连")

    def test_rejects_bad_sha256(self):
        from cftunfun.infra.update_client import UpdateError, _parse_manifest

        data = self._valid()
        data["assets"]["cftunfun.exe"]["sha256"] = "xyz"
        with self.assertRaises(UpdateError):
            _parse_manifest(data, "", "直连")

    def test_rejects_bad_size(self):
        from cftunfun.infra.update_client import UpdateError, _parse_manifest

        data = self._valid()
        data["assets"]["cftunfun.exe"]["size"] = 0
        with self.assertRaises(UpdateError):
            _parse_manifest(data, "", "直连")

    def test_rejects_non_https_url(self):
        from cftunfun.infra.update_client import UpdateError, _parse_manifest

        data = self._valid()
        data["assets"]["cftunfun.exe"]["url"] = "http://insecure/cftunfun.exe"
        with self.assertRaises(UpdateError):
            _parse_manifest(data, "", "直连")

    def test_api_without_digest_is_refused(self):
        from cftunfun.infra.update_client import UpdateError, _info_from_api

        data = {
            "tag_name": "v1.3.0",
            "assets": [
                {
                    "name": "cftunfun.exe",
                    "size": 100,
                    "browser_download_url": "https://github.com/o/r/download/cftunfun.exe",
                }
            ],
        }
        # 没有 digest → 拒绝自动更新，不允许「无校验安装」
        with self.assertRaises(UpdateError):
            _info_from_api(data, "直连")

    def test_api_with_digest(self):
        from cftunfun.infra.update_client import _info_from_api

        data = {
            "tag_name": "v1.3.0",
            "body": "notes",
            "html_url": "https://github.com/o/r/releases/tag/v1.3.0",
            "assets": [
                {
                    "name": "cftunfun.exe",
                    "size": 100,
                    "digest": "sha256:" + "b" * 64,
                    "browser_download_url": "https://github.com/o/r/download/cftunfun.exe",
                }
            ],
        }
        info = _info_from_api(data, "加速镜像")
        self.assertEqual(info.version, "1.3.0")
        self.assertEqual(info.sha256, "b" * 64)
        self.assertEqual(info.source, "github-api")


class TestDownloadChecksum(unittest.TestCase):
    """校验失败必须删除文件并抛 ChecksumError——这是安全红线。"""

    def _client_with_bytes(self, payload: bytes):
        from cftunfun.infra.update_client import ReleaseClient

        client = ReleaseClient()

        class _Resp:
            status_code = 200

            def iter_content(self, size):
                for i in range(0, len(payload), size):
                    yield payload[i : i + size]

            def close(self):
                pass

        # 替换模块级 _request（download 内部直接调用它），避免真实网络请求
        import cftunfun.infra.update_client as uc

        self._orig_request = uc._request
        uc._request = lambda *a, **kw: _Resp()  # type: ignore[assignment]
        self.addCleanup(lambda: setattr(uc, "_request", self._orig_request))

        # 用真实 RouteChoice：download 会调用 candidates() 做通道回退，
        # 伪造对象缺少该方法（曾经在这里炸过 5 个用例）。
        from cftunfun.infra.net_probe import MIRROR_PREFIX, ProbeResult, RouteChoice

        direct = ProbeResult(name="直连", ok=True, latency=0.1)
        mirror = ProbeResult(
            name="gh-proxy.com", ok=True, latency=0.5, prefix=MIRROR_PREFIX
        )
        client.route = RouteChoice(
            direct=direct, mirror=mirror, use_mirror=False, reason="test",
            probes=[direct, mirror],
        )
        return client

    def test_hash_mismatch_rejected_and_file_removed(self):
        from cftunfun.infra.update_client import ChecksumError, UpdateInfo

        payload = b"malicious-content"
        client = self._client_with_bytes(payload)
        info = UpdateInfo(
            version="1.3.0",
            exe_url="https://github.com/o/r/cftunfun.exe",
            exe_size=len(payload),
            sha256="0" * 64,  # 故意错误
        )
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cftunfun.exe.new"
            with self.assertRaises(ChecksumError):
                client.download(info, target)
            self.assertFalse(target.exists(), "校验失败后不得留下目标文件")
            self.assertFalse(
                target.with_suffix(target.suffix + ".part").exists(), "临时文件也必须清理"
            )

    def test_size_mismatch_rejected(self):
        from cftunfun.infra.update_client import ChecksumError, UpdateInfo
        import hashlib

        payload = b"12345"
        client = self._client_with_bytes(payload)
        info = UpdateInfo(
            version="1.3.0",
            exe_url="https://github.com/o/r/cftunfun.exe",
            exe_size=999,  # 声明大小与实际不符
            sha256=hashlib.sha256(payload).hexdigest(),
        )
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cftunfun.exe.new"
            with self.assertRaises(ChecksumError):
                client.download(info, target)
            self.assertFalse(target.exists())

    def test_oversize_rejected(self):
        from cftunfun.infra.update_client import ChecksumError, UpdateInfo

        payload = b"x" * 100
        client = self._client_with_bytes(payload)
        info = UpdateInfo(
            version="1.3.0",
            exe_url="https://github.com/o/r/cftunfun.exe",
            exe_size=10,  # 实际内容超出声明
            sha256="0" * 64,
        )
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cftunfun.exe.new"
            with self.assertRaises(ChecksumError):
                client.download(info, target)
            self.assertFalse(target.exists())

    def test_correct_hash_succeeds(self):
        from cftunfun.infra.update_client import UpdateInfo
        import hashlib

        payload = b"legit-binary"
        digest = hashlib.sha256(payload).hexdigest()
        client = self._client_with_bytes(payload)
        info = UpdateInfo(
            version="1.3.0",
            exe_url="https://github.com/o/r/cftunfun.exe",
            exe_size=len(payload),
            sha256=digest,
        )
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cftunfun.exe.new"
            result = client.download(info, target)
            self.assertEqual(result, target)
            self.assertTrue(target.exists())
            self.assertEqual(target.read_bytes(), payload)


class TestFetchLatestTagPinning(unittest.TestCase):
    """回归：/releases/latest/download 有 CDN 缓存，会返回上一版清单。
    必须先用 API 取 tag，再按 tag 精确地址取清单。"""

    def _client(self, api_tag: str, manifest_version: str, manifest_available: bool = True):
        import cftunfun.infra.update_client as uc

        requested: list[str] = []

        class _Resp:
            status_code = 200

            def __init__(self, payload):
                self._payload = payload

            def json(self):
                return self._payload

            def close(self):
                pass

        manifest = {
            "schema": 1,
            "version": manifest_version,
            "notes": "",
            "assets": {
                "cftunfun.exe": {
                    "size": 10,
                    "sha256": "a" * 64,
                    "url": f"https://github.com/o/r/releases/download/v{manifest_version}/cftunfun.exe",
                }
            },
        }

        def fake_request(url, *, cancel=None, stream=False):
            requested.append(url)
            if "/releases/latest" in url and "download" not in url:
                return _Resp({"tag_name": api_tag, "assets": [], "html_url": ""})
            if url.endswith("latest.json"):
                if not manifest_available:
                    raise uc.UpdateError("未找到 Release")
                return _Resp(manifest)
            raise uc.UpdateError("unexpected url")

        self._orig = uc._request
        uc._request = fake_request  # type: ignore[assignment]
        self.addCleanup(lambda: setattr(uc, "_request", self._orig))

        client = uc.ReleaseClient()
        # 用真实 RouteChoice：download 会调用 candidates() 做通道回退，
        # 伪造对象缺少该方法（曾经在这里炸过 5 个用例）。
        from cftunfun.infra.net_probe import MIRROR_PREFIX, ProbeResult, RouteChoice

        direct = ProbeResult(name="直连", ok=True, latency=0.1)
        mirror = ProbeResult(
            name="gh-proxy.com", ok=True, latency=0.5, prefix=MIRROR_PREFIX
        )
        client.route = RouteChoice(
            direct=direct, mirror=mirror, use_mirror=False, reason="test",
            probes=[direct, mirror],
        )
        return client, requested

    def test_uses_tag_pinned_url_not_latest_pointer(self):
        client, requested = self._client("v1.3.1", "1.3.1")
        info = client.fetch_latest()
        self.assertEqual(info.version, "1.3.1")
        # 关键断言：绝不请求带缓存的 /releases/latest/download/
        self.assertFalse(
            any("/releases/latest/download/" in u for u in requested),
            f"不应请求 latest 缓存路径，实际请求：{requested}",
        )
        self.assertTrue(any("/releases/download/v1.3.1/latest.json" in u for u in requested))

    def test_version_mismatch_rejected(self):
        # tag 是 1.3.1 但清单写 1.3.0 → 视为清单不可信，回退 API
        client, _ = self._client("v1.3.1", "1.3.0")
        with self.assertRaises(Exception):
            client.fetch_latest()

    def test_falls_back_when_manifest_missing(self):
        client, _ = self._client("v1.3.1", "1.3.1", manifest_available=False)
        # API 的 assets 为空，无 digest → 明确拒绝而非无校验安装
        with self.assertRaises(Exception):
            client.fetch_latest()


class TestBinaryUpdateState(unittest.TestCase):
    """底部「一键安装 / 一键更新网关 / 已安装最新」按钮的判定依据。"""

    def test_not_installed(self):
        from cftunfun.core.models import BinaryStatus

        status = BinaryStatus(found=False, latest_version="2026.12.2")
        self.assertFalse(status.update_available)

    def test_installed_with_newer_remote(self):
        from cftunfun.core.models import BinaryStatus

        status = BinaryStatus(found=True, version="2026.10.3", latest_version="2026.12.2")
        self.assertTrue(status.update_available)

    def test_installed_and_up_to_date(self):
        from cftunfun.core.models import BinaryStatus

        status = BinaryStatus(found=True, version="2026.12.2", latest_version="2026.12.2")
        self.assertFalse(status.update_available)

    def test_unknown_latest_version_never_offers_update(self):
        from cftunfun.core.models import BinaryStatus

        # 查询失败时不能凭猜测提供「一键更新」
        status = BinaryStatus(found=True, version="2026.10.3", update_error="网络不可用")
        self.assertFalse(status.update_available)


class TestNetProbe(unittest.TestCase):
    def test_resolve_url_mirror_only_for_github(self):
        from cftunfun.infra.net_probe import MIRROR_PREFIX, resolve_url

        gh = "https://github.com/o/r/releases/download/v1/cftunfun.exe"
        self.assertEqual(resolve_url(gh, True), MIRROR_PREFIX + gh)
        self.assertEqual(resolve_url(gh, False), gh)
        # 非 GitHub 域名绝不经过第三方镜像
        other = "https://example.com/file.exe"
        self.assertEqual(resolve_url(other, True), other)

    def test_route_choice_availability(self):
        from cftunfun.infra.net_probe import ProbeResult, RouteChoice

        ok = ProbeResult("直连", True, 0.2)
        bad = ProbeResult("加速镜像", False, 0.0, "超时")
        self.assertTrue(RouteChoice(ok, bad, False, "", []).available)
        self.assertFalse(RouteChoice(bad, bad, False, "", []).available)

    def test_mirror_prefixes_include_both_endpoints(self):
        from cftunfun.infra.net_probe import MIRROR_PREFIXES

        self.assertIn("https://gh-proxy.com/", MIRROR_PREFIXES)
        self.assertIn("https://v4.gh-proxy.com/", MIRROR_PREFIXES)

    def test_resolve_url_uses_given_prefix(self):
        from cftunfun.infra.net_probe import resolve_url

        gh = "https://github.com/o/r/releases/download/v1/a.exe"
        self.assertEqual(
            resolve_url(gh, True, "https://v4.gh-proxy.com/"),
            "https://v4.gh-proxy.com/" + gh,
        )

    def test_channel_name_reports_selected_mirror(self):
        from cftunfun.infra.net_probe import ProbeResult, RouteChoice

        direct = ProbeResult("直连", False, 0.0, "TLS 握手失败")
        mirror = ProbeResult("gh-proxy.com", True, 1.05, "", "https://gh-proxy.com/")
        choice = RouteChoice(direct, mirror, True, "", [direct, mirror])
        self.assertIn("gh-proxy.com", choice.channel_name)
        self.assertEqual(choice.mirror_prefix, "https://gh-proxy.com/")

        v4 = ProbeResult("v4.gh-proxy.com", True, 1.34, "", "https://v4.gh-proxy.com/")
        choice2 = RouteChoice(direct, v4, True, "", [direct, v4])
        self.assertIn("v4.gh-proxy.com", choice2.channel_name)

    def test_picks_fastest_mirror(self):
        """多镜像时选延迟最低的可用镜像。"""
        from unittest import mock

        from cftunfun.infra import net_probe

        def fake_probe_one(name, url, timeout, prefix=""):
            if name == "直连":
                return net_probe.ProbeResult(name, False, 0.0, "TLS 握手失败")
            # 让 v4 更快，验证选择不依赖列表顺序
            latency = 0.5 if "v4" in prefix else 1.8
            return net_probe.ProbeResult(name, True, latency, "", prefix)

        # fresh=True 绕开会话缓存：这个用例验证的是探测算法本身
        with mock.patch.object(net_probe, "_probe_one", fake_probe_one):
            choice = net_probe.probe_channels(fresh=True)
        self.assertTrue(choice.use_mirror)
        self.assertEqual(choice.mirror_prefix, "https://v4.gh-proxy.com/")

    def test_direct_wins_when_fast_enough(self):
        from unittest import mock

        from cftunfun.infra import net_probe

        def fake_probe_one(name, url, timeout, prefix=""):
            if name == "直连":
                return net_probe.ProbeResult(name, True, 0.3)
            return net_probe.ProbeResult(name, True, 0.2, "", prefix)

        with mock.patch.object(net_probe, "_probe_one", fake_probe_one):
            choice = net_probe.probe_channels(fresh=True)
        self.assertFalse(choice.use_mirror)
        self.assertIn("直连", choice.channel_name)


if __name__ == "__main__":
    unittest.main()
