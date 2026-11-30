import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "v2/lib"))
SPEC = importlib.util.spec_from_file_location("hy2_cert_renew_hook", ROOT / "v2/lib/cert_renew_hook.py")
HOOK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(HOOK)


class CertificateRenewalHookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.base = self.root / "hysteria2-hop"
        self.nodes = self.base / "nodes"
        self.nodes.mkdir(parents=True)
        self.lineage = self.root / "letsencrypt" / "live" / "node.example.com"
        self.lineage.mkdir(parents=True)
        (self.lineage / "fullchain.pem").write_text("renewed-cert")
        (self.lineage / "privkey.pem").write_text("renewed-key")
        self.log = self.root / "renew.log"

    def tearDown(self):
        self.tmp.cleanup()

    def add_node(self, folder_name, node_id, cert_path, domain, main=False):
        folder = self.base if main else self.nodes / folder_name
        if not main:
            folder.mkdir(parents=True)
            (folder / "node.id").write_text(node_id, encoding="utf-8")
            (folder / "node.json").write_text(json.dumps({"domain": domain}), encoding="utf-8")
        config = {"tls": {"cert": cert_path, "key": str(self.lineage / "privkey.pem")}}
        if main:
            config["tls"]["sni"] = domain
        (folder / "config.yaml").write_text(__import__("yaml").safe_dump(config), encoding="utf-8")
        return node_id

    def test_shared_certificate_restarts_only_matching_active_nodes(self):
        cert = str(self.lineage / "fullchain.pem")
        self.add_node("node-a", "edge-a", cert, "node.example.com")
        self.add_node("node-b", "edge-b", cert, "node.example.com")
        self.add_node("node-c", "edge-c", str(self.root / "other" / "fullchain.pem"), "other.example.com")
        calls = []
        def runner(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, "active", "")
        result = HOOK.process_renewal(str(self.lineage), base=self.base, log_path=self.log,
            runner=runner, validator=lambda *args: {"status": "valid"})
        self.assertCountEqual(result["restarted"], ["edge-a", "edge-b"])
        self.assertEqual(result["matched"], ["edge-a", "edge-b"])
        self.assertEqual(sum(1 for x in calls if x[1] == "restart"), 2)
        self.assertTrue(self.log.is_file())

    def test_stopped_node_is_not_started_or_restarted(self):
        cert = str(self.lineage / "fullchain.pem")
        self.add_node("node-a", "edge-a", cert, "node.example.com")
        calls = []
        def runner(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 3, "", "inactive") if args[1] == "is-active" else subprocess.CompletedProcess(args, 0, "", "")
        result = HOOK.process_renewal(str(self.lineage), base=self.base, log_path=self.log,
            runner=runner, validator=lambda *args: {"status": "valid"})
        self.assertEqual(result["skipped"][0]["node"], "edge-a")
        self.assertFalse(any(x[1] == "restart" for x in calls))

    def test_invalid_renewed_certificate_does_not_restart_node(self):
        cert = str(self.lineage / "fullchain.pem")
        self.add_node("node-a", "edge-a", cert, "node.example.com")
        calls = []
        def runner(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, "active", "")
        def invalid(*args):
            raise ValueError("certificate invalid")
        result = HOOK.process_renewal(str(self.lineage), base=self.base, log_path=self.log,
            runner=runner, validator=invalid)
        self.assertEqual(result["failed"][0]["node"], "edge-a")
        self.assertFalse(any(x[1] == "restart" for x in calls))

    def test_failure_on_one_node_does_not_prevent_other_node_restart(self):
        cert = str(self.lineage / "fullchain.pem")
        self.add_node("node-a", "edge-a", cert, "node.example.com")
        self.add_node("node-b", "edge-b", cert, "node.example.com")
        def runner(args, **kwargs):
            if args[1] == "restart" and args[2] == "hysteria2-hop-n" + __import__("hashlib").sha256(b"edge-a").hexdigest()[:16]:
                return subprocess.CompletedProcess(args, 1, "", "restart failed")
            return subprocess.CompletedProcess(args, 0, "active", "")
        result = HOOK.process_renewal(str(self.lineage), base=self.base, log_path=self.log,
            runner=runner, validator=lambda *args: {"status": "valid"})
        self.assertEqual(len(result["failed"]), 1)
        self.assertEqual(result["failed"][0]["node"], "edge-a")
        self.assertEqual(result["restarted"], ["edge-b"])

    def test_unrelated_lineage_does_not_touch_nodes(self):
        cert = str(self.lineage / "fullchain.pem")
        self.add_node("node-a", "edge-a", cert, "node.example.com")
        other = self.root / "letsencrypt" / "live" / "unrelated.example.com"
        other.mkdir(parents=True)
        (other / "fullchain.pem").write_text("other-cert")
        with mock.patch.object(HOOK, "inspect_certificate_pair") as validate:
            result = HOOK.process_renewal(str(other), base=self.base, log_path=self.log,
                runner=mock.Mock(), validator=validate)
        self.assertEqual(result["matched"], [])
        validate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
