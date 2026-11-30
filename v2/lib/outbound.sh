#!/usr/bin/env bash
outbound_file(){ printf '%s/%s.yaml' "$OUTBOUND_DIR" "$1"; }
add_outbound_profile(){
  local id kind addr user pass v4 v6 dev url tmp
  read -r -p "出口 ID: " id
  [[ "$id" =~ ^[A-Za-z0-9_-]{1,32}$ ]] || die "出口 ID 仅允许 1-32 位字母、数字、下划线、横杠"
  [[ ! -e "$(outbound_file "$id")" ]] || die "出口已存在"
  echo "1) SOCKS5/SOCKS5H  2) 本地 Direct  3) HTTP/HTTPS"
  read -r -p "类型 [1-3]: " kind
  tmp="$(mktemp)"
  case "$kind" in
    1)
      read -r -p "代理地址 host:port: " addr
      [[ "$addr" =~ ^[A-Za-z0-9._:-]+:[0-9]{1,5}$ ]] || die "代理地址格式无效"
      read -r -p "用户名（无认证留空）: " user
      pass=""
      if [[ -n "$user" ]]; then read -r -s -p "密码: " pass; echo; fi
      python3 "$V2_ROOT/lib/config.py" outbound-write "$id" socks5 "$addr" "$user" "$pass" > "$tmp"
      ;;
    2)
      read -r -p "绑定 IPv4（可空）: " v4
      read -r -p "绑定 IPv6（可空）: " v6
      read -r -p "绑定网卡（可空）: " dev
      [[ -n "$v4$v6$dev" ]] || die "至少填写一个绑定 IP 或网卡"
      [[ -z "$dev" || -z "$v4$v6" ]] || die "bindDevice 不能与 bindIPv4/bindIPv6 同时使用"
      python3 "$V2_ROOT/lib/config.py" outbound-write "$id" direct "$v4" "$v6" "$dev" > "$tmp"
      ;;
    3)
      read -r -p "代理 URL（http:// 或 https://）: " url
      [[ "$url" =~ ^https?://[^[:space:]]+$ ]] || die "URL 无效"
      python3 "$V2_ROOT/lib/config.py" outbound-write "$id" http "$url" > "$tmp"
      ;;
    *) rm -f "$tmp"; die "类型无效" ;;
  esac
  install -m 0600 "$tmp" "$(outbound_file "$id")"; rm -f "$tmp"
  info "出口已保存：$id"
}
list_outbounds(){
  local f
  shopt -s nullglob
  for f in "$OUTBOUND_DIR"/*.yaml; do
    printf '%-20s %s\n' "$(basename "$f" .yaml)" "$(python3 "$V2_ROOT/lib/config.py" outbound-type "$f")"
  done
  shopt -u nullglob
}
assign_outbound(){
  local node="$1" id f backup
  require_node "$node"
  read -r -p "出口 ID: " id
  valid_id "$id" || die "出口 ID 无效"
  f="$(outbound_file "$id")"; [[ -s "$f" ]] || die "出口不存在"
  backup="$(backup_node "$node")"
  if ! python3 "$V2_ROOT/lib/config.py" apply-outbound "$(node_config "$node")" "$f"; then
    cp -a "$backup/config.yaml" "$(node_config "$node")"
    die "出口配置写入失败，已恢复原配置；备份：$backup"
  fi
  if systemctl restart "$(node_service "$node")" && service_active "$node"; then
    info "节点 $node 已应用出口 $id"
  else
    cp -a "$backup/config.yaml" "$(node_config "$node")"
    systemctl restart "$(node_service "$node")" || true
    die "应用失败，已回滚配置：$backup"
  fi
}
