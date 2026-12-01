#!/usr/bin/env bash
# Hysteria 2 Multi-Node Manager v2.2.0
set -Eeuo pipefail
SELF_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
V2_ROOT="$SELF_DIR/v2"
if [[ ! -d "$V2_ROOT/lib" ]]; then
  V2_ROOT="/usr/local/lib/hy2-manager-v2"
  install -d -m 0755 "$V2_ROOT/lib"
  RAW_BASE="https://raw.githubusercontent.com/Landman-Chio/hysteria2-multi-node-manager/main"
  for module in common.sh outbound.sh routing.sh health.sh migrate.sh; do
    curl -fsSL "$RAW_BASE/v2/lib/$module" -o "$V2_ROOT/lib/$module"
  done
  for helper in config.py node.py web.py certificates.py cert_renew_hook.py; do
    curl -fsSL "$RAW_BASE/v2/lib/$helper" -o "$V2_ROOT/lib/$helper"
  done
  chmod 0644 "$V2_ROOT/lib/"*
else
  # A checked-out source tree is authoritative; the installed command gets refreshed at install time.
  :
fi
source "$V2_ROOT/lib/common.sh"
source "$V2_ROOT/lib/outbound.sh"
source "$V2_ROOT/lib/routing.sh"
source "$V2_ROOT/lib/health.sh"
source "$V2_ROOT/lib/migrate.sh"

