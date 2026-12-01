import importlib.util
import json
import os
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
        self.state = self.base / ".manager-v2"

    def tearDown(self):
        self.tmp.cleanup()

    def add_node(self, folder_name, node_id, cert_path=None, domain="node.example.com", main=False):
        folder = self.base if main else self.nodes / folder_name
        if not main:
            folder.mkdir(parents=True)
            (folder / "node.id").write_text(node_id, encoding="utf-8")
            (folder / "node.json").write_text(json.dumps({"domain": domain}), encoding="utf-8")
        cert_path = cert_path or str(self.lineage / "fullchain.pem")
        config = {"tls": {"cert": cert_path, "key": str(self.lineage / "privkey.pem")}}
        if main:
            config["tls"]["sni"] = domain
        (folder / "config.yaml").write_text(__import__("yaml").safe_dump(config), encoding="utf-8")
        return node_id

    def snapshot(self):
        # Simulate Certbot's pre-hook while live/ still contains the old pair.
        (self.lineage / "fullchain.pem").write_text("old-cert")
        (self.lineage / "privkey.pem").write_text("old-key")
        result = HOOK.backup_referenced_certificates(base=self.base, state_dir=self.state)
        self.assertFalse(result["failed"], result)
        (self.lineage / "fullchain.pem").write_text("renewed-cert")
        (self.lineage / "privkey.pem").write_text("renewed-key")

    def run_renewal(self, runner, validator=None):
        return HOOK.process_renewal(str(self.lineage), base=self.base, state_dir=self.state,
            log_path=self.log, runner=runner, validator=validator or (lambda *args: {"status": "valid"}))

    def test_pre_hook_backs_up_real_old_certificate_bytes_and_private_key(self):
        self.add_node("node-a", "edge-a")
        result = HOOK.backup_referenced_certificates(base=self.base, state_dir=self.state)
        self.assertEqual(len(result["created"]), 1)
        manifest = HOOK._load_snapshot(self.state, self.lineage)
        self.assertEqual(Path(manifest["cert"]).read_text(), "renewed-cert")
        self.assertEqual(Path(manifest["key"]).read_text(), "renewed-key")
        if os.name != "nt":
            self.assertEqual(Path(manifest["key"]).stat().st_mode & 0o777, 0o600)

    def test_shared_certificate_restarts_only_matching_active_nodes(self):
        cert = str(self.lineage / "fullchain.pem")
        self.add_node("node-a", "edge-a", cert)
        self.add_node("node-b", "edge-b", cert)
        self.add_node("node-c", "edge-c", str(self.root / "other" / "fullchain.pem"), "other.example.com")
        self.snapshot()
        calls = []
        def runner(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, "active", "")
        result = self.run_renewal(runner)
        self.assertCountEqual(result["restarted"], ["edge-a", "edge-b"])
        self.assertEqual(result["matched"], ["edge-a", "edge-b"])
        self.assertEqual(sum(1 for x in calls if x[1] == "restart"), 2)
        self.assertTrue(self.log.is_file())

    def test_missing_node_domain_rolls_back_renewed_lineage(self):
        self.add_node("node-a", "edge-a", domain="")
        self.snapshot()
        calls = []
        def runner(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, "active", "")
        validate = mock.Mock()
        result = self.run_renewal(runner, validate)
        self.assertEqual(result["rolled_back"], ["edge-a"])
        self.assertTrue(result["failed"][0]["rolled_back"])
        validate.assert_not_called()
        config = __import__("yaml").safe_load((self.nodes / "node-a" / "config.yaml").read_text())
        self.assertEqual(Path(config["tls"]["cert"]).read_text(), "old-cert")
        self.assertEqual(sum(1 for item in calls if item[1] == "restart"), 1)

    def test_stopped_node_is_not_started_or_restarted(self):
        self.add_node("node-a", "edge-a")
        self.snapshot()
        calls = []
        def runner(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 3, "", "inactive") if args[1] == "is-active" else subprocess.CompletedProcess(args, 0, "", "")
        result = self.run_renewal(runner)
        self.assertEqual(result["skipped"][0]["node"], "edge-a")
        self.assertFalse(any(x[1] == "restart" for x in calls))

    def test_invalid_renewed_certificate_restores_old_pair_and_active_service(self):
        self.add_node("node-a", "edge-a")
        self.snapshot()
        calls = []
        def runner(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, "active", "")
        def invalid(*args):
            raise ValueError("certificate invalid")
        result = self.run_renewal(runner, invalid)
        self.assertEqual(result["failed"][0]["node"], "edge-a")
        self.assertTrue(result["failed"][0]["rolled_back"])
        self.assertEqual(result["rolled_back"], ["edge-a"])
        self.assertEqual(sum(1 for x in calls if x[1] == "restart"), 1)
        config = __import__("yaml").safe_load((self.nodes / "node-a" / "config.yaml").read_text())
        self.assertEqual(Path(config["tls"]["cert"]).read_text(), "old-cert")
        self.assertEqual(Path(config["tls"]["key"]).read_text(), "old-key")

    def test_restart_failure_restores_old_cert_copy_and_service(self):
        self.add_node("node-a", "edge-a")
        self.snapshot()
        restart_count = {"value": 0}
        def runner(args, **kwargs):
            if args[1] == "is-active":
                return subprocess.CompletedProcess(args, 0, "active", "")
            restart_count["value"] += 1
            if restart_count["value"] == 1:
                return subprocess.CompletedProcess(args, 1, "", "new cert startup failed")
            return subprocess.CompletedProcess(args, 0, "", "")
        result = self.run_renewal(runner)
        self.assertEqual(result["rolled_back"], ["edge-a"])
        self.assertTrue(result["failed"][0]["rolled_back"])
        config = __import__("yaml").safe_load((self.nodes / "node-a" / "config.yaml").read_text())
        self.assertNotEqual(config["tls"]["cert"], str(self.lineage / "fullchain.pem"))
        self.assertEqual(Path(config["tls"]["cert"]).read_text(), "old-cert")
        self.assertEqual(Path(config["tls"]["key"]).read_text(), "old-key")
        self.assertTrue((self.nodes / "node-a" / ".cert-renewal.json").is_file())

    def test_rolled_back_node_is_retried_on_next_renewal(self):
        self.add_node("node-a", "edge-a")
        self.snapshot()
        restart_count = {"value": 0}
        def fail_once(args, **kwargs):
            if args[1] == "is-active":
                return subprocess.CompletedProcess(args, 0, "active", "")
            restart_count["value"] += 1
            return subprocess.CompletedProcess(args, 1, "", "failed") if restart_count["value"] == 1 else subprocess.CompletedProcess(args, 0, "", "")
        first = self.run_renewal(fail_once)
        self.assertEqual(first["rolled_back"], ["edge-a"])
        # A later Certbot run takes a fresh pre-renewal snapshot from the fallback paths.
        result = HOOK.backup_referenced_certificates(base=self.base, state_dir=self.state)
        self.assertFalse(result["failed"], result)
        second = self.run_renewal(lambda args, **kw: subprocess.CompletedProcess(args, 0, "active", ""))
        self.assertEqual(second["restarted"], ["edge-a"])
        config = __import__("yaml").safe_load((self.nodes / "node-a" / "config.yaml").read_text())
        self.assertEqual(HOOK._absolute(config["tls"]["cert"]),
                         HOOK._absolute(self.lineage / "fullchain.pem"))
        self.assertFalse((self.nodes / "node-a" / ".cert-renewal.json").exists())

    def test_failure_on_one_node_does_not_prevent_other_node_restart(self):
        self.add_node("node-a", "edge-a")
        self.add_node("node-b", "edge-b")
        self.snapshot()
        restart_count = {"value": 0}
        def runner(args, **kwargs):
            if args[1] == "restart" and args[2] == HOOK._node_service("edge-a"):
                restart_count["value"] += 1
                if restart_count["value"] == 1:
                    return subprocess.CompletedProcess(args, 1, "", "restart failed")
            return subprocess.CompletedProcess(args, 0, "active", "")
        result = self.run_renewal(runner)
        self.assertEqual(len(result["failed"]), 1)
        self.assertEqual(result["failed"][0]["node"], "edge-a")
        self.assertEqual(result["rolled_back"], ["edge-a"])
        self.assertEqual(result["restarted"], ["edge-b"])

    def test_unrelated_lineage_does_not_touch_nodes(self):
        cert = str(self.lineage / "fullchain.pem")
        self.add_node("node-a", "edge-a", cert)
        other = self.root / "letsencrypt" / "live" / "unrelated.example.com"
        other.mkdir(parents=True)
        (other / "fullchain.pem").write_text("other-cert")
        with mock.patch.object(HOOK, "inspect_certificate_pair") as validate:
            result = HOOK.process_renewal(str(other), base=self.base, state_dir=self.state,
                log_path=self.log, runner=mock.Mock(), validator=validate)
        self.assertEqual(result["matched"], [])
        validate.assert_not_called()

    def test_missing_pre_hook_backup_fails_closed(self):
        self.add_node("node-a", "edge-a")
        result = self.run_renewal(lambda args, **kw: subprocess.CompletedProcess(args, 0, "active", ""))
        self.assertEqual(result["failed"][0]["node"], "edge-a")


if __name__ == "__main__":
    unittest.main()
