import importlib.util
import os
import subprocess
import unittest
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

if __name__ == "__main__":
    unittest.main()
