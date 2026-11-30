import importlib.util
import os
import subprocess
import unittest
from unittest import mock
import tempfile
import shutil
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("hy2_web", ROOT / "v2/lib/web.py")
WEB = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(WEB)

class WebPanelValidationTests(unittest.TestCase):
    def test_node_id_accepts_requested_unicode_and_separators(self):
        for value in ("香港节点", "香港/节点-01", "node.v2", "a-b_c"):
            self.assertTrue(WEB.valid_node_id(value), value)

    def test_node_id_rejects_path_traversal(self):
        for value in ("", "main", "../escape", "a/../b", "a//b", "/root", "a/"):
            self.assertFalse(WEB.valid_node_id(value), value)

    def test_complex_node_ids_have_safe_stable_paths_and_units(self):
        value = "香港/节点.v2-01"
        self.assertEqual(WEB.node_slug(value), WEB.node_slug(value))
        self.assertTrue(WEB.node_slug(value).startswith("id-"))
        self.assertTrue(WEB.node_service(value).startswith("hysteria2-hop-n"))
        self.assertNotIn("/", WEB.node_service(value))

    def test_simple_node_ids_keep_legacy_path_and_unit_names(self):
        self.assertEqual(WEB.node_slug("hk_01"), "hk_01")
        self.assertEqual(WEB.node_service("hk_01"), "hysteria2-hop-hk_01")

    def test_outbound_id_rejects_path_traversal_and_invalid_names(self):
        for value in ("../escape", "a/b", "", "含中文", "x" * 33):
            self.assertFalse(WEB.valid_outbound_id(value), value)
        self.assertTrue(WEB.valid_outbound_id("edge-01"))
        with self.assertRaises(ValueError):
            WEB.make_outbound({"id":"../escape","type":"socks5","addr":"127.0.0.1:1080"})

    def test_socks5_outbound_builder(self):
        doc = yaml.safe_load(WEB.make_outbound({"id":"edge","type":"socks5","addr":"127.0.0.1:1080","username":"alice","password":"secret"}))
        self.assertEqual(doc["type"], "socks5")
        self.assertEqual(doc["socks5"]["username"], "alice")

    def test_http_outbound_builder_rejects_non_http_url(self):
        with self.assertRaises(ValueError):
            WEB.make_outbound({"id":"bad","type":"http","url":"file:///etc/passwd"})

    def test_share_links_are_generated_with_encoded_node_id(self):
        old_dir = WEB.NODE_DIR
        try:
            with tempfile.TemporaryDirectory() as tmp:
                WEB.NODE_DIR = Path(tmp) / "nodes"
                node = "香港/节点.v2"
                folder = WEB.node_dir(node)
                folder.mkdir(parents=True)
                uri = WEB.sync_client_assets(node, {"domain":"hy.example.com","start":30000,"end":30100}, {"auth":{"password":"a-secret-token"}})
                self.assertIn("%E9%A6%99%E6%B8%AF%2F%E8%8A%82%E7%82%B9.v2", uri)
                self.assertEqual((folder/"links/v2rayng.txt").read_text().strip(), uri)
                self.assertTrue((folder/"client.yaml").is_file())
        finally:
            WEB.NODE_DIR = old_dir

    @unittest.skipUnless(shutil.which("bash"), "Bash is not installed on this platform")
    @unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "Bash POSIX test only")
    def test_common_shell_id_mapping_matches_web_mapping(self):
        command = """source "$1"; valid_id "main" && valid_id "香港/节点-01" && test "$(node_slug "香港/节点-01")" = "{}" && test "$(node_service "香港/节点-01")" = "{}" """.format(WEB.node_slug("香港/节点-01"), WEB.node_service("香港/节点-01"))
        subprocess.run(["bash", "-c", command, "test", str(ROOT / "v2/lib/common.sh")], check=True)



    def test_new_node_can_request_and_use_lets_encrypt_certificate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            binary = root / "hysteria"
            binary.write_text("fake")
            destination = root / "node"
            systemd = root / "systemd"
            systemd.mkdir()
            outbounds = root / "outbounds"
            outbounds.mkdir()
            calls = []
            def fake_run(args, timeout=20):
                calls.append(list(args))
                if len(args) > 1 and str(args[1]).endswith("node.py"):
                    Path(args[2]).write_text(yaml.safe_dump({
                        "tls": {"cert": args[5], "key": args[6]},
                        "auth": {"password": args[7]},
                    }), encoding="utf-8")
                if len(args) > 2 and args[2] == "outbound-write":
                    return subprocess.CompletedProcess(args, 0, "type: direct\n", "")
                if len(args) > 1 and args[1] == "is-active":
                    return subprocess.CompletedProcess(args, 0, "active\n", "")
                return subprocess.CompletedProcess(args, 0, "", "")
            with mock.patch.object(WEB, "HY_BIN", binary), \
                 mock.patch.object(WEB, "node_ids", return_value=[]), \
                 mock.patch.object(WEB, "node_dir", return_value=destination), \
                 mock.patch.object(WEB, "SYSTEMD_DIR", systemd), \
                 mock.patch.object(WEB, "OUTBOUND_DIR", outbounds), \
                 mock.patch.object(WEB, "run", side_effect=fake_run), \
                 mock.patch.object(WEB, "issue_acme_certificate", return_value={
                     "cert":"/etc/letsencrypt/live/node.example.com/fullchain.pem",
                     "key":"/etc/letsencrypt/live/node.example.com/privkey.pem",
                 }) as issue, \
                 mock.patch.object(WEB, "write_node_metadata", return_value={
                     "domain":"node.example.com","start":30000,"end":30100,
                 }), \
                 mock.patch.object(WEB, "sync_client_assets", return_value="hysteria2://sample"), \
                 mock.patch.object(WEB.time, "sleep"):
                result = WEB._create_node_unlocked({
                    "id":"edge-acme","domain":"node.example.com",
                    "start":30000,"end":30100,"acme_email":"admin@example.com",
                    "auth":"a"*24,"masq":"none",
                })
            self.assertEqual(result["id"], "edge-acme")
            issue.assert_called_once_with("node.example.com", "admin@example.com")
            node_call = next(call for call in calls if len(call) > 1 and str(call[1]).endswith("node.py"))
            self.assertEqual(node_call[6], str(Path("/etc/letsencrypt/live/node.example.com/fullchain.pem")))
            self.assertEqual(node_call[7], str(Path("/etc/letsencrypt/live/node.example.com/privkey.pem")))

    def test_new_node_can_request_cloudflare_dns01_certificate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            binary = root / "hysteria"
            binary.write_text("fake")
            destination = root / "node"
            systemd = root / "systemd"
            systemd.mkdir()
            outbounds = root / "outbounds"
            outbounds.mkdir()
            calls = []
            def fake_run(args, timeout=20):
                calls.append(list(args))
                if len(args) > 1 and str(args[1]).endswith("node.py"):
                    Path(args[2]).write_text(yaml.safe_dump({
                        "tls": {"cert": args[5], "key": args[6]},
                        "auth": {"password": args[7]},
                    }), encoding="utf-8")
                if len(args) > 2 and args[2] == "outbound-write":
                    return subprocess.CompletedProcess(args, 0, "type: direct\\n", "")
                if len(args) > 1 and args[1] == "is-active":
                    return subprocess.CompletedProcess(args, 0, "active\\n", "")
                return subprocess.CompletedProcess(args, 0, "", "")
            token = "cf-test-token-never-returned"
            with mock.patch.object(WEB, "HY_BIN", binary), \
                 mock.patch.object(WEB, "node_ids", return_value=[]), \
                 mock.patch.object(WEB, "node_dir", return_value=destination), \
                 mock.patch.object(WEB, "SYSTEMD_DIR", systemd), \
                 mock.patch.object(WEB, "OUTBOUND_DIR", outbounds), \
                 mock.patch.object(WEB, "run", side_effect=fake_run), \
                 mock.patch.object(WEB, "issue_acme_certificate_dns01", return_value={
                     "cert":"/etc/letsencrypt/live/node.example.com/fullchain.pem",
                     "key":"/etc/letsencrypt/live/node.example.com/privkey.pem",
                 }) as issue, \
                 mock.patch.object(WEB, "issue_acme_certificate") as http_issue, \
                 mock.patch.object(WEB, "write_node_metadata", return_value={
                     "domain":"node.example.com","start":30000,"end":30100,
                 }), \
                 mock.patch.object(WEB, "sync_client_assets", return_value="hysteria2://sample"), \
                 mock.patch.object(WEB.time, "sleep"):
                result = WEB._create_node_unlocked({
                    "id":"edge-dns01","domain":"node.example.com",
                    "start":30000,"end":30100,"acme_email":"admin@example.com",
                    "cloudflare_api_token":token,"auth":"a"*24,"masq":"none",
                })
            self.assertEqual(result["id"], "edge-dns01")
            issue.assert_called_once_with("node.example.com", "admin@example.com", token)
            http_issue.assert_not_called()
            node_call = next(call for call in calls if len(call) > 1 and str(call[1]).endswith("node.py"))
            self.assertEqual(node_call[6], str(Path("/etc/letsencrypt/live/node.example.com/fullchain.pem")))
            self.assertEqual(node_call[7], str(Path("/etc/letsencrypt/live/node.example.com/privkey.pem")))

    def test_cloudflare_token_without_email_is_rejected_before_certificate_issue(self):
        with mock.patch.object(WEB, "issue_acme_certificate_dns01") as issue:
            with self.assertRaisesRegex(ValueError, "必须填写 Let’s Encrypt 联系邮箱"):
                WEB._create_node_unlocked({
                    "id":"edge-dns01","domain":"node.example.com",
                    "start":30000,"end":30100,
                    "cloudflare_api_token":"cf-token",
                })
            issue.assert_not_called()

if __name__ == "__main__":
    unittest.main()
