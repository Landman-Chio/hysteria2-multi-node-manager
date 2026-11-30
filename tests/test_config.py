import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "v2/lib/config.py"
NODE_BUILDER = ROOT / "v2/lib/node.py"

def run(*args):
    return subprocess.run([sys.executable, str(HELPER), *map(str, args)], check=True, text=True, capture_output=True)

class ConfigHelperTests(unittest.TestCase):
    def test_direct_ipv4_outbound(self):
        doc = yaml.safe_load(run("outbound-write", "v4", "direct", "203.0.113.10", "", "").stdout)
        self.assertEqual(doc["direct"]["bindIPv4"], "203.0.113.10")
        self.assertEqual(doc["type"], "direct")

    def test_socks5_credentials(self):
        doc = yaml.safe_load(run("outbound-write", "hk", "socks5", "127.0.0.1:1080", "alice", "secret").stdout)
        self.assertEqual(doc["socks5"]["username"], "alice")
        self.assertEqual(doc["socks5"]["password"], "secret")

    def test_socks5_bracketed_ipv6(self):
        doc = yaml.safe_load(run("outbound-write", "v6proxy", "socks5", "[2001:db8::1]:1080", "", "").stdout)
        self.assertEqual(doc["socks5"]["addr"], "[2001:db8::1]:1080")

    def test_invalid_direct_address_rejected(self):
        result = subprocess.run([sys.executable, str(HELPER), "outbound-write", "bad", "direct",
                                 "2001:db8::1", "", ""], text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)

    def test_bind_device_conflict_rejected(self):
        result = subprocess.run([sys.executable, str(HELPER), "outbound-write", "bad", "direct",
                                 "203.0.113.10", "", "eth0"], text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)

    def test_apply_outbound_sets_default_first_and_preserves_other(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.yaml"
            profile = Path(tmp) / "socks.yaml"
            cfg.write_text(yaml.safe_dump({"outbounds": [{"name": "default", "type": "direct"},
                                                        {"name": "backup", "type": "direct"}]}))
            profile.write_text(yaml.safe_dump({"name": "hk", "type": "socks5",
                                               "socks5": {"addr": "127.0.0.1:1080"}}))
            run("apply-outbound", cfg, profile)
            doc = yaml.safe_load(cfg.read_text())
            self.assertEqual(doc["outbounds"][0]["name"], "hk")
            self.assertIn("backup", [x["name"] for x in doc["outbounds"]])

    def test_apply_direct_is_atomic_and_keeps_private_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.yaml"
            cfg.write_text(yaml.safe_dump({"outbounds": [{"name": "proxy", "type": "socks5"},
                                                          {"name": "default", "type": "socks5"}]}))
            run("apply-direct", cfg)
            doc = yaml.safe_load(cfg.read_text())
            self.assertEqual(doc["outbounds"][0]["type"], "direct")
            self.assertIn("proxy", [x["name"] for x in doc["outbounds"]])
            if os.name == "posix":
                self.assertEqual(cfg.stat().st_mode & 0o777, 0o600)

    def test_acl_rule_file_and_config_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.yaml"
            routes = Path(tmp) / "routes.yaml"
            cfg.write_text(yaml.safe_dump({"outbounds": [{"name": "hk", "type": "socks5"}]}))
            run("route-add", cfg, routes, "hk", 'suffix("example.com")')
            self.assertEqual(yaml.safe_load(routes.read_text())[0]["outbound"], "hk")
            self.assertEqual(yaml.safe_load(cfg.read_text())["acl"]["rulesFile"], str(routes))

    def test_acl_add_preserves_existing_inline_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.yaml"
            routes = Path(tmp) / "routes.yaml"
            cfg.write_text(yaml.safe_dump({
                "outbounds": [{"name": "hk", "type": "socks5"}],
                "acl": {"rules": [{"outbound": "reject", "match": 'suffix("blocked.example")'}]}
            }))
            run("route-add", cfg, routes, "hk", 'suffix("example.com")')
            rules = yaml.safe_load(routes.read_text())
            self.assertEqual(len(rules), 2)
            self.assertEqual(rules[0]["outbound"], "reject")

    @unittest.skipUnless(os.name == "posix", "POSIX fake-curl test only")
    def test_outbound_probe_uses_private_curl_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.yaml"
            fakebin = Path(tmp) / "bin"
            fakebin.mkdir()
            curl = fakebin / "curl"
            curl.write_text("""#!/bin/sh
while [ "$#" -gt 0 ]; do
  if [ "$1" = "--config" ]; then cat "$2" > "$CURL_CONFIG_LOG"; fi
  printf '%s\\n' "$1" >> "$CURL_ARGS_LOG"
  shift
done
echo 198.51.100.8
""")
            curl.chmod(0o755)
            cfg.write_text(yaml.safe_dump({"outbounds": [{"name": "private", "type": "socks5",
                "socks5": {"addr": "127.0.0.1:1080", "username": "user", "password": "p@ss"}}]}))
            env = os.environ.copy()
            env["PATH"] = str(fakebin) + os.pathsep + env["PATH"]
            env["CURL_CONFIG_LOG"] = str(Path(tmp) / "curl.conf")
            env["CURL_ARGS_LOG"] = str(Path(tmp) / "curl.args")
            result = subprocess.run([sys.executable, str(HELPER), "probe-outbounds", str(cfg)],
                                    env=env, text=True, capture_output=True, check=True)
            self.assertIn("egress=198.51.100.8", result.stdout)
            self.assertIn("proxy-user = \"user:p@ss\"", Path(env["CURL_CONFIG_LOG"]).read_text())
            self.assertNotIn("p@ss", Path(env["CURL_ARGS_LOG"]).read_text())

    def test_node_builder_creates_hop_listener(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "node" / "config.yaml"
            profile = Path(tmp) / "outbound.yaml"
            profile.write_text(yaml.safe_dump({"name": "default", "type": "direct", "direct": {"mode": "auto"}}))
            subprocess.run([sys.executable, str(NODE_BUILDER), str(cfg), "hy.example.com",
                            "30000", "30100", "/tmp/fullchain.pem", "/tmp/privkey.pem",
                            "a" * 48, str(profile), "obfs-secret", "string", "hello", str(Path(tmp) / "www")], check=True)
            doc = yaml.safe_load(cfg.read_text())
            self.assertEqual(doc["listen"], ":30000-30100")
            self.assertEqual(doc["tls"]["cert"], "/tmp/fullchain.pem")
            self.assertEqual(doc["auth"]["password"], "a" * 48)
            self.assertEqual(doc["obfs"]["salamander"]["password"], "obfs-secret")
            self.assertEqual(doc["masquerade"]["string"]["content"], "hello")

if __name__ == "__main__":
    unittest.main()
