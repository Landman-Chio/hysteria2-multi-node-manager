#!/usr/bin/env python3
"""Safe YAML config operations. Requires python3-yaml."""
import os, sys, tempfile, ipaddress, re, subprocess
from pathlib import Path
import yaml

def load(path):
    with open(path, encoding="utf-8") as f:
        value = yaml.safe_load(f) or {}
    if not isinstance(value, dict):
        raise ValueError("top-level YAML must be a mapping")
    return value

def save(path, value):
    p = Path(path); p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=p.name + ".", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            yaml.safe_dump(value, f, allow_unicode=True, sort_keys=False)
            f.flush(); os.fsync(f.fileno())
        os.chmod(tmp, 0o600); os.replace(tmp, p)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

def curl_quote(value):
    value = str(value).replace("\r", "").replace("\n", "")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

def probe_outbound(item):
    lines = []
    kind = item.get("type")
    if kind == "socks5":
        proxy = item.get("socks5", {})
        lines.append("proxy = " + curl_quote("socks5h://" + proxy["addr"]))
        if proxy.get("username"):
            lines.append("proxy-user = " + curl_quote(proxy["username"] + ":" + proxy.get("password", "")))
    elif kind == "http":
        lines.append("proxy = " + curl_quote(item.get("http", {}).get("url", "")))
    elif kind == "direct":
        direct = item.get("direct", {})
        bind = direct.get("bindIPv4") or direct.get("bindIPv6") or direct.get("bindDevice")
        if bind:
            lines.append("interface = " + curl_quote(bind))
    else:
        raise ValueError("unsupported outbound type for probe")
    fd, path = tempfile.mkstemp(prefix="hy2-curl-", text=True)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write("\n".join(lines) + "\n")
        result = subprocess.run(
            ["curl", "--config", path, "--connect-timeout", "5", "--max-time", "10",
             "--fail", "--silent", "--show-error", "https://api.ipify.org"],
            capture_output=True, text=True, check=False
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or "curl probe failed")
        return result.stdout.strip()
    finally:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass

def main():
    cmd, *a = sys.argv[1:]
    if cmd == "validate":
        load(a[0]); print("valid")
    elif cmd == "listen":
        print(str(load(a[0]).get("listen", "")))
    elif cmd == "outbound-write":
        oid, kind, *v = a
        if kind == "socks5":
            if not re.match(r"^(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:]+\]):[0-9]{1,5}$", v[0]):
                raise ValueError("SOCKS5 address must be host:port or [IPv6]:port")
            port = int(v[0].rsplit(":", 1)[1])
            if not 1 <= port <= 65535: raise ValueError("SOCKS5 port out of range")
            item = {"name": oid, "type": "socks5", "socks5": {"addr": v[0]}}
            if v[1]: item["socks5"].update(username=v[1], password=v[2])
        elif kind == "direct":
            direct = {"mode": "auto"}
            if v[0]:
                if ipaddress.ip_address(v[0]).version != 4: raise ValueError("bindIPv4 requires an IPv4 address")
                direct["bindIPv4"] = v[0]
            if v[1]:
                if ipaddress.ip_address(v[1]).version != 6: raise ValueError("bindIPv6 requires an IPv6 address")
                direct["bindIPv6"] = v[1]
            if v[2]: direct["bindDevice"] = v[2]
            if v[2] and (v[0] or v[1]): raise ValueError("bindDevice is mutually exclusive with bindIPv4/bindIPv6")
            item = {"name": oid, "type": "direct", "direct": direct}
        elif kind == "http":
            item = {"name": oid, "type": "http", "http": {"url": v[0], "insecure": False}}
        else: raise ValueError("unsupported outbound type")
        yaml.safe_dump(item, sys.stdout, allow_unicode=True, sort_keys=False)
    elif cmd == "outbound-type":
        print(load(a[0]).get("type", "unknown"))
    elif cmd == "probe-outbounds":
        config = load(a[0])
        failed = False
        for item in (config.get("outbounds") or [{"name": "direct-default", "type": "direct"}]):
            try:
                print(f"{item.get('name', 'unnamed')}: OK egress={probe_outbound(item)}")
            except Exception as exc:
                print(f"{item.get('name', 'unnamed')}: FAIL {exc}")
                failed = True
        if failed: raise SystemExit(1)
    elif cmd == "apply-outbound":
        config = load(a[0]); outbound = load(a[1])
        if not isinstance(outbound, dict) or not outbound.get("name"):
            raise ValueError("outbound profile must be a named mapping")
        current = config.get("outbounds", [])
        if not isinstance(current, list): raise ValueError("outbounds must be a list")
        config["outbounds"] = [outbound] + [x for x in current if not isinstance(x, dict) or x.get("name") != outbound["name"]]
        save(a[0], config)
    elif cmd == "apply-direct":
        config = load(a[0])
        current = config.get("outbounds", [])
        if not isinstance(current, list): raise ValueError("outbounds must be a list")
        direct = {"name": "default", "type": "direct", "direct": {"mode": "auto"}}
        config["outbounds"] = [direct] + [x for x in current if not isinstance(x, dict) or x.get("name") != "default"]
        save(a[0], config)
    elif cmd == "route-add":
        cfg, route_path, outbound, expr = a
        config = load(cfg)
        names = {x.get("name") for x in config.get("outbounds", []) if isinstance(x, dict)}
        if outbound not in names and outbound.lower() not in {"direct", "reject", "default"}:
            raise ValueError("outbound does not exist in this node config")
        p = Path(route_path); rules = []
        existing_acl = config.get("acl", {}) or {}
        if p.exists():
            rules = yaml.safe_load(p.read_text(encoding="utf-8")) or []
        elif existing_acl.get("rules"):
            rules = existing_acl["rules"]
        elif existing_acl.get("rulesFile"):
            old_rules = Path(existing_acl["rulesFile"])
            if old_rules.is_file():
                rules = yaml.safe_load(old_rules.read_text(encoding="utf-8")) or []
        if not isinstance(rules, list): raise ValueError("ACL rules must be a YAML list")
        rules.append({"outbound": outbound, "match": expr})
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(yaml.safe_dump(rules, allow_unicode=True, sort_keys=False), encoding="utf-8")
        os.chmod(p, 0o600)
        preserved_acl = {k: v for k, v in existing_acl.items() if k not in {"rules", "rulesFile"}}
        preserved_acl["rulesFile"] = str(p)
        config["acl"] = preserved_acl
        save(cfg, config)
    else: raise ValueError("unknown operation")
if __name__ == "__main__":
    try: main()
    except Exception as e:
        print(f"config helper: {e}", file=sys.stderr); raise SystemExit(1)
