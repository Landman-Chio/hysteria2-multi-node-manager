#!/usr/bin/env python3
"""Certbot hooks for safe Hysteria 2 certificate renewal and rollback."""
import contextlib
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml
from certificates import inspect_certificate_pair

DEFAULT_BASE = Path("/etc/hysteria2-hop")
DEFAULT_STATE = DEFAULT_BASE / ".manager-v2"
DEFAULT_LOG = Path("/var/log/hy2-manager-cert-renew.log")
RETENTION_DAYS = 30


def _absolute(path):
    return os.path.normcase(os.path.abspath(os.path.expanduser(str(path))))


def _lineage_key(lineage):
    return hashlib.sha256(_absolute(lineage).encode("utf-8")).hexdigest()[:24]


def _node_service(node):
    import hashlib
    if node == "main":
        return "hysteria2-hop"
    if re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,30}", node):
        return "hysteria2-hop-" + node
    return "hysteria2-hop-n" + hashlib.sha256(node.encode()).hexdigest()[:16]


@contextlib.contextmanager
def _renewal_lock(state_dir):
    """Use the same cross-process lifecycle lock as web.py."""
    lock = Path(state_dir) / "node-create.lock"
    lock.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with lock.open("a+b") as stream:
        if os.name == "nt":
            yield
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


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


def _marker_path(folder):
    return folder / ".cert-renewal.json"


