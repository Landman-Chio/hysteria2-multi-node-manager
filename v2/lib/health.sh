#!/usr/bin/env bash
node_health(){
  local id="$1" cfg svc failed=0 listen
  require_node "$id"; cfg="$(node_config "$id")"; svc="$(node_service "$id")"
  echo "========== 节点诊断：$id =========="
  if systemctl is-active --quiet "$svc"; then info "systemd：运行中"; else warn "systemd：未运行"; failed=1; fi
  if python3 "$V2_ROOT/lib/config.py" validate "$cfg"; then info "YAML：有效"; else warn "YAML：无效"; failed=1; fi
  listen="$(python3 "$V2_ROOT/lib/config.py" listen "$cfg" 2>/dev/null || true)"
  [[ -z "$listen" ]] || info "配置监听：$listen"
  echo "出口连通性 / 实际出口 IP（通过 HTTPS 探测 api.ipify.org）："
  if python3 "$V2_ROOT/lib/config.py" probe-outbounds "$cfg"; then
    info "所有已配置出口探测成功"
  else
    warn "至少一个出口探测失败；检查出口地址、认证、上游 UDP/TCP 能力及 VPS 出网策略"
    failed=1
  fi
  echo "最近告警/错误日志："
  journalctl -u "$svc" -p warning..alert -n 30 --no-pager || true
  return "$failed"
}
repair_node(){
  local id="$1" backup
  require_node "$id"; backup="$(backup_node "$id")"
  python3 "$V2_ROOT/lib/config.py" validate "$(node_config "$id")" >/dev/null || die "配置 YAML 无效，拒绝盲目修复"
  systemctl restart "$(node_service "$id")" || true
  sleep 2
  if service_active "$id"; then info "节点 $id 已恢复"; return 0; fi
  warn "重启无效，恢复原配置"
  cp -a "$backup/config.yaml" "$(node_config "$id")"
  systemctl restart "$(node_service "$id")" || true
  die "自动修复失败；查看 journalctl -u $(node_service "$id")"
}
