import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("hy2_web_failures", ROOT / "v2/lib/web.py")
WEB = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(WEB)


class WebFailureInjectionTests(unittest.TestCase):
    """Verify transactional rollback with all state confined to a temp directory."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name) / "hysteria2-hop"
        self.nodes = self.base / "nodes"
        self.state = self.base / ".manager-v2"
        self.outbounds = self.state / "outbounds"
        self.backups = self.state / "web-backups"
        self.nodes.mkdir(parents=True)
        self.outbounds.mkdir(parents=True)
        self.node_id = "node-a"
        self.folder = self.nodes / self.node_id
        self.folder.mkdir()
        (self.folder / "node.id").write_text(self.node_id, encoding="utf-8")
        (self.folder / "node.json").write_text(json.dumps({
            "id": self.node_id, "domain": "hy.example.test", "start": 31000, "end": 31100
        }), encoding="utf-8")
        self.config = self.folder / "config.yaml"
        self.original_config = {
            "listen": ":31000-31100",
            "tls": {"cert": "/tmp/original-cert.pem", "key": "/tmp/original-key.pem"},
            "auth": {"type": "password", "password": "original-password-123"},
            "outbounds": [{"name": "default", "type": "direct", "direct": {"mode": "auto"}}],
        }
        self.config.write_text(yaml.safe_dump(self.original_config, sort_keys=False), encoding="utf-8")
        (self.folder / "client.yaml").write_text("original-client-config\n", encoding="utf-8")
        links = self.folder / "links"
        links.mkdir()
        (links / "v2rayng.txt").write_text("original-share-link\n", encoding="utf-8")
        self.profile = self.outbounds / "edge.yaml"
        self.profile.write_text(
            "name: edge\ntype: socks5\nsocks5:\n  addr: 127.0.0.1:1080\n",
            encoding="utf-8",
        )
        self.patches = [
            mock.patch.object(WEB, "BASE", self.base),
            mock.patch.object(WEB, "STATE", self.state),
            mock.patch.object(WEB, "NODE_DIR", self.nodes),
            mock.patch.object(WEB, "OUTBOUND_DIR", self.outbounds),
            mock.patch.object(WEB, "BACKUP_DIR", self.backups),
            mock.patch.object(WEB, "LIB", ROOT / "v2/lib"),
            mock.patch.object(WEB, "node_ids", return_value=[self.node_id]),
        ]
        for patcher in self.patches:
            patcher.start()

    def tearDown(self):
        for patcher in reversed(self.patches):
            patcher.stop()
        self.tmp.cleanup()

    def read_config(self):
        return yaml.safe_load(self.config.read_text(encoding="utf-8"))

    @staticmethod
    def run_without_systemd(args, timeout=20):
        if args and args[0] == "systemctl":
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        command = list(args)
        if command and command[0] == "python3":
            command[0] = sys.executable
        return subprocess.run(command, capture_output=True, text=True, timeout=timeout)

    def test_update_restart_failure_restores_config_and_client_assets(self):
        calls = {"count": 0}
        rollback_restarts = []

        def fail_first_restart(node, action):
            calls["count"] += 1
            raise RuntimeError("injected systemd restart failure")

        def record_systemd(args, timeout=20):
            if args and args[:2] == ["systemctl", "restart"]:
                rollback_restarts.append(list(args))
            return self.run_without_systemd(args, timeout)

        with mock.patch.object(WEB, "service_action", side_effect=fail_first_restart), \
             mock.patch.object(WEB, "run", side_effect=record_systemd):
            with self.assertRaisesRegex(RuntimeError, "injected"):
                WEB.update_node({"id": self.node_id, "auth": "replacement-password-123"})

        self.assertEqual(calls["count"], 1)
        self.assertEqual(len(rollback_restarts), 1, "rollback should restart the restored service")
        self.assertEqual(self.read_config(), self.original_config)
        self.assertEqual((self.folder / "client.yaml").read_text(encoding="utf-8"), "original-client-config\n")
        self.assertEqual((self.folder / "links/v2rayng.txt").read_text(encoding="utf-8"), "original-share-link\n")
        self.assertTrue(list(self.backups.glob("web-edit-*")))

    def test_update_backup_failure_does_not_touch_config_or_service(self):
        with mock.patch.object(WEB, "backup_dir", side_effect=OSError("injected backup failure")), \
             mock.patch.object(WEB, "service_action") as service:
            with self.assertRaisesRegex(OSError, "injected backup failure"):
                WEB.update_node({"id": self.node_id, "auth": "replacement-password-123"})
        self.assertEqual(self.read_config(), self.original_config)
        service.assert_not_called()

    def test_assign_restart_failure_restores_original_outbound_config(self):
        calls = {"count": 0}

        def fail_first_restart(node, action):
            calls["count"] += 1
            if calls["count"] == 1:
                raise RuntimeError("injected restart failure")

        with mock.patch.object(WEB, "service_action", side_effect=fail_first_restart), \
             mock.patch.object(WEB, "run", side_effect=self.run_without_systemd):
            with self.assertRaisesRegex(RuntimeError, "injected"):
                WEB.assign_outbound(self.node_id, "edge")

        self.assertEqual(calls["count"], 1)
        self.assertEqual(self.read_config(), self.original_config)
        self.assertTrue(list(self.backups.glob("web-edit-*")))

    def test_assign_config_generation_failure_keeps_original_config(self):
        with mock.patch.object(WEB, "run", return_value=SimpleNamespace(
            returncode=1, stdout="", stderr="injected config write failure"
        )), mock.patch.object(WEB, "service_action") as service:
            with self.assertRaisesRegex(RuntimeError, "injected config write failure"):
                WEB.assign_outbound(self.node_id, "edge")
        self.assertEqual(self.read_config(), self.original_config)
        service.assert_not_called()


if __name__ == "__main__":
    unittest.main()
