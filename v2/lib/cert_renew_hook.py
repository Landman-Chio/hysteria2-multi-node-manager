#!/usr/bin/env python3
"""Certbot deploy hook: validate renewed certificates and restart only active HY2 nodes using them."""
import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import yaml

from certificates import inspect_certificate_pair

DEFAULT_BASE = Path("/etc/hysteria2-hop")
DEFAULT_LOG = Path("/var/log/hy2-manager-cert-renew.log")


def _absolute(path):
    return os.path.normcase(os.path.abspath(os.path.expanduser(str(path))))


def _node_service(node):
    import hashlib
    if node == "main":
        return "hysteria2-hop"
    if re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,30}", node):
        return "hysteria2-hop-" + node
    return "hysteria2-hop-n" + hashlib.sha256(node.encode()).hexdigest()[:16]


def _domain_for_node(node, folder, doc):
    tls = doc.get("tls") or {}
    if node == "main":
        return str(tls.get("sni") or tls.get("server_name") or doc.get("server_name") or "")
    meta = folder / "node.json"
    if meta.is_file():
        try:
            value = json.loads(meta.read_text(encoding="utf-8"))
            if isinstance(value, dict) and value.get("domain"):
                return str(value["domain"])
        except Exception:
            pass
    env = folder / "node.env"
    if env.is_file():
        for line in env.read_text(encoding="utf-8").splitlines():
            match = re.match(r"^DOMAIN=(.*)$", line)
            if match:
                return match.group(1).strip().strip("'").strip('"')
    return str(tls.get("sni") or tls.get("server_name") or "")


def _node_configs(base):
    main = base / "config.yaml"
    if main.is_file():
        yield "main", base, main
    nodes = base / "nodes"
    if nodes.is_dir():
        for folder in sorted(nodes.iterdir()):
            config = folder / "config.yaml"
            if not config.is_file():
                continue
            marker = folder / "node.id"
            node = marker.read_text(encoding="utf-8").strip() if marker.is_file() else folder.name
            if node:
                yield node, folder, config


def process_renewal(lineage, *, base=DEFAULT_BASE, log_path=DEFAULT_LOG,
                    runner=None, validator=None):
    """Process one Certbot deploy event; Certbot invokes deploy hooks only after renewal."""
    runner = runner or subprocess.run
    validator = validator or inspect_certificate_pair
    lineage = Path(_absolute(lineage))
    renewed_cert = lineage / "fullchain.pem"
    if not renewed_cert.is_file():
        raise RuntimeError("续期目录中缺少 fullchain.pem：" + str(renewed_cert))
    base = Path(base)
    matched, restarted, skipped, failed = [], [], [], []
    for node, folder, config_path in _node_configs(base):
        try:
            doc = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
            tls = doc.get("tls") or {}
            cert = str(tls.get("cert") or "")
            key = str(tls.get("key") or "")
            if not cert or _absolute(cert) != _absolute(renewed_cert):
                continue
            matched.append(node)
            domain = _domain_for_node(node, folder, doc)
            if not domain:
                raise RuntimeError("节点缺少域名/SNI，无法验证续期证书")
            if not key:
                raise RuntimeError("节点未配置 TLS 私钥路径")
            validator(cert, key, domain)
            service = _node_service(node)
            active = runner(["systemctl", "is-active", service], capture_output=True,
                            text=True, timeout=20)
            if active.returncode != 0:
                skipped.append({"node": node, "reason": "节点当前未运行，保持停止状态"})
                continue
            result = runner(["systemctl", "restart", service], capture_output=True,
                            text=True, timeout=30)
            if result.returncode != 0:
                raise RuntimeError((result.stderr or result.stdout or "systemctl restart 失败").strip())
            check = runner(["systemctl", "is-active", service], capture_output=True,
                           text=True, timeout=20)
            if check.returncode != 0:
                raise RuntimeError("重启后服务未进入 active 状态")
            restarted.append(node)
        except Exception as exc:
            failed.append({"node": node, "reason": str(exc)})
    result = {"lineage": str(lineage), "matched": matched, "restarted": restarted,
              "skipped": skipped, "failed": failed}
    log_path = Path(log_path)
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        stamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with log_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"time": stamp, **result}, ensure_ascii=False) + "\n")
        os.chmod(log_path, 0o600)
    except OSError as exc:
        print("无法写入续期日志：" + str(exc), file=sys.stderr)
    print(json.dumps(result, ensure_ascii=False))
    return result


def main():
    lineage = os.environ.get("RENEWED_LINEAGE", "").strip()
    if not lineage:
        print("缺少 Certbot 环境变量 RENEWED_LINEAGE", file=sys.stderr)
        return 2
    try:
        result = process_renewal(
            lineage,
            base=Path(os.environ.get("HY2_MANAGER_BASE", str(DEFAULT_BASE))),
            log_path=Path(os.environ.get("HY2_MANAGER_RENEW_LOG", str(DEFAULT_LOG))),
        )
    except Exception as exc:
        print("HY2 证书续期部署钩子失败：" + str(exc), file=sys.stderr)
        return 1
    return 1 if result["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