def _read_marker(folder):
    path = _marker_path(folder)
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _atomic_copy(source, destination, mode):
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix=".cert-", dir=str(destination.parent))
    os.close(fd)
    try:
        shutil.copyfile(source, temporary)
        os.chmod(temporary, mode)
        os.replace(temporary, destination)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _atomic_json(path, value, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix=".json-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, sort_keys=True)
            stream.write("\n")
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _snapshot_dir(state_dir, lineage, stamp, source_cert, source_key):
    identity = hashlib.sha256(
        (_absolute(source_cert) + "\\0" + _absolute(source_key)).encode("utf-8")
    ).hexdigest()[:16]
    return Path(state_dir) / "cert-renewal-backups" / _lineage_key(lineage) / (stamp + "-" + identity)


def backup_referenced_certificates(*, base=DEFAULT_BASE, state_dir=DEFAULT_STATE):
    """Certbot pre-hook: snapshot current cert/key bytes before it switches live symlinks."""
    base, state_dir = Path(base), Path(state_dir)
    created, skipped, failed = [], [], []
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    with _renewal_lock(state_dir):
        seen = set()
        for node, folder, config_path in _node_configs(base):
            try:
                doc = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
                tls = doc.get("tls") or {}
                cert = str(tls.get("cert") or "")
                key = str(tls.get("key") or "")
                marker = _read_marker(folder)
                lineage = str(marker.get("lineage") or "")
                if not lineage and cert and Path(cert).name == "fullchain.pem":
                    lineage = str(Path(cert).parent)
                if not lineage:
                    skipped.append({"node": node, "reason": "不是可识别的 Certbot fullchain 路径"})
                    continue
                if _absolute(cert) == _absolute(Path(lineage) / "fullchain.pem"):
                    source_cert, source_key = Path(cert), Path(key)
                elif marker and marker.get("lineage") and cert and key:
                    source_cert, source_key = Path(cert), Path(key)
                else:
                    skipped.append({"node": node, "reason": "节点证书路径与 Certbot lineage 不匹配"})
                    continue
                if not source_cert.is_file():
                    skipped.append({"node": node, "reason": "证书文件不存在，未创建续期快照"})
                    continue
                if not source_key.is_file():
                    failed.append({"node": node, "reason": "续期前私钥文件不存在，无法安全备份"})
                    continue
                identity = (_absolute(lineage), _absolute(source_cert), _absolute(source_key))
                if identity in seen:
                    continue
                seen.add(identity)
                dest = _snapshot_dir(state_dir, lineage, stamp, source_cert, source_key)
                dest.mkdir(parents=True, exist_ok=False, mode=0o700)
                _atomic_copy(source_cert, dest / "fullchain.pem", 0o644)
                _atomic_copy(source_key, dest / "privkey.pem", 0o600)
                manifest = {
                    "lineage": _absolute(lineage),
                    "created_at": stamp,
                    "cert": str(dest / "fullchain.pem"),
                    "key": str(dest / "privkey.pem"),
                    "source_cert": _absolute(source_cert),
                    "source_key": _absolute(source_key),
                }
                _atomic_json(dest / "manifest.json", manifest)
                created.append({"lineage": _absolute(lineage), "backup": str(dest)})
            except Exception as exc:
                failed.append({"node": node, "reason": str(exc)})
        _prune_snapshots(state_dir)
        _prune_fallbacks(state_dir, base)
    return {"created": created, "skipped": skipped, "failed": failed}


def _prune_snapshots(state_dir, now=None):
    cutoff = (now or time.time()) - RETENTION_DAYS * 86400
    root = Path(state_dir) / "cert-renewal-backups"
    if not root.is_dir():
        return
    for path in root.glob("*/*"):
        try:
            if path.is_dir() and path.stat().st_mtime < cutoff:
                shutil.rmtree(path)
        except OSError:
            pass


def _prune_fallbacks(state_dir, base, now=None):
    """Remove expired rollback copies only when no node still references them."""
    cutoff = (now or time.time()) - RETENTION_DAYS * 86400
    referenced = set()
    for _node, folder, _config in _node_configs(Path(base)):
        marker = _read_marker(folder)
        for field in ("fallback_cert", "fallback_key"):
            if marker.get(field):
                referenced.add(_absolute(marker[field]))
    root = Path(state_dir) / "certificate-fallback"
    if not root.is_dir():
        return
    for folder in root.glob("*/*"):
        try:
            if not folder.is_dir() or folder.stat().st_mtime >= cutoff:
                continue
            files = (folder / "fullchain.pem", folder / "privkey.pem")
            if any(_absolute(path) in referenced for path in files):
                continue
            shutil.rmtree(folder)
        except OSError:
            pass


def _load_snapshot(state_dir, lineage, source_cert=None, source_key=None):
    root = Path(state_dir) / "cert-renewal-backups" / _lineage_key(lineage)
    candidates = sorted((p for p in root.iterdir() if p.is_dir()), reverse=True) if root.is_dir() else []
    for folder in candidates:
        manifest_path = folder / "manifest.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if _absolute(manifest.get("lineage", "")) != _absolute(lineage):
                continue
            if source_cert is not None and _absolute(manifest.get("source_cert", "")) != _absolute(source_cert):
                continue
            if source_key is not None and _absolute(manifest.get("source_key", "")) != _absolute(source_key):
                continue
            cert, key = Path(manifest["cert"]), Path(manifest["key"])
            if cert.is_file() and key.is_file():
                return manifest
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


def _write_node_config(config_path, doc):
    fd, temporary = tempfile.mkstemp(prefix=".renew-", dir=str(config_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            yaml.safe_dump(doc, stream, allow_unicode=True, sort_keys=False)
        os.chmod(temporary, 0o600)
        os.replace(temporary, config_path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _fallback_paths(state_dir, lineage, node, stamp):
    folder = (Path(state_dir) / "certificate-fallback" / _lineage_key(lineage) /
              (hashlib.sha256(node.encode("utf-8")).hexdigest()[:16] + "-" + stamp))
    folder.mkdir(parents=True, exist_ok=False, mode=0o700)
    return folder / "fullchain.pem", folder / "privkey.pem"


def _restore_previous_certificate(node, folder, config_path, original, snapshot,
                                  lineage, state_dir, runner, was_active):
    """Point one node at its immutable old cert copy and restore its prior run state."""
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    fallback_cert, fallback_key = _fallback_paths(state_dir, lineage, node, stamp)
    _atomic_copy(snapshot["cert"], fallback_cert, 0o644)
    _atomic_copy(snapshot["key"], fallback_key, 0o600)
    restored = json.loads(json.dumps(original))
    restored_tls = dict(restored.get("tls") or {})
    restored_tls.update(cert=str(fallback_cert), key=str(fallback_key))
    restored["tls"] = restored_tls
    _atomic_json(_marker_path(folder), {
        "lineage": _absolute(lineage),
        "fallback_cert": str(fallback_cert),
        "fallback_key": str(fallback_key),
        "rollback_at": stamp,
    })
    _write_node_config(config_path, restored)
    if not was_active:
        return True, "节点原本处于停止状态，保持停止"
    try:
        rollback = runner(["systemctl", "restart", _node_service(node)],
                          capture_output=True, text=True, timeout=30)
        if rollback.returncode != 0:
            return False, (rollback.stderr or rollback.stdout or "旧证书恢复后重启失败").strip()
        check = runner(["systemctl", "is-active", _node_service(node)],
                       capture_output=True, text=True, timeout=20)
        if check.returncode != 0:
            return False, "旧证书恢复后服务仍未 active"
        return True, "旧证书和原运行状态已恢复"
    except Exception as exc:
        return False, "恢复旧证书服务时发生异常：" + str(exc)


def process_renewal(lineage, *, base=DEFAULT_BASE, state_dir=DEFAULT_STATE,
                    log_path=DEFAULT_LOG, runner=None, validator=None):
    """Deploy a renewed lineage; restore per-node old cert copies if restart fails."""
    runner = runner or subprocess.run
    validator = validator or inspect_certificate_pair
    lineage = Path(_absolute(lineage))
    renewed_cert, renewed_key = lineage / "fullchain.pem", lineage / "privkey.pem"
    base, state_dir = Path(base), Path(state_dir)
    matched, restarted, skipped, failed, rolled_back = [], [], [], [], []
    with _renewal_lock(state_dir):
        for node, folder, config_path in _node_configs(base):
            try:
                doc = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
                tls = dict(doc.get("tls") or {})
                cert, key = str(tls.get("cert") or ""), str(tls.get("key") or "")
                marker = _read_marker(folder)
                is_managed_fallback = _absolute(marker.get("lineage", "")) == _absolute(lineage)
                if not (cert and (_absolute(cert) == _absolute(renewed_cert) or is_managed_fallback)):
                    continue
                matched.append(node)
                snapshot = _load_snapshot(state_dir, lineage, cert, key)
                if not snapshot:
                    raise RuntimeError("缺少续期前证书备份；拒绝部署以避免无法回滚，请检查 pre-hook")
                service = _node_service(node)
                active = runner(["systemctl", "is-active", service],
                                capture_output=True, text=True, timeout=20)
                if active.returncode not in (0, 3):
                    raise RuntimeError((active.stderr or active.stdout or
                                         "无法确定节点运行状态").strip())
                was_active = active.returncode == 0
                original = json.loads(json.dumps(doc))
                domain = _domain_for_node(node, folder, doc)
                if not domain:
                    restored, rollback_reason = _restore_previous_certificate(
                        node, folder, config_path, original, snapshot, lineage,
                        state_dir, runner, was_active
                    )
                    if restored:
                        rolled_back.append(node)
                    failed.append({"node": node, "reason": "节点缺少域名/SNI，无法验证续期证书",
                                   "rolled_back": restored,
                                   **({} if restored else {"rollback_error": rollback_reason})})
                    continue
                try:
                    validator(str(renewed_cert), str(renewed_key), domain)
                except Exception as validation_error:
                    restored, rollback_reason = _restore_previous_certificate(
                        node, folder, config_path, original, snapshot, lineage,
                        state_dir, runner, was_active
                    )
                    if restored:
                        rolled_back.append(node)
                    failed.append({"node": node, "reason": "新证书验证失败：" + str(validation_error),
                                   "rolled_back": restored,
                                   **({} if restored else {"rollback_error": rollback_reason})})
                    continue
                if not was_active:
                    skipped.append({"node": node, "reason": "节点当前未运行，保持停止状态"})
                    continue

                original = json.loads(json.dumps(doc))
                candidate = json.loads(json.dumps(doc))
                candidate_tls = dict(candidate.get("tls") or {})
                candidate_tls.update(cert=str(renewed_cert), key=str(renewed_key))
                candidate["tls"] = candidate_tls
                _write_node_config(config_path, candidate)
                try:
                    result = runner(["systemctl", "restart", service], capture_output=True,
                                    text=True, timeout=30)
                    check = runner(["systemctl", "is-active", service], capture_output=True,
                                   text=True, timeout=20) if result.returncode == 0 else result
                    deploy_ok = result.returncode == 0 and check.returncode == 0
                    reason = "" if deploy_ok else (
                        (result.stderr or result.stdout or "节点重启失败").strip()
                        if result.returncode else "重启后服务未进入 active 状态"
                    )
                except Exception as restart_error:
                    deploy_ok = False
                    reason = "执行新证书重启时发生异常：" + str(restart_error)
                if deploy_ok:
                    marker_file = _marker_path(folder)
                    if marker_file.exists():
                        marker_file.unlink()
                    restarted.append(node)
                    continue

                restored, rollback_reason = _restore_previous_certificate(
                    node, folder, config_path, original, snapshot, lineage,
                    state_dir, runner, was_active
                )
                if restored:
                    rolled_back.append(node)
                    failed.append({"node": node, "reason": reason, "rolled_back": True})
                else:
                    failed.append({"node": node, "reason": reason,
                                   "rollback_error": rollback_reason,
                                   "rolled_back": False,
                                   "backup": str(Path(snapshot["cert"]).parent)})
            except Exception as exc:
                failed.append({"node": node, "reason": str(exc)})
        _prune_snapshots(state_dir)
        _prune_fallbacks(state_dir, base)

    result = {"lineage": str(lineage), "matched": matched, "restarted": restarted,
              "skipped": skipped, "rolled_back": rolled_back, "failed": failed}
    log_path = Path(log_path)
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        stamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with log_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"time": stamp, **result}, ensure_ascii=False) + "\n")
        os.chmod(log_path, 0o600)
    except OSError as exc:
        print("无法写入续期日志：" + str(exc), file=sys.stderr)
    print(json.dumps(result, ensure_ascii=True))
    return result


def main():
    base = Path(os.environ.get("HY2_MANAGER_BASE", str(DEFAULT_BASE)))
    state_dir = Path(os.environ.get("HY2_MANAGER_STATE", str(base / ".manager-v2")))
    log_path = Path(os.environ.get("HY2_MANAGER_RENEW_LOG", str(DEFAULT_LOG)))
    if "--pre" in sys.argv[1:]:
        result = backup_referenced_certificates(base=base, state_dir=state_dir)
        print(json.dumps(result, ensure_ascii=True))
        return 1 if result["failed"] else 0
    lineage = os.environ.get("RENEWED_LINEAGE", "").strip()
    if not lineage:
        print("缺少 Certbot 环境变量 RENEWED_LINEAGE", file=sys.stderr)
        return 2
    try:
        result = process_renewal(lineage, base=base, state_dir=state_dir, log_path=log_path)
    except Exception as exc:
        print("HY2 证书续期部署钩子失败：" + str(exc), file=sys.stderr)
        return 1
    return 1 if result["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
