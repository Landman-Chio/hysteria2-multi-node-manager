#!/usr/bin/env bash
set -Eeuo pipefail
V2_VERSION="2.2.0"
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
valid_id(){
  local value="${1:-}" segment; local -a _parts
  [[ -n "$value" && ${#value} -le 64 && "$value" != /* && "$value" != */ ]] || return 1
  [[ "$value" != *"//"* && "$value" != *$'\n'* && "$value" != *$'\r'* ]] || return 1
  IFS='/' read -r -a _parts <<< "$value"
  for segment in "${_parts[@]}"; do
    [[ -n "$segment" && "$segment" != "." && "$segment" != ".." ]] || return 1
    [[ "$segment" =~ ^[[:alnum:]_.-]+$ ]] || return 1
  done
  return 0
}
node_slug(){
  local id="$1"
  if [[ "$id" =~ ^[a-z0-9][a-z0-9_-]{0,30}$ ]]; then printf '%s' "$id"
  else printf 'id-%s' "$(printf %s "$id" | sha256sum | cut -c1-24)"; fi
}
node_path(){
  if [[ "$1" == main ]]; then printf '%s' "$LEGACY_BASE"
  else printf '%s/%s' "$NODE_DIR" "$(node_slug "$1")"; fi
}
node_config(){ printf '%s/config.yaml' "$(node_path "$1")"; }
node_service(){
  if [[ "$1" == main ]]; then printf hysteria2-hop
  elif [[ "$1" =~ ^[a-z0-9][a-z0-9_-]{0,30}$ ]]; then printf 'hysteria2-hop-%s' "$1"
  else printf 'hysteria2-hop-n%s' "$(printf %s "$1" | sha256sum | cut -c1-16)"; fi
}
require_node(){ valid_id "$1" || die "节点 ID 无效"; [[ -s "$(node_config "$1")" ]] || die "节点不存在：$1"; }
backup_node(){
  require_node "$1"
  local dest slug
  install -d -m 0700 "$BACKUP_DIR"
  slug="$(node_slug "$1")"
  dest="$BACKUP_DIR/$slug-$(date +%Y%m%d-%H%M%S)"
  cp -a "$(node_path "$1")" "$dest"
  printf '%s\n' "$dest"
}
ensure_layout(){ install -d -m 0700 "$LEGACY_BASE" "$NODE_DIR" "$STATE_DIR" "$OUTBOUND_DIR" "$BACKUP_DIR"; }
list_nodes(){
  [[ -s "$LEGACY_BASE/config.yaml" ]] && printf 'main\n'
  [[ -d "$NODE_DIR" ]] || return 0
  local path id
  while IFS= read -r path; do
    [[ -s "$path/node.id" ]] && id="$(cat "$path/node.id")" || id="$(basename "$path")"
    printf '%s\n' "$id"
  done < <(find "$NODE_DIR" -mindepth 2 -maxdepth 2 -type f -name config.yaml -printf '%h\n' | sort)
}
service_active(){ systemctl is-active --quiet "$(node_service "$1")"; }
