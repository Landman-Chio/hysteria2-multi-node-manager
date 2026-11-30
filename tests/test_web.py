import importlib.util
import subprocess
import unittest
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

    def test_socks5_outbound_builder(self):
        doc = yaml.safe_load(WEB.make_outbound({"id":"edge","type":"socks5","addr":"127.0.0.1:1080","username":"alice","password":"secret"}))
        self.assertEqual(doc["type"], "socks5")
        self.assertEqual(doc["socks5"]["username"], "alice")

    def test_http_outbound_builder_rejects_non_http_url(self):
        with self.assertRaises(ValueError):
            WEB.make_outbound({"id":"bad","type":"http","url":"file:///etc/passwd"})

    def test_common_shell_id_mapping_matches_web_mapping(self):
        command = 'source "$1"; valid_id "main" && valid_id "香港/节点-01" && [[ "$(node_slug "香港/节点-01")" == "'" + WEB.node_slug("香港/节点-01") + "'" ]] && [[ "$(node_service "香港/节点-01")" == "'" + WEB.node_service("香港/节点-01") + "'" ]]'
        subprocess.run(["bash", "-c", command, "test", str(ROOT / "v2/lib/common.sh")], check=True)

if __name__ == "__main__":
    unittest.main()
