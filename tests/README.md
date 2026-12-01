# Automated tests

## Run the unit tests on Windows 10/11

No VPS, Docker, WSL, or Linux installation is required for the Python unit tests.

Open PowerShell in the repository directory:

```powershell
py -3.12 -m pip install pyyaml
py -3.12 -m unittest discover -s tests -v
py -3.12 -c "import pathlib, py_compile; [py_compile.compile(str(p), doraise=True) for p in pathlib.Path('v2/lib').glob('*.py')]"
```

The unit suite covers configuration generation, outbound profiles, ACL file generation, node ID/path mapping, share-link encoding, certificate renewal pre-hook snapshots, private-key permissions, stopped-node preservation, shared-lineage processing, and failed-restart rollback/retry. The Bash-specific mapping test runs on POSIX runners.

## GitHub Actions

Every push and pull request to `main` runs:

- Unit tests on Ubuntu and Windows.
- Python 3.11, 3.12, and 3.13 compatibility checks.
- Bash syntax checks on Ubuntu.
- Python compilation checks on both operating systems.
- A Linux integration job using the official Hysteria release binary.

The integration job creates a short-lived self-signed certificate and temporary node configuration. It starts and stops a real Hysteria server with a port range, then tests a real systemd service start/stop cycle. The job runs on an ephemeral GitHub-hosted runner and does not access your VPS.

## What the hosted integration test does not prove

- A client connecting from an external public IP over the Internet.
- Cloud-provider security group or real-world firewall behavior.
- A real third-party SOCKS5 server's UDP ASSOCIATE support.
- Long-duration stability, bandwidth, or packet-loss behavior.

Those checks require an external network endpoint or a temporary public test machine.