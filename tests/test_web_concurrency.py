import importlib.util
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("hy2_web_concurrency", ROOT / "v2/lib/web.py")
WEB = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(WEB)


class NodeCreationConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.base = self.root / "hysteria2-hop"
        self.state = self.base / ".manager-v2"
        self.nodes = self.base / "nodes"
        self.outbounds = self.state / "outbounds"
        self.systemd = self.root / "systemd"
        self.cert = self.root / "cert.pem"
        self.key = self.root / "key.pem"
        self.binary = self.root / "hysteria"
        for path in (self.nodes, self.outbounds, self.systemd):
            path.mkdir(parents=True)
        for path in (self.cert, self.key, self.binary):
            path.write_text("test", encoding="utf-8")
        self.patches = [
            mock.patch.object(WEB, "BASE", self.base),
            mock.patch.object(WEB, "STATE", self.state),
            mock.patch.object(WEB, "STATE", self.state),
            mock.patch.object(WEB, "NODE_DIR", self.nodes),
            mock.patch.object(WEB, "OUTBOUND_DIR", self.outbounds),
            mock.patch.object(WEB, "SYSTEMD_DIR", self.systemd),
            mock.patch.object(WEB, "LIB", ROOT / "v2/lib"),
            mock.patch.object(WEB, "HY_BIN", self.binary),
            mock.patch.object(WEB, "inspect_certificate_pair", return_value={"status": "valid"}),
            mock.patch.object(WEB, "run", side_effect=self.fake_run),
            mock.patch.object(WEB, "sync_client_assets", return_value="hysteria2://test"),
        ]
        for patcher in self.patches:
            patcher.start()

    def tearDown(self):
        for patcher in reversed(self.patches):
            patcher.stop()
        self.tmp.cleanup()

    @staticmethod
    def ok(stdout=""):
        return SimpleNamespace(returncode=0, stdout=stdout, stderr="")

    def fake_run(self, args, timeout=20):
        if args[0] == "python3" and args[1].endswith("config.py"):
            return self.ok("name: default\\ntype: direct\\ndirect: {}\\n")
        if args[0] == "python3" and args[1].endswith("node.py"):
            threading.Event().wait(0.08)
            config_path = Path(args[2])
            start, end = int(args[4]), int(args[5])
            config_path.write_text(
                yaml.safe_dump({"listen": ":%d-%d" % (start, end),
                                "outbounds": [{"name": "default", "type": "direct"}]}),
                encoding="utf-8",
            )
            return self.ok()
        if args[0] == "systemctl":
            return self.ok()
        raise AssertionError("unexpected command: %r" % (args,))

    def data(self, node_id, start, end):
        return {
            "id": node_id, "domain": "hy.example.test", "start": start, "end": end,
            "cert": str(self.cert), "key": str(self.key),
            "auth": "test-auth-password-123456", "masq": "none",
        }

    def test_overlapping_port_ranges_cannot_be_created_concurrently(self):
        jobs = [self.data("edge-a", 32000, 32100), self.data("edge-b", 32000, 32100)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(WEB.create_node, item) for item in jobs]
            results = []
            for future in futures:
                try:
                    results.append(("ok", future.result()))
                except ValueError as exc:
                    results.append(("error", str(exc)))
        self.assertEqual(sum(kind == "ok" for kind, _ in results), 1, results)
        self.assertEqual(sum(kind == "error" for kind, _ in results), 1, results)
        self.assertEqual(len(list(self.nodes.glob("*/config.yaml"))), 1)
        self.assertTrue(any("冲突" in value for kind, value in results if kind == "error"))

    def test_distinct_port_ranges_can_be_created_concurrently(self):
        jobs = [self.data("edge-c", 32200, 32300), self.data("edge-d", 32400, 32500)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(WEB.create_node, jobs))
        self.assertEqual({item["id"] for item in results}, {"edge-c", "edge-d"})
        self.assertEqual(len(list(self.nodes.glob("*/config.yaml"))), 2)

    def test_duplicate_node_id_race_creates_only_one_node(self):
        jobs = [self.data("edge-same", 32600, 32700), self.data("edge-same", 32800, 32900)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(WEB.create_node, item) for item in jobs]
            outcomes = []
            for future in futures:
                try:
                    outcomes.append(future.result())
                except ValueError as exc:
                    outcomes.append(str(exc))
        self.assertEqual(sum(isinstance(item, dict) for item in outcomes), 1, outcomes)
        self.assertEqual(len(list(self.nodes.glob("*/config.yaml"))), 1)



    def test_node_lifecycle_mutations_share_one_lock(self):
        state = {"active": 0, "overlap": False}
        guard = threading.Lock()

        def work(*args):
            with guard:
                state["active"] += 1
                if state["active"] > 1:
                    state["overlap"] = True
            threading.Event().wait(0.05)
            with guard:
                state["active"] -= 1
            return {"ok": True}

        operations = [
            lambda: WEB.create_node(self.data("life-create", 33000, 33100)),
            lambda: WEB.update_node({"id": "life-update"}),
            lambda: WEB.assign_outbound("life-assign", "edge"),
            lambda: WEB.delete_node("life-delete"),
        ]
        with mock.patch.object(WEB, "_create_node_unlocked", side_effect=work), \
             mock.patch.object(WEB, "_update_node_unlocked", side_effect=work), \
             mock.patch.object(WEB, "_assign_outbound_unlocked", side_effect=work), \
             mock.patch.object(WEB, "_delete_node_unlocked", side_effect=work):
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(lambda operation: operation(), operations))

        self.assertEqual(results, [{"ok": True}] * 4)
        self.assertFalse(state["overlap"], "node mutations must be serialized")

if __name__ == "__main__":
    unittest.main()
