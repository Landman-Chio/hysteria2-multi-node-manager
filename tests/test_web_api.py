import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock
import urllib.error
import urllib.request

import yaml

import importlib.util

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("hy2_web_api", ROOT / "v2/lib/web.py")
WEB = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(WEB)


class WebAPIIntegrationTests(unittest.TestCase):
    """Exercise the real HTTP handler against isolated temporary state."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.base = self.root / "hysteria2-hop"
        self.nodes = self.base / "nodes"
        self.outbounds = self.base / ".manager-v2" / "outbounds"
        self.backups = self.base / ".manager-v2" / "web-backups"
        self.nodes.mkdir(parents=True)
        self.outbounds.mkdir(parents=True)
        self.config_path = self.base / ".manager-v2" / "web.json"
        salt = b"api-test-salt-16"
        password_hash = hashlib.pbkdf2_hmac("sha256", b"test-password", salt, 310000).hex()
        self.config_path.write_text(json.dumps({
            "username": "admin",
            "password_salt": salt.hex(),
            "password_hash": password_hash,
            "host": "127.0.0.1",
            "port": 0,
        }), encoding="utf-8")

        self.patches = [
            mock.patch.object(WEB, "BASE", self.base),
            mock.patch.object(WEB, "STATE", self.base / ".manager-v2"),
            mock.patch.object(WEB, "CONFIG", self.config_path),
            mock.patch.object(WEB, "NODE_DIR", self.nodes),
            mock.patch.object(WEB, "OUTBOUND_DIR", self.outbounds),
            mock.patch.object(WEB, "BACKUP_DIR", self.backups),
            mock.patch.object(WEB, "LIB", ROOT / "v2/lib"),
            mock.patch.object(WEB, "run", self._run),
        ]
        for patcher in self.patches:
            patcher.start()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), WEB.Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        token = base64.b64encode(b"admin:test-password").decode("ascii")
        self.auth = "Basic " + token

    @staticmethod
    def _run(args, timeout=20):
        command = list(args)
        if command and command[0] == "python3":
            command[0] = sys.executable
        return subprocess.run(command, capture_output=True, text=True, timeout=timeout)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        for patcher in reversed(self.patches):
            patcher.stop()
        self.tmp.cleanup()

    def request(self, path, method="GET", body=None, auth=True, origin=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {}
        if auth:
            headers["Authorization"] = self.auth
        if data is not None:
            headers["Content-Type"] = "application/json"
        if origin is not None:
            headers["Origin"] = origin
        req = urllib.request.Request(self.url + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as response:
                raw = response.read()
                return response.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                payload = json.loads(raw) if raw else None
            except ValueError:
                payload = None
            return exc.code, payload

    def test_health_is_public_but_management_api_requires_auth(self):
        status, payload = self.request("/health", auth=False)
        self.assertEqual(status, 200)
        self.assertEqual(payload, {"ok": True})
        status, _ = self.request("/api/overview", auth=False)
        self.assertEqual(status, 401)

    def test_post_rejects_cross_origin_requests(self):
        status, payload = self.request(
            "/api/node/action", "POST", {"id": "n1", "action": "start"},
            origin="http://attacker.invalid",
        )
        self.assertEqual(status, 403)
        self.assertIn("跨站", payload["error"])

    def test_post_rejects_invalid_json_shape(self):
        req = urllib.request.Request(
            self.url + "/api/node/action",
            data=b"[]",
            headers={"Authorization": self.auth, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req, timeout=5)
            self.fail("expected HTTP 400")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 400)
            self.assertIn("JSON 对象", exc.read().decode("utf-8"))

    def test_node_lifecycle_routes_dispatch_to_manager_operations(self):
        operations = [
            ("/api/node/create", {"id": "香港/节点-01"}, 201, "create_node"),
            ("/api/node/update", {"id": "香港/节点-01"}, 200, "update_node"),
            ("/api/node/assign", {"id": "香港/节点-01", "outbound": "edge"}, 200, "assign_outbound"),
            ("/api/node/delete", {"id": "香港/节点-01"}, 200, "delete_node"),
            ("/api/node/action", {"id": "香港/节点-01", "action": "restart"}, 200, "service_action"),
        ]
        for path, body, expected_status, function in operations:
            with self.subTest(path=path), mock.patch.object(WEB, function) as operation:
                if function == "create_node":
                    operation.return_value = {"id": body["id"]}
                elif function == "update_node":
                    operation.return_value = {"message": "updated"}
                elif function == "delete_node":
                    operation.return_value = "deleted"
                status, _ = self.request(path, "POST", body)
                self.assertEqual(status, expected_status)
                operation.assert_called_once()

    def test_outbound_create_overview_and_delete_use_isolated_files(self):
        status, payload = self.request("/api/outbound/create", "POST", {
            "id": "edge-test",
            "type": "socks5",
            "addr": "127.0.0.1:1080",
            "username": "alice",
            "password": "secret",
        })
        self.assertEqual(status, 201, payload)
        saved = self.outbounds / "edge-test.yaml"
        self.assertTrue(saved.is_file())
        self.assertEqual(yaml.safe_load(saved.read_text())["socks5"]["username"], "alice")
        if os.name == "posix":
            self.assertEqual(saved.stat().st_mode & 0o777, 0o600)

        with mock.patch.object(WEB, "node_ids", return_value=[]):
            status, overview = self.request("/api/overview")
            self.assertEqual(status, 200)
            self.assertEqual(overview["outbounds"], [{"id": "edge-test", "type": "socks5"}])
            status, _ = self.request("/api/outbound/delete", "POST", {"id": "edge-test"})
        self.assertEqual(status, 200)
        self.assertFalse(saved.exists())

    def test_outbound_delete_refuses_profiles_still_in_use(self):
        profile = self.outbounds / "edge.yaml"
        profile.write_text("name: edge\ntype: socks5\nsocks5:\n  addr: 127.0.0.1:1080\n", encoding="utf-8")
        node = "node-a"
        folder = self.nodes / node
        folder.mkdir()
        (folder / "config.yaml").write_text(
            "listen: :30000-30100\noutbounds:\n- name: edge\n  type: socks5\n",
            encoding="utf-8",
        )
        with mock.patch.object(WEB, "node_ids", return_value=[node]):
            status, payload = self.request("/api/outbound/delete", "POST", {"id": "edge"})
        self.assertEqual(status, 409)
        self.assertIn("仍被节点", payload["error"])
        self.assertTrue(profile.exists())



    def test_rejects_oversized_request_body(self):
        req = urllib.request.Request(
            self.url + "/api/node/action",
            data=b'{"x":"' + (b'a' * 17000) + b'"}',
            headers={"Authorization": self.auth, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req, timeout=5)
            self.fail("expected HTTP 400")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 400)
            self.assertIn("请求体大小无效", exc.read().decode("utf-8"))

    def test_invalid_basic_auth_is_rejected(self):
        req = urllib.request.Request(
            self.url + "/api/overview",
            headers={"Authorization": "Basic bm90LXRoZS1wYXNzd29yZA=="},
        )
        try:
            urllib.request.urlopen(req, timeout=5)
            self.fail("expected HTTP 401")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 401)

    def test_path_traversal_node_id_is_rejected_before_service_call(self):
        with mock.patch.object(WEB, "node_ids", return_value=["node-a"]):
            status, payload = self.request(
                "/api/node/action", "POST",
                {"id": "../../etc/passwd", "action": "restart"},
            )
        self.assertEqual(status, 400)
        self.assertIn("节点不存在", payload["error"])

    def test_path_traversal_outbound_id_is_rejected(self):
        status, payload = self.request("/api/outbound/create", "POST", {
            "id": "../escape",
            "type": "socks5",
            "addr": "127.0.0.1:1080",
        })
        self.assertEqual(status, 400)
        self.assertIn("出口 ID", payload["error"])
        self.assertFalse((self.base.parent / "escape.yaml").exists())

    def test_concurrent_node_actions_are_dispatched_without_cross_talk(self):
        node_names = ["node-%02d" % n for n in range(12)]
        observed = []
        observed_lock = threading.Lock()

        def record_action(node, action):
            with observed_lock:
                observed.append((node, action))

        with mock.patch.object(WEB, "node_ids", return_value=node_names), \
             mock.patch.object(WEB, "service_action", side_effect=record_action):
            with ThreadPoolExecutor(max_workers=12) as pool:
                results = list(pool.map(
                    lambda node: self.request(
                        "/api/node/action", "POST", {"id": node, "action": "restart"}
                    ),
                    node_names,
                ))

        self.assertEqual([status for status, _ in results], [200] * len(node_names))
        self.assertCountEqual(observed, [(node, "restart") for node in node_names])

    def test_certificate_inventory_api_reports_node_status_without_key_material(self):
        config = self.root / "node-config.yaml"
        config.write_text(
            yaml.safe_dump({"tls": {"cert": "/etc/ssl/fullchain.pem", "key": "/secret/privkey.pem"}}),
            encoding="utf-8",
        )
        metadata = {
            "status": "valid", "subject": "CN=edge.example.test",
            "issuer": "CN=Test CA", "not_before": "Nov 01 00:00:00 2026 GMT",
            "not_after": "Dec 31 00:00:00 2026 GMT", "days_left": 31,
            "domain": "edge.example.test",
        }
        with mock.patch.object(WEB, "node_ids", return_value=["edge-a"]), \
             mock.patch.object(WEB, "node_config", return_value=config), \
             mock.patch.object(WEB, "node_metadata", return_value={"domain": "edge.example.test"}), \
             mock.patch.object(WEB, "inspect_certificate_pair", return_value=metadata) as inspect:
            status, payload = self.request("/api/certificates")
        self.assertEqual(status, 200)
        self.assertEqual(payload["counts"]["valid"], 1)
        self.assertEqual(payload["certificates"][0]["status"], "valid")
        self.assertEqual(payload["certificates"][0]["domain"], "edge.example.test")
        self.assertNotIn("key", payload["certificates"][0])
        inspect.assert_called_once_with("/etc/ssl/fullchain.pem", "/secret/privkey.pem", "edge.example.test")

    def test_certificate_inventory_marks_unconfigured_tls(self):
        config = self.root / "node-config.yaml"
        config.write_text("tls: {}\n", encoding="utf-8")
        with mock.patch.object(WEB, "node_ids", return_value=["edge-empty"]), \
             mock.patch.object(WEB, "node_config", return_value=config):
            status, payload = self.request("/api/certificates")
        self.assertEqual(status, 200)
        self.assertEqual(payload["counts"]["missing"], 1)
        self.assertEqual(payload["certificates"][0]["status"], "missing")




    def test_cloudflare_dns01_endpoint_requires_authentication(self):
        status, _ = self.request("/api/certificates/issue-dns01", method="POST",
            body={"node":"edge","domain":"node.example.com","email":"a@example.com",
                  "cloudflare_api_token":"A"*40}, auth=False)
        self.assertEqual(status, 401)

    def test_cloudflare_dns01_endpoint_never_returns_token(self):
        config = self.root / "node-config.yaml"
        config.write_text(yaml.safe_dump({"tls":{"sni":"node.example.com","cert":"/old/cert","key":"/old/key"}}), encoding="utf-8")
        token = "A" * 40
        with (
            mock.patch.object(WEB, "node_ids", return_value=["edge"]),
            mock.patch.object(WEB, "node_config", return_value=config),
            mock.patch.object(WEB, "node_metadata", return_value={"domain":"node.example.com"}),
            mock.patch.object(WEB, "issue_acme_certificate_dns01", return_value={"domain":"node.example.com","cert":"/etc/letsencrypt/live/node.example.com/fullchain.pem","key":"/etc/letsencrypt/live/node.example.com/privkey.pem","message":"ok"}) as issue,
            mock.patch.object(WEB, "node_lifecycle_lock"),
            mock.patch.object(WEB, "run", return_value=subprocess.CompletedProcess([],0,"active","")),
        ):
            status, payload = self.request("/api/certificates/issue-dns01", method="POST",
                body={"node":"edge","domain":"node.example.com","email":"a@example.com","cloudflare_api_token":token})
        self.assertEqual(status, 200)
        self.assertNotIn(token, json.dumps(payload))
        issue.assert_called_once_with("node.example.com", "a@example.com", token)
        updated = yaml.safe_load(config.read_text(encoding="utf-8"))
        self.assertEqual(updated["tls"]["cert"], "/etc/letsencrypt/live/node.example.com/fullchain.pem")

    def test_acme_issue_endpoint_requires_authentication(self):
        status, _ = self.request("/api/certificates/issue", method="POST",
                                 body={"node":"edge","domain":"node.example.com","email":"a@example.com"},
                                 auth=False)
        self.assertEqual(status, 401)

    def test_acme_issue_endpoint_deploys_to_existing_node(self):
        config = self.root / "node-config.yaml"
        config.write_text(yaml.safe_dump({"tls":{"sni":"node.example.com","cert":"/old/cert","key":"/old/key"}}), encoding="utf-8")
        with mock.patch.object(WEB, "node_ids", return_value=["edge"]), \
             mock.patch.object(WEB, "node_config", return_value=config), \
             mock.patch.object(WEB, "node_metadata", return_value={"domain":"node.example.com"}), \
             mock.patch.object(WEB, "issue_acme_certificate", return_value={"domain":"node.example.com","cert":"/etc/letsencrypt/live/node.example.com/fullchain.pem","key":"/etc/letsencrypt/live/node.example.com/privkey.pem","message":"ok"}), \
             mock.patch.object(WEB, "node_lifecycle_lock"), \
             mock.patch.object(WEB, "run", return_value=subprocess.CompletedProcess([],0,"active","")):
            status, payload = self.request("/api/certificates/issue", method="POST",
                body={"node":"edge","domain":"node.example.com","email":"a@example.com"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["node"], "edge")
        updated = yaml.safe_load(config.read_text(encoding="utf-8"))
        self.assertEqual(updated["tls"]["cert"], "/etc/letsencrypt/live/node.example.com/fullchain.pem")
        self.assertEqual(updated["tls"]["key"], "/etc/letsencrypt/live/node.example.com/privkey.pem")

    def test_acme_issue_rejects_domain_mismatch_before_certbot(self):
        config = self.root / "node-config.yaml"
        config.write_text(yaml.safe_dump({"tls":{"sni":"other.example.com"}}), encoding="utf-8")
        with mock.patch.object(WEB, "node_ids", return_value=["edge"]), \
             mock.patch.object(WEB, "node_config", return_value=config), \
             mock.patch.object(WEB, "node_metadata", return_value={"domain":"other.example.com"}), \
             mock.patch.object(WEB, "issue_acme_certificate") as issue, \
             mock.patch.object(WEB, "node_lifecycle_lock"):
            with self.assertRaisesRegex(ValueError, "不一致"):
                WEB.create_and_deploy_certificate("edge","node.example.com","a@example.com")
        issue.assert_not_called()


    def test_certificate_renewal_status_api_is_authenticated(self):
        status_data = {
            "certbot_installed": True,
            "deploy_hook_installed": True,
            "timer_active": True,
            "timer": "certbot.timer",
            "log": "/var/log/hy2-manager-cert-renew.log",
        }
        with mock.patch.object(WEB, "certificate_renewal_status", return_value=status_data):
            status, payload = self.request("/api/certificates/renewal")
        self.assertEqual(status, 200)
        self.assertTrue(payload["timer_active"])
        self.assertEqual(payload["timer"], "certbot.timer")
        status, _ = self.request("/api/certificates/renewal", auth=False)
        self.assertEqual(status, 401)

    def test_certificate_deployment_keeps_stopped_node_stopped(self):
        config = self.root / "node-config.yaml"
        config.write_text(yaml.safe_dump({"tls":{"sni":"node.example.com","cert":"/old/cert","key":"/old/key"}}), encoding="utf-8")
        calls = []
        def run(args, timeout=20):
            calls.append(list(args))
            if args[1] == "is-active":
                return subprocess.CompletedProcess(args, 3, "", "inactive")
            return subprocess.CompletedProcess(args, 0, "", "")
        with mock.patch.object(WEB, "node_ids", return_value=["edge"]), \
             mock.patch.object(WEB, "node_config", return_value=config), \
             mock.patch.object(WEB, "node_metadata", return_value={"domain":"node.example.com"}), \
             mock.patch.object(WEB, "issue_acme_certificate", return_value={"domain":"node.example.com","cert":"/etc/letsencrypt/live/node.example.com/fullchain.pem","key":"/etc/letsencrypt/live/node.example.com/privkey.pem"}), \
             mock.patch.object(WEB, "node_lifecycle_lock"), \
             mock.patch.object(WEB, "run", side_effect=run):
            status, payload = self.request("/api/certificates/issue", method="POST",
                body={"node":"edge","domain":"node.example.com","email":"a@example.com"})
        self.assertEqual(status, 200, payload)
        self.assertIn("保持停止", payload["message"])
        self.assertFalse(any(call[1] == "restart" for call in calls))
        updated = yaml.safe_load(config.read_text(encoding="utf-8"))
        self.assertEqual(updated["tls"]["cert"], "/etc/letsencrypt/live/node.example.com/fullchain.pem")

    def test_certificate_deployment_reports_rollback_restart_failure(self):
        config = self.root / "node-config.yaml"
        original = {"tls":{"sni":"node.example.com","cert":"/old/cert","key":"/old/key"}}
        config.write_text(yaml.safe_dump(original), encoding="utf-8")
        calls = []
        def run(args, timeout=20):
            calls.append(list(args))
            if args[1] == "is-active":
                return subprocess.CompletedProcess(args, 0, "active", "")
            if args[1] == "restart" and sum(1 for call in calls if call[1] == "restart") == 1:
                return subprocess.CompletedProcess(args, 1, "", "new certificate restart failed")
            return subprocess.CompletedProcess(args, 0, "", "")
        with mock.patch.object(WEB, "node_ids", return_value=["edge"]), \
             mock.patch.object(WEB, "node_config", return_value=config), \
             mock.patch.object(WEB, "node_metadata", return_value={"domain":"node.example.com"}), \
             mock.patch.object(WEB, "issue_acme_certificate", return_value={"domain":"node.example.com","cert":"/etc/letsencrypt/live/node.example.com/fullchain.pem","key":"/etc/letsencrypt/live/node.example.com/privkey.pem"}), \
             mock.patch.object(WEB, "node_lifecycle_lock"), \
             mock.patch.object(WEB, "run", side_effect=run):
            status, payload = self.request("/api/certificates/issue", method="POST",
                body={"node":"edge","domain":"node.example.com","email":"a@example.com"})
        self.assertEqual(status, 400)
        self.assertIn("已恢复原配置", payload["error"])
        self.assertEqual(yaml.safe_load(config.read_text(encoding="utf-8")), original)
        self.assertEqual(sum(1 for call in calls if call[1] == "restart"), 2)

if __name__ == "__main__":
    unittest.main()
