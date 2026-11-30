import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "v2" / "lib"))
from certificates import inspect_certificate_pair


@unittest.skipUnless(shutil.which("openssl"), "OpenSSL is required for certificate tests")
class CertificateValidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.key = self.root / "key.pem"
        self.cert = self.root / "fullchain.pem"
        subprocess.run([
            shutil.which("openssl"), "req", "-x509", "-newkey", "rsa:2048",
            "-nodes", "-keyout", str(self.key), "-out", str(self.cert),
            "-days", "3", "-subj", "/CN=node.example.com",
            "-addext", "subjectAltName=DNS:node.example.com",
        ], check=True, capture_output=True, text=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_valid_pair_reports_metadata(self):
        result = inspect_certificate_pair(str(self.cert), str(self.key), "node.example.com")
        self.assertEqual(result["status"], "valid")
        self.assertGreaterEqual(result["days_left"], 1)
        self.assertIn("node.example.com", result["subject"])

    def test_hostname_mismatch_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "域名匹配"):
            inspect_certificate_pair(str(self.cert), str(self.key), "wrong.example.com")

    def test_private_key_mismatch_is_rejected(self):
        other_key = self.root / "other-key.pem"
        subprocess.run([shutil.which("openssl"), "genrsa", "-out", str(other_key), "2048"],
                       check=True, capture_output=True, text=True)
        with self.assertRaisesRegex(ValueError, "不匹配"):
            inspect_certificate_pair(str(self.cert), str(other_key), "node.example.com")

    def test_missing_files_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "不存在"):
            inspect_certificate_pair(str(self.root / "missing.pem"), str(self.key), "node.example.com")

    def test_relative_paths_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "绝对路径"):
            inspect_certificate_pair("cert.pem", "key.pem", "node.example.com")

    def test_acme_input_validation_normalizes_idn(self):
        from certificates import validate_acme_inputs
        domain, email = validate_acme_inputs("例子.测试", " admin@example.com ")
        self.assertTrue(domain.startswith("xn--"))
        self.assertIn(".xn--", domain)
        self.assertEqual(email, "admin@example.com")

    def test_acme_preflight_reports_dns_failure_without_certbot(self):
        from certificates import acme_preflight
        with self.assertRaisesRegex(RuntimeError, "DNS 解析失败"):
            acme_preflight("node.example.com", "a@example.com",
                           resolver=lambda *a, **k: (_ for _ in ()).throw(OSError("NXDOMAIN")))

    def test_acme_issue_uses_standalone_http01_and_verifies_files(self):
        from certificates import issue_acme_certificate
        calls = []
        def runner(command, **kwargs):
            calls.append((command, kwargs))
            return subprocess.CompletedProcess(command, 0, "", "")
        with mock.patch("certificates.shutil.which", return_value="/usr/bin/certbot"), \
             mock.patch("certificates.Path.is_file", return_value=True), \
             mock.patch("certificates.inspect_certificate_pair", return_value={"status":"valid"}):
            result = issue_acme_certificate("node.example.com", "a@example.com",
                runner=runner, preflight=lambda d,e: {"domain":d})
        self.assertIn("--standalone", calls[0][0])
        self.assertIn("--preferred-challenges", calls[0][0])
        self.assertEqual(result["domain"], "node.example.com")

    def test_cloudflare_dns01_writes_private_credentials_and_uses_dns_plugin(self):
        from certificates import issue_acme_certificate_dns01
        with tempfile.TemporaryDirectory() as directory:
            calls = []
            def runner(command, **kwargs):
                calls.append((command, kwargs))
                return subprocess.CompletedProcess(command, 0, "", "")
            with (
                mock.patch("certificates.shutil.which", return_value="/usr/bin/certbot"),
                mock.patch("certificates.Path.is_file", return_value=True),
                mock.patch("certificates.inspect_certificate_pair", return_value={"status": "valid"}),
            ):
                result = issue_acme_certificate_dns01("node.example.com", "a@example.com", "A"*40,
                    runner=runner, credentials_dir=Path(directory))
            command = calls[0][0]
            self.assertIn("dns-cloudflare", command)
            credentials = Path(command[command.index("--dns-cloudflare-credentials") + 1])
            if os.name == "posix":
                self.assertEqual(credentials.stat().st_mode & 0o777, 0o600)
            self.assertIn("dns_cloudflare_api_token = " + "A"*40, credentials.read_text())
            self.assertNotIn("A"*40, str(result))

    def test_cloudflare_token_is_validated_before_writing(self):
        from certificates import issue_acme_certificate_dns01
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "Token 格式无效"):
                issue_acme_certificate_dns01("node.example.com", "a@example.com", "bad",
                    credentials_dir=Path(directory))
            self.assertEqual(list(Path(directory).iterdir()), [])

if __name__ == "__main__":
    unittest.main()
