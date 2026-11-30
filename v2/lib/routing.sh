#!/usr/bin/env bash
edit_routes(){
  local node="$1" id expr route backup
  require_node "$node"
  echo "ACL 表达式需使用 Hysteria 2.14+；规则按从上到下首条匹配。"
  echo '示例：suffix("example.com") 或 proto == "udp" && dst.port == 443'
  read -r -p "目标 outbound 名称: " id
  [[ "$id" =~ ^[A-Za-z0-9_-]+$ ]] || die "出口名称无效"
  read -r -p "匹配表达式: " expr
  [[ -n "$expr" && "$expr" != *$'\n'* ]] || die "表达式不能为空或换行"
  route="$(node_path "$node")/routes.yaml"
  backup="$(backup_node "$node")"
  if ! python3 "$V2_ROOT/lib/config.py" route-add "$(node_config "$node")" "$route" "$id" "$expr"; then
    cp -a "$backup/config.yaml" "$(node_config "$node")"
    if [[ -f "$backup/routes.yaml" ]]; then cp -a "$backup/routes.yaml" "$route"; else rm -f "$route"; fi
    die "ACL 文件写入失败，已恢复原配置；备份：$backup"
  fi
  if systemctl restart "$(node_service "$node")" && service_active "$node"; then
    info "路由规则已应用"
  else
    cp -a "$backup/config.yaml" "$(node_config "$node")"
    if [[ -f "$backup/routes.yaml" ]]; then cp -a "$backup/routes.yaml" "$route"; else rm -f "$route"; fi
    systemctl restart "$(node_service "$node")" || true
    die "路由应用失败，已回滚：$backup"
  fi
}
