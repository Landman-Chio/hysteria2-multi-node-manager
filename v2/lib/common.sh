#!/usr/bin/env bash
set -Eeuo pipefail
V2_VERSION="2.1.0"
LEGACY_BASE="/etc/hysteria2-hop"
STATE_DIR="$LEGACY_BASE/.manager-v2"
NODE_DIR="$LEGACY_BASE/nodes"
OUTBOUND_DIR="$STATE_DIR/outbounds"
BACKUP_DIR="/root/hysteria2-manager-backups"
HY_BIN="/usr/local/bin/hysteria"
info(){ printf '[+] %s\n' "$*"; }
warn(){ printf '[!] %s\n' "$*" >&2; }
die(){ printf '[x] %s\n' "$*" >&2; return 1; }
need_root(){ [[ $EUID -eq 0 ]] || die "请使用 root 运行"; }
valid_id(){ [[ \${1:-} =~ ^[a-z0-9][a-z0-9-]{0,30}$ ]]; }
node_path(){ [[ "$1" == main ]] && printf '%s' "$LEGACY_BASE" || printf '%s/%s' "$NODE_DIR" "$1"; }
node_config(){ printf '%s/config.yaml' "$(node_path "$1")"; }
node_service(){ [[ "$1" == main ]] && printf hysteria2-hop || printf 'hysteria2-hop-%s' "$1"; }
require_node(){ valid_id "$1" || die "节点 ID 无效"; [[ -s "$(node_config "$1")" ]] || die "节点不存在：$1"; }
backup_node(){
  require_node "$1"
  local dest
  install -d -m 0700 "$BACKUP_DIR"
  dest="$BACKUP_DIR/$1-$(date +%Y%m%d-%H%M%S)"
  cp -a "$(node_path "$1")" "$dest"
  printf '%s\n' "$dest"
}
ensure_layout(){ install -d -m 0700 "$LEGACY_BASE" "$NODE_DIR" "$STATE_DIR" "$OUTBOUND_DIR" "$BACKUP_DIR"; }
list_nodes(){
  [[ -s "$LEGACY_BASE/config.yaml" ]] && printf 'main\n'
  [[ ! -d "$NODE_DIR" ]] || find "$NODE_DIR" -mindepth 2 -maxdepth 2 -type f -name config.yaml -printf '%h\n' | sed "s#^$NODE_DIR/##" | sort
}
service_active(){ systemctl is-active --quiet "$(node_service "$1")"; }
