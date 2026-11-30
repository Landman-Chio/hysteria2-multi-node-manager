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
        result = inspect_certificate_pair(
            str(self.cert), str(self.key), "node.example.com"
        )
        self.assertEqual(result["status"], "valid")
        self.assertGreaterEqual(result["days_left"], 1)
        self.assertIn("node.example.com", result["subject"])

    def test_hostname_mismatch_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "域名匹配"):
            inspect_certificate_pair(
                str(self.cert), str(self.key), "wrong.example.com"
            )

    def test_private_key_mismatch_is_rejected(self):
        other_key = self.root / "other-key.pem"
        subprocess.run([
            shutil.which("openssl"), "genrsa", "-out", str(other_key), "2048"
        ], check=True, capture_output=True, text=True)
        with self.assertRaisesRegex(ValueError, "不匹配"):
            inspect_certificate_pair(
                str(self.cert), str(other_key), "node.example.com"
            )

    def test_missing_files_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "不存在"):
            inspect_certificate_pair(
                str(self.root / "missing.pem"), str(self.key), "node.example.com"
            )

    def test_relative_paths_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "绝对路径"):
            inspect_certificate_pair("cert.pem", "key.pem", "node.example.com")


if __name__ == "__main__":
    unittest.main()
