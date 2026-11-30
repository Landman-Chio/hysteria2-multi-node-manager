#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HYSTERIA_BIN="${HYSTERIA_BIN:-/usr/local/bin/hysteria}"
[[ -x "$HYSTERIA_BIN" ]] || { echo "Hysteria binary missing: $HYSTERIA_BIN" >&2; exit 1; }
[[ "$EUID" -eq 0 ]] || { echo "Run this integration test as root" >&2; exit 1; }
TMP="$(mktemp -d)"
UNIT="hy2-ci-integration.service"
RANGE_PID=""
cleanup() {
  set +e
  if command -v systemctl >/dev/null 2>&1 && [[ "$(ps -p 1 -o comm= 2>/dev/null | tr -d ' ')" == "systemd" ]]; then
    systemctl stop "$UNIT" >/dev/null 2>&1
    rm -f "/run/systemd/system/$UNIT"
    systemctl daemon-reload >/dev/null 2>&1
  fi
  if [[ -n "$RANGE_PID" ]]; then kill "$RANGE_PID" >/dev/null 2>&1; wait "$RANGE_PID" >/dev/null 2>&1; fi
  rm -rf "$TMP"
}
trap cleanup EXIT
openssl req -x509 -newkey rsa:2048 -nodes -keyout "$TMP/key.pem" -out "$TMP/cert.pem" -days 1 -subj "/CN=localhost" >/dev/null 2>&1
python "$ROOT/v2/lib/config.py" outbound-write default direct "" "" "" > "$TMP/outbound.yaml"
python "$ROOT/v2/lib/node.py" "$TMP/range.yaml" localhost 44330 44332 "$TMP/cert.pem" "$TMP/key.pem" "ci-integration-password-0123456789" "$TMP/outbound.yaml" "" none "" "$TMP/www"
python - "$TMP/range.yaml" "$TMP/single.yaml" <<'PY'
import sys, yaml
source, target = sys.argv[1:]
doc = yaml.safe_load(open(source, encoding="utf-8"))
assert doc["listen"] == ":44330-44332", doc.get("listen")
assert doc["tls"]["cert"].endswith("cert.pem")
assert doc["auth"]["password"] == "ci-integration-password-0123456789"
doc["listen"] = ":44339"
with open(target, "w", encoding="utf-8") as f:
    yaml.safe_dump(doc, f, sort_keys=False)
PY
echo "[integration] generated multi-port configuration structure: OK"
"$HYSTERIA_BIN" version
set +e
HYSTERIA_FIREWALL_BACKEND=nftables "$HYSTERIA_BIN" server -c "$TMP/range.yaml" >"$TMP/range.log" 2>&1 &
RANGE_PID=$!
sleep 4
if kill -0 "$RANGE_PID" >/dev/null 2>&1; then
  echo "[integration] real Hysteria port-range listener: started"
  kill "$RANGE_PID" >/dev/null 2>&1
  wait "$RANGE_PID"
  RANGE_PID=""
  echo "[integration] real Hysteria port-range listener: stopped"
else
  wait "$RANGE_PID"
  RANGE_RC=$?
  RANGE_PID=""
  cat "$TMP/range.log"
  if grep -Eqi 'operation not permitted|permission denied|not permitted|net_admin|permission' "$TMP/range.log"; then
    echo "::warning::Runner does not permit firewall administration; port-range runtime test skipped."
  else
    echo "Hysteria failed to start with generated port-range config (exit $RANGE_RC)." >&2
    exit 1
  fi
fi
set -e
if command -v systemctl >/dev/null 2>&1 && [[ "$(ps -p 1 -o comm= 2>/dev/null | tr -d ' ')" == "systemd" ]]; then
  cat > "/run/systemd/system/$UNIT" <<EOF
[Unit]
Description=HY2 CI Integration Test
After=network.target
[Service]
Type=simple
ExecStart=$HYSTERIA_BIN server -c $TMP/single.yaml
Restart=no
[Install]
WantedBy=multi-user.target
EOF
  chmod 0644 "/run/systemd/system/$UNIT"
  systemctl daemon-reload
  systemctl start "$UNIT"
  for _ in $(seq 1 10); do systemctl is-active --quiet "$UNIT" && break; sleep 1; done
  systemctl is-active --quiet "$UNIT" || { systemctl status "$UNIT" --no-pager; journalctl -u "$UNIT" -n 80 --no-pager; exit 1; }
  echo "[integration] systemd service active: OK"
  systemctl stop "$UNIT"
  ! systemctl is-active --quiet "$UNIT"
  echo "[integration] systemd stop lifecycle: OK"
else
  "$HYSTERIA_BIN" server -c "$TMP/single.yaml" >"$TMP/single.log" 2>&1 &
  PID=$!
  sleep 3
  kill -0 "$PID" >/dev/null 2>&1 || { cat "$TMP/single.log"; exit 1; }
  kill "$PID"
  wait "$PID" || true
  echo "::warning::systemd is not PID 1 on this runner; direct process lifecycle was tested instead."
fi