install_manager(){
  need_root
  local target="/usr/local/sbin/hy2-manager" legacy="/usr/local/sbin/hy2-manager-v1.5"
  local source_path="$SELF_DIR/hysteria2_port_hopping_manager_v1.5.0.sh"
  if [[ -f "$target" && ! "$target" -ef "$0" ]]; then cp -a "$target" "$target.bak.$(date +%Y%m%d-%H%M%S)"; fi
  if [[ ! -e "$legacy" ]]; then
    local legacy_tmp
    legacy_tmp="$(mktemp)"
    if [[ -f "$source_path" ]]; then cp "$source_path" "$legacy_tmp"; else
      curl -fL --retry 3 "https://raw.githubusercontent.com/Landman-Chio/hysteria2-multi-node-manager/main/hysteria2_port_hopping_manager_v1.5.0.sh" -o "$legacy_tmp"
    fi
    sed -i 's#MANAGER="/usr/local/sbin/hy2-manager"#MANAGER="/usr/local/sbin/hy2-manager-v1.5"#; s#COMMAND="/usr/local/bin/hy2"#COMMAND="/usr/local/bin/hy2-v1.5"#' "$legacy_tmp"
    install -m 0755 "$legacy_tmp" "$legacy"
    rm -f "$legacy_tmp"
    ln -sfn "$legacy" /usr/local/bin/hy2-v1.5
  fi
  local install_root="/usr/local/lib/hy2-manager-v2"
  install -d -m 0755 "$install_root/lib"
  if [[ -d "$SELF_DIR/v2" ]]; then
    cp -a "$SELF_DIR/v2/." "$install_root/"
  else
    local raw_base="https://raw.githubusercontent.com/Landman-Chio/hysteria2-multi-node-manager/main"
    local module
    for module in common.sh outbound.sh routing.sh health.sh migrate.sh; do
      curl -fsSL --retry 3 "$raw_base/v2/lib/$module" -o "$install_root/lib/$module.new"
      chmod 0644 "$install_root/lib/$module.new"; mv -f "$install_root/lib/$module.new" "$install_root/lib/$module"
    done
    for module in config.py node.py web.py certificates.py cert_renew_hook.py; do
      curl -fsSL --retry 3 "$raw_base/v2/lib/$module" -o "$install_root/lib/$module.new"
      chmod 0644 "$install_root/lib/$module.new"; mv -f "$install_root/lib/$module.new" "$install_root/lib/$module"
    done
  fi
  install -m 0755 "$0" "$target"
  ln -sfn "$target" /usr/local/bin/hy2
  info "v2 管理器已安装；旧版入口保留为 hy2-manager-v1.5"
}
write_unit(){
  local id="$1" cfg svc unit
  cfg="$(node_config "$id")"; svc="$(node_service "$id")"; unit="/etc/systemd/system/$svc.service"
  cat > "$unit" <<EOF
[Unit]
Description=Hysteria 2 Managed Node ($id)
Wants=network-online.target
After=network-online.target
[Service]
Type=simple
User=root
ExecStart=$HY_BIN server -c $cfg
Restart=on-failure
RestartSec=3
LimitNOFILE=1048576
NoNewPrivileges=true
[Install]
WantedBy=multi-user.target
EOF
  chmod 0644 "$unit"; systemctl daemon-reload; systemctl enable "$svc" >/dev/null
}
new_node(){
  need_root; ensure_layout
  [[ -x "$HY_BIN" ]] || die "未安装 Hysteria 核心；请先通过旧版菜单安装"
  local id id_fragment domain cert key range start end auth outid outtmp dir svc uri obfs_mode obfs_pass masq_mode masq_value web_dir obfs_query
  read -r -p "节点 ID（如 hk2）: " id
  valid_id "$id" || die "节点 ID 格式无效"
  [[ "$id" != main ]] || die "main 是保留节点标识"
  dir="$(node_path "$id")"; [[ ! -e "$dir" ]] || die "节点已存在"
  read -r -p "节点域名/SNI: " domain
  [[ "$domain" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,}$ ]] || die "域名格式无效"
  read -r -p "证书 fullchain.pem 路径: " cert
  read -r -p "私钥 privkey.pem 路径: " key
  [[ -f "$cert" && -f "$key" && "$cert" == /* && "$key" == /* ]] || die "证书或私钥文件无效"
  read -r -p "UDP 端口跳跃范围（如 30000-30100）: " range
  [[ "$range" =~ ^([0-9]{1,5})-([0-9]{1,5})$ ]] || die "端口范围格式错误"
  start=$((10#${BASH_REMATCH[1]})); end=$((10#${BASH_REMATCH[2]}))
  (( start >= 1024 && end <= 65535 && start < end )) || die "端口范围无效"
  local other cfg other_range
  while IFS= read -r other; do
    cfg="$(node_config "$other")"
    other_range="$(python3 "$V2_ROOT/lib/config.py" listen "$cfg" 2>/dev/null | grep -oE '[0-9]+-[0-9]+' | head -n1 || true)"
    if [[ "$other_range" =~ ^([0-9]+)-([0-9]+)$ ]]; then
      local os=$((10#${BASH_REMATCH[1]})) oe=$((10#${BASH_REMATCH[2]}))
      (( end < os || start > oe )) || die "端口范围与节点 $other 冲突：$other_range"
    fi
  done < <(list_nodes)
  echo "Salamander 混淆：1) 关闭 2) 开启"
  read -r -p "选择 [1-2]: " obfs_mode
  obfs_pass=""
  if [[ "$obfs_mode" == 2 ]]; then obfs_pass="$(openssl rand -hex 24)"; elif [[ "$obfs_mode" != 1 ]]; then die "混淆选项无效"; fi
  echo "伪装响应：1) HTTPS 反向代理 2) 本地静态网页 3) 自定义文本 4) 不配置"
  read -r -p "选择 [1-4]: " masq_mode
  masq_value=""
  case "$masq_mode" in
    1) read -r -p "伪装目标 HTTPS URL: " masq_value; [[ "$masq_value" =~ ^https://[^[:space:]]+$ ]] || die "伪装 URL 无效" ;;
    2) read -r -p "静态网页标题: " masq_value ;;
    3) read -r -p "伪装返回文本: " masq_value ;;
    4) ;;
    *) die "伪装选项无效" ;;
  esac
  web_dir="$dir/www"
  read -r -p "出口配置 ID（留空使用本机默认直连）: " outid
  outtmp="$(mktemp)"
  if [[ -n "$outid" ]]; then
    valid_id "$outid" || die "出口 ID 无效"
    [[ -s "$OUTBOUND_DIR/$outid.yaml" ]] || die "出口不存在"
    cp "$OUTBOUND_DIR/$outid.yaml" "$outtmp"
  else
    python3 "$V2_ROOT/lib/config.py" outbound-write default direct "" "" "" > "$outtmp"
  fi
  auth="$(openssl rand -hex 24)"
  mkdir -p "$dir"; chmod 0700 "$dir"
  python3 "$V2_ROOT/lib/node.py" "$(node_config "$id")" "$domain" "$start" "$end" "$cert" "$key" "$auth" "$outtmp" "$obfs_pass" "$([[ "$masq_mode" == 1 ]] && echo proxy || ([[ "$masq_mode" == 2 ]] && echo file || ([[ "$masq_mode" == 3 ]] && echo string || echo none)))" "$masq_value" "$web_dir"
  rm -f "$outtmp"
  printf '%s\n' "$id" > "$dir/node.id"; chmod 0600 "$dir/node.id"
  printf 'NODE_ID=%q\nDOMAIN=%q\nPORT_RANGE=%q\n' "$id" "$domain" "$range" > "$dir/node.env"; chmod 0600 "$dir/node.env"
  write_unit "$id"; svc="$(node_service "$id")"
  if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q 'Status: active'; then ufw allow "$start:$end/udp" comment "Hysteria2 $id" || warn "UFW 规则添加失败"; fi
  systemctl restart "$svc"; sleep 2
  if ! service_active "$id"; then journalctl -u "$svc" -n 60 --no-pager || true; die "节点启动失败；配置保留在 $dir"; fi
  mkdir -p "$dir/links" "$dir/qr"
  obfs_query=""
  if [[ -n "$obfs_pass" ]]; then
    obfs_query="&obfs=salamander&obfs-password=$(python3 -c 'import sys,urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$obfs_pass")"
  fi
  id_fragment="$(python3 -c 'import sys,urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$id")"
  uri="hysteria2://$auth@$domain:$start/?mport=$start-$end&sni=$domain&insecure=0$obfs_query#$id_fragment"
  sr_uri="hysteria2://$auth@$domain:$start-$end/?sni=$domain&insecure=0$obfs_query#$id_fragment"
  printf '%s\n' "$uri" > "$dir/links/v2rayng.txt"
  printf '%s\n' "$uri" > "$dir/links/v2rayn.txt"
  printf '%s\n' "$sr_uri" > "$dir/links/shadowrocket.txt"
  chmod 0600 "$dir/links/"*.txt
  {
    printf 'server: "%s:%s-%s"\n' "$domain" "$start" "$end"
    printf 'auth: "%s"\n' "$auth"
    printf 'tls:\n  sni: "%s"\n  insecure: false\n' "$domain"
    if [[ -n "$obfs_pass" ]]; then printf 'obfs:\n  type: salamander\n  salamander:\n    password: "%s"\n' "$obfs_pass"; fi
    printf 'transport:\n  udp:\n    hopInterval: 30s\n'
    printf 'socks5:\n  listen: 127.0.0.1:1080\n'
  } > "$dir/client.yaml"
  chmod 0600 "$dir/client.yaml"
  if command -v qrencode >/dev/null 2>&1; then
    qrencode -o "$dir/qr/v2rayng.png" -s 8 -m 2 "$uri"
    qrencode -o "$dir/qr/v2rayn.png" -s 8 -m 2 "$uri"
    qrencode -o "$dir/qr/shadowrocket.png" -s 8 -m 2 "$sr_uri"
    chmod 0600 "$dir/qr/"*.png
  fi
  info "节点 $id 已创建并启动；分享链接：$dir/links/v2rayng.txt"
  warn "请在云安全组放行 UDP $start-$end。"
}
select_node(){ local id; read -r -p "节点 ID（main 为旧主节点）: " id; require_node "$id"; printf '%s' "$id"; }
show_nodes(){
  local id svc
  while IFS= read -r id; do
    [[ -n "$id" ]] || continue
    svc="$(node_service "$id")"
    if systemctl is-active --quiet "$svc"; then printf '[运行中] %-16s %s\n' "$id" "$svc"; else printf '[已停止] %-16s %s\n' "$id" "$svc"; fi
  done < <(list_nodes)
}
node_actions(){
  local id svc choice
  id="$(select_node)"; svc="$(node_service "$id")"
  echo "1) 状态诊断  2) 重启  3) 自动修复  4) 查看日志  5) 分配出口  6) 添加 ACL 规则  7) 删除节点"
  read -r -p "选择: " choice
  case "$choice" in
    1) node_health "$id" || true ;;
    2) systemctl restart "$svc"; systemctl --no-pager --full status "$svc" || true ;;
    3) repair_node "$id" ;;
    4) journalctl -u "$svc" -n 100 --no-pager ;;
    5) assign_outbound "$id" ;;
    6) edit_routes "$id" ;;
    7)
      [[ "$id" != main ]] || die "主节点不能通过 v2 菜单删除，请使用旧版卸载流程"
      local confirm
      read -r -p "确认删除节点 $id？输入 DELETE-$id: " confirm
      [[ "$confirm" == "DELETE-$id" ]] || { info "已取消"; return; }
      systemctl disable --now "$svc" 2>/dev/null || true
      rm -f "/etc/systemd/system/$svc.service"
      systemctl daemon-reload
      rm -rf "$(node_path "$id")"
      info "节点 $id 已删除；其他节点未修改。请手动检查云安全组和 UFW 规则。"
      ;;
    *) warn "无效选项" ;;
  esac
}
backup_all(){
  local stamp dest
  ensure_layout; stamp="$(date +%Y%m%d-%H%M%S)"; dest="$BACKUP_DIR/full-$stamp"
  install -d -m 0700 "$dest"; cp -a "$LEGACY_BASE/." "$dest/"
  tar -czf "$dest.tar.gz" -C "$BACKUP_DIR" "full-$stamp"; chmod 0600 "$dest.tar.gz"; rm -rf "$dest"
  info "全量备份：$dest.tar.gz"
}
update_core(){
  need_root
  [[ -x "$HY_BIN" ]] || die "未找到 Hysteria 核心：$HY_BIN；请先通过 v1.5.0 兼容菜单安装"
  local arch asset tmp id svc old
  case "$(uname -m)" in x86_64|amd64) asset=hysteria-linux-amd64 ;; aarch64|arm64) asset=hysteria-linux-arm64 ;; *) die "不支持的 CPU 架构" ;; esac
  tmp="$(mktemp)"
  curl -fL --retry 3 --connect-timeout 15 "https://github.com/apernet/hysteria/releases/latest/download/$asset" -o "$tmp"
  install -m 0755 "$tmp" "$HY_BIN.new"; rm -f "$tmp"; "$HY_BIN.new" version
  cp -a "$HY_BIN" "$HY_BIN.bak.$(date +%Y%m%d-%H%M%S)"; mv -f "$HY_BIN.new" "$HY_BIN"
  while IFS= read -r id; do
    [[ -n "$id" ]] || continue
    svc="$(node_service "$id")"; systemctl restart "$svc" || true; sleep 1
    if ! systemctl is-active --quiet "$svc"; then
      warn "节点 $id 更新后未启动；恢复核心二进制"
      old="$(ls -1t "$HY_BIN".bak.* 2>/dev/null | head -n1)"
      [[ -z "$old" ]] || cp -a "$old" "$HY_BIN"
      while IFS= read -r rollback_id; do
        [[ -n "$rollback_id" ]] || continue
        systemctl restart "$(node_service "$rollback_id")" || true
      done < <(list_nodes)
      die "核心更新回滚；已尝试重启全部节点，请逐个检查状态"
    fi
  done < <(list_nodes)
  info "核心更新完成"
}
legacy_menu(){
  if [[ -x /usr/local/sbin/hy2-manager-v1.5 ]]; then /usr/local/sbin/hy2-manager-v1.5
  else
    local legacy_tmp
    legacy_tmp="$(mktemp)"
    if [[ -f "$SELF_DIR/hysteria2_port_hopping_manager_v1.5.0.sh" ]]; then
      cp "$SELF_DIR/hysteria2_port_hopping_manager_v1.5.0.sh" "$legacy_tmp"
    elif ! curl -fL --retry 3 "https://raw.githubusercontent.com/Landman-Chio/hysteria2-multi-node-manager/main/hysteria2_port_hopping_manager_v1.5.0.sh" -o "$legacy_tmp"; then
      warn "无法下载 v1.5.0 兼容入口"; rm -f "$legacy_tmp"; return 1
    fi
    sed -i 's#MANAGER="/usr/local/sbin/hy2-manager"#MANAGER="/usr/local/sbin/hy2-manager-v1.5"#; s#COMMAND="/usr/local/bin/hy2"#COMMAND="/usr/local/bin/hy2-v1.5"#' "$legacy_tmp"
    install -m 0755 "$legacy_tmp" /usr/local/sbin/hy2-manager-v1.5
    ln -sfn /usr/local/sbin/hy2-manager-v1.5 /usr/local/bin/hy2-v1.5
    rm -f "$legacy_tmp"
    /usr/local/sbin/hy2-manager-v1.5
  fi
}
menu(){
  need_root; ensure_layout
  if ! python3 -c 'import yaml' >/dev/null 2>&1; then
    command -v apt-get >/dev/null 2>&1 || die "缺少 PyYAML，请安装 python3-yaml"
    apt-get update -y && apt-get install -y python3-yaml
  fi
  echo "=================================================="
  echo " Hysteria 2 Multi-Node Manager v$V2_VERSION"
  echo "=================================================="
  echo "1) 迁移/扫描 v1.5.0 旧节点（不停止服务）"
  echo "2) 查看所有节点"
  echo "3) 新增节点"
  echo "4) 节点诊断/管理"
  echo "5) 出口管理（添加/查看）"
  echo "6) 全量备份"
  echo "7) 更新 Hysteria 核心"
  echo "8) 打开 v1.5.0 兼容菜单（证书/伪装/二维码等原功能）"
  echo "9) 安装 v2 管理命令"
  echo "0) 退出"
  local c
  read -r -p "请选择 [0-9]: " c
  case "$c" in
    1) migrate_v15 ;;
    2) show_nodes ;;
    3) new_node ;;
    4) node_actions ;;
    5) echo "1) 添加出口 2) 查看出口"; read -r -p "选择: " c; if [[ "$c" == 1 ]]; then add_outbound_profile; else list_outbounds; fi ;;
    6) backup_all ;;
    7) update_core ;;
    8) legacy_menu ;;
    9) install_manager ;;
    0) exit 0 ;;
    *) die "无效选项" ;;
  esac
}


install_cert_renewal(){
  need_root
  local install_root="/usr/local/lib/hy2-manager-v2/lib" certbot_bin
  certbot_bin="$(command -v certbot || true)"
  if [[ -z "$certbot_bin" ]] && command -v apt-get >/dev/null 2>&1; then
    info "正在安装 Certbot 和 Cloudflare DNS 插件…"
    DEBIAN_FRONTEND=noninteractive apt-get install -y certbot python3-certbot-dns-cloudflare >/dev/null || warn "Certbot/Cloudflare 插件安装失败；HTTP-01/DNS-01 申请暂不可用，可稍后运行 hy2 web renewal 重试。"
    certbot_bin="$(command -v certbot || true)"
  fi
  [[ -n "$certbot_bin" ]] || { warn "未检测到 Certbot；请安装 certbot 后运行 hy2 web renewal 启用自动续期。"; return 0; }
  if command -v apt-get >/dev/null 2>&1 && ! dpkg-query -W -f='\${Status}' python3-certbot-dns-cloudflare 2>/dev/null | grep -q 'install ok installed'; then
    DEBIAN_FRONTEND=noninteractive apt-get install -y python3-certbot-dns-cloudflare >/dev/null || warn "Cloudflare DNS 插件安装失败；HTTP-01 仍可使用，DNS-01 需要安装 python3-certbot-dns-cloudflare。"
  fi
  install -d -m 0700 /etc/letsencrypt/hy2-cloudflare
  install -d -m 0755 "$install_root" /etc/letsencrypt/renewal-hooks/pre /etc/letsencrypt/renewal-hooks/deploy /var/log
  if [[ -f "$V2_ROOT/lib/cert_renew_hook.py" ]]; then
    install -m 0644 "$V2_ROOT/lib/cert_renew_hook.py" "$install_root/cert_renew_hook.py"
  else
    curl -fsSL "https://raw.githubusercontent.com/Landman-Chio/hysteria2-multi-node-manager/main/v2/lib/cert_renew_hook.py" -o "$install_root/cert_renew_hook.py"
    chmod 0644 "$install_root/cert_renew_hook.py"
  fi
  if [[ -f "$V2_ROOT/lib/certificates.py" ]]; then
    install -m 0644 "$V2_ROOT/lib/certificates.py" "$install_root/certificates.py"
  fi
  cat > /etc/letsencrypt/renewal-hooks/pre/40-hy2-manager-backup <<'EOF'
#!/bin/sh
exec /usr/bin/python3 /usr/local/lib/hy2-manager-v2/lib/cert_renew_hook.py --pre
EOF
  chmod 0755 /etc/letsencrypt/renewal-hooks/pre/40-hy2-manager-backup
  cat > /etc/letsencrypt/renewal-hooks/deploy/50-hy2-manager <<'EOF'
#!/bin/sh
exec /usr/bin/python3 /usr/local/lib/hy2-manager-v2/lib/cert_renew_hook.py
EOF
  chmod 0755 /etc/letsencrypt/renewal-hooks/deploy/50-hy2-manager
  if systemctl list-unit-files certbot.timer --no-legend 2>/dev/null | grep -q 'certbot.timer'; then
    systemctl enable --now certbot.timer
    info "已启用 Certbot 官方定时续期器"
  else
    cat > /etc/systemd/system/hy2-certbot-renew.service <<EOF
[Unit]
Description=Renew Let's Encrypt certificates managed by Certbot
[Service]
Type=oneshot
UMask=0077
ExecStart=$certbot_bin renew --quiet
EOF
    cat > /etc/systemd/system/hy2-certbot-renew.timer <<'EOF'
[Unit]
Description=Twice-daily Certbot renewal check
[Timer]
OnCalendar=*-*-* 03,15:00:00
RandomizedDelaySec=1h
Persistent=true
[Install]
WantedBy=timers.target
EOF
    chmod 0644 /etc/systemd/system/hy2-certbot-renew.service /etc/systemd/system/hy2-certbot-renew.timer
    systemctl daemon-reload
    systemctl enable --now hy2-certbot-renew.timer
    info "已启用 HY2 Certbot 定时续期器（每日两次检查）"
  fi
  info "证书续期部署钩子已安装；日志：/var/log/hy2-manager-cert-renew.log"
}

web_install(){
  need_root; ensure_layout
  local user pass pass2 salt hash
  if [[ -s "$STATE_DIR/web.json" ]]; then install_cert_renewal; warn "Web 面板已初始化；如需修改请运行 hy2 web config"; return 0; fi
  read -r -p "设置面板管理员用户名 [admin]: " user; user="${user:-admin}"
  [[ "$user" =~ ^[A-Za-z0-9_.-]{3,32}$ ]] || die "用户名格式无效"
  read -r -s -p "设置管理员密码（至少 12 位）: " pass; echo
  (( ${#pass} >= 12 )) || die "密码至少 12 位"
  read -r -s -p "再次输入密码: " pass2; echo
  [[ "$pass" == "$pass2" ]] || die "两次密码不一致"
  salt="$(openssl rand -hex 16)"
  hash="$(python3 -c 'import hashlib,sys; print(hashlib.pbkdf2_hmac("sha256",sys.argv[1].encode(),bytes.fromhex(sys.argv[2]),310000).hex())' "$pass" "$salt")"
  python3 - "$STATE_DIR/web.json" "$user" "$salt" "$hash" <<'PY'
import json,sys,os
p,u,s,h=sys.argv[1:]
with open(p,"w") as f: json.dump({"username":u,"password_salt":s,"password_hash":h,"host":"127.0.0.1","port":8765,"cert":"","key":""},f)
os.chmod(p,0o600)
PY
  install -d -m 0755 /usr/local/lib/hy2-manager-v2/lib
  [[ -f "$V2_ROOT/lib/web.py" ]] || curl -fsSL "https://raw.githubusercontent.com/Landman-Chio/hysteria2-multi-node-manager/main/v2/lib/web.py" -o "$V2_ROOT/lib/web.py"
  install -m 0644 "$V2_ROOT/lib/web.py" /usr/local/lib/hy2-manager-v2/lib/web.py
  install -m 0644 "$V2_ROOT/lib/certificates.py" /usr/local/lib/hy2-manager-v2/lib/certificates.py
  [[ -f "$V2_ROOT/lib/cert_renew_hook.py" ]] && install -m 0644 "$V2_ROOT/lib/cert_renew_hook.py" /usr/local/lib/hy2-manager-v2/lib/cert_renew_hook.py || true
  install -d -m 0755 /etc/letsencrypt /var/lib/letsencrypt /var/log/letsencrypt
  cat > /etc/systemd/system/hy2-manager-web.service <<'EOF'
[Unit]
Description=HY2 Manager Web Panel
After=network-online.target
Wants=network-online.target
[Service]
Type=simple
User=root
ExecStart=/usr/bin/python3 /usr/local/lib/hy2-manager-v2/lib/web.py --serve
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectHome=true
ProtectSystem=full
ReadWritePaths=/etc/hysteria2-hop /etc/systemd/system /etc/letsencrypt /var/lib/letsencrypt /var/log/letsencrypt /var/log
[Install]
WantedBy=multi-user.target
EOF
  chmod 0644 /etc/systemd/system/hy2-manager-web.service
  systemctl daemon-reload; systemctl enable --now hy2-manager-web.service
  install_cert_renewal
  info "Web 面板已安装并启动，默认仅监听 127.0.0.1:8765"
  echo "SSH 隧道示例：ssh -L 8765:127.0.0.1:8765 root@你的VPS"
  echo "浏览器访问：http://127.0.0.1:8765"
}
web_config(){
  need_root
  [[ -s "$STATE_DIR/web.json" ]] || { web_install; return; }
  local mode host port cert key
  echo "1) 本机安全模式（127.0.0.1）  2) 指定地址/公网模式（必须 HTTPS）"
  read -r -p "选择 [1-2]: " mode
  read -r -p "面板端口 [8765]: " port; port="${port:-8765}"
  [[ "$port" =~ ^[0-9]{1,5}$ ]] && (( port >= 1024 && port <= 65535 )) || die "端口无效"
  cert=""; key=""
  if [[ "$mode" == 1 ]]; then host="127.0.0.1"
  elif [[ "$mode" == 2 ]]; then
    read -r -p "监听 IP（0.0.0.0 表示所有网卡）: " host
    [[ -n "$host" && "$host" != "127.0.0.1" ]] || die "公网模式需填写非回环监听地址"
    read -r -p "TLS 证书 fullchain.pem 路径: " cert
    read -r -p "TLS 私钥 privkey.pem 路径: " key
    [[ -f "$cert" && -f "$key" && "$cert" == /* && "$key" == /* ]] || die "证书或私钥路径无效"
  else die "选项无效"; fi
  python3 - "$STATE_DIR/web.json" "$host" "$port" "$cert" "$key" <<'PY'
import json,sys,os
p,h,port,c,k=sys.argv[1:]
d=json.load(open(p)); d.update(host=h,port=int(port),cert=c,key=k)
with open(p+".tmp","w") as f: json.dump(d,f)
os.chmod(p+".tmp",0o600); os.replace(p+".tmp",p)
PY
  systemctl restart hy2-manager-web.service
  info "面板访问配置已更新；请按需自行配置云安全组/UFW。"
  echo "访问地址：https://你的域名或IP:$port"
}
web_menu(){
  need_root
  case "${1:-}" in
    install) web_install ;;
    config) web_config ;;
    status) systemctl --no-pager --full status hy2-manager-web.service || true ;;
    stop) systemctl disable --now hy2-manager-web.service ;;
    restart) systemctl restart hy2-manager-web.service ;;
    logs) journalctl -u hy2-manager-web.service -n 100 --no-pager ;;
    renewal) install_cert_renewal ;;
    ""|start) if [[ ! -s "$STATE_DIR/web.json" ]]; then web_install; else systemctl enable --now hy2-manager-web.service; info "面板已启动"; fi ;;
    *) echo "用法：hy2 web [install|start|status|restart|stop|logs|config|renewal]" ;;
  esac
}
dispatch(){
  case "${1:-}" in
    web) shift; web_menu "${1:-}" ;;
    status) show_nodes ;;
    restart) systemctl restart hysteria2-hop 2>/dev/null || true; while IFS= read -r id; do [[ -n "$id" && "$id" != main ]] && systemctl restart "$(node_service "$id")"; done < <(list_nodes); info "已发送节点重启命令" ;;
    update) update_core ;;
    "") menu ;;
    *) echo "用法：hy2 [web|status|restart|update]"; menu ;;
  esac
}

dispatch "$@"
