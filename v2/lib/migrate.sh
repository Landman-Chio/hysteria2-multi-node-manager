#!/usr/bin/env bash
migrate_v15(){
  ensure_layout
  local stamp backup count=0 cfg id
  stamp="$(date +%Y%m%d-%H%M%S)"
  backup="$BACKUP_DIR/pre-v2-migration-$stamp"
  install -d -m 0700 "$backup"
  [[ ! -d "$LEGACY_BASE" ]] || cp -a "$LEGACY_BASE/." "$backup/"
  info "迁移前备份：$backup"
  : > "$STATE_DIR/nodes.tsv"
  if [[ -s "$LEGACY_BASE/config.yaml" ]]; then
    printf 'main\t%s\t%s\n' "$LEGACY_BASE/config.yaml" "$(node_service main)" >> "$STATE_DIR/nodes.tsv"
    count=$((count+1))
  fi
  if [[ -d "$NODE_DIR" ]]; then
    while IFS= read -r cfg; do
      id="$(basename "$(dirname "$cfg")")"
      valid_id "$id" || { warn "跳过无效节点目录：$id"; continue; }
      printf '%s\t%s\t%s\n' "$id" "$cfg" "$(node_service "$id")" >> "$STATE_DIR/nodes.tsv"
      count=$((count+1))
    done < <(find "$NODE_DIR" -mindepth 2 -maxdepth 2 -type f -name config.yaml | sort)
  fi
  sort -u "$STATE_DIR/nodes.tsv" -o "$STATE_DIR/nodes.tsv"
  chmod 0600 "$STATE_DIR/nodes.tsv"
  info "已登记 $count 个旧节点；未移动配置、未停止服务、未改动证书和端口。"
}
