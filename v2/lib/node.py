#!/usr/bin/env python3
import sys, yaml, os, html
from pathlib import Path

def main():
    _, config, domain, start, end, cert, key, auth, outbound_file, obfs_password, masq_mode, masq_value, web_dir = sys.argv
    with open(outbound_file, encoding="utf-8") as f:
        outbound = yaml.safe_load(f)
    doc = {
        "listen": f":{start}-{end}",
        "tls": {"cert": cert, "key": key, "sniGuard": "strict"},
        "auth": {"type": "password", "password": auth},
        "outbounds": [outbound],
    }
    if obfs_password:
        doc["obfs"] = {"type": "salamander", "salamander": {"password": obfs_password}}
    if masq_mode == "proxy":
        doc["masquerade"] = {"type": "proxy", "proxy": {"url": masq_value, "rewriteHost": True}}
    elif masq_mode == "file":
        page = Path(web_dir); page.mkdir(parents=True, exist_ok=True)
        title = html.escape(masq_value)
        (page / "index.html").write_text(
            f'<!doctype html><html><head><meta charset="utf-8"><title>{title}</title></head><body><h1>{title}</h1></body></html>\n',
            encoding="utf-8"
        )
        doc["masquerade"] = {"type": "file", "file": {"dir": str(page)}}
    elif masq_mode == "string":
        doc["masquerade"] = {"type": "string", "string": {
            "content": masq_value,
            "headers": {"content-type": "text/plain; charset=utf-8"},
            "statusCode": 200
        }}
    p = Path(config); p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as f:
        yaml.safe_dump(doc, f, allow_unicode=True, sort_keys=False)
    os.chmod(p, 0o600)

if __name__ == "__main__":
    try: main()
    except Exception as exc:
        print(f"node builder: {exc}", file=sys.stderr); raise SystemExit(1)
