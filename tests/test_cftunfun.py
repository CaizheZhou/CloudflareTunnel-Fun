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


if __name__ == "__main__":
    unittest.main()
