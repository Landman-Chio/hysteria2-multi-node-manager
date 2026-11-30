#!/usr/bin/env python3
"""HY2 Manager authenticated web control plane."""
import argparse, base64, contextlib, hashlib, hmac, ipaddress, json, os, re, shutil, subprocess, ssl, tempfile, time, shlex, urllib.parse, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs
import sys
_module_dir = str(Path(__file__).resolve().parent)
if _module_dir not in sys.path: sys.path.insert(0, _module_dir)
from certificates import inspect_certificate_pair, issue_acme_certificate, issue_acme_certificate_dns01, validate_acme_inputs
import yaml

BASE=Path("/etc/hysteria2-hop")
STATE=BASE/".manager-v2"
CONFIG=STATE/"web.json"
NODE_DIR=BASE/"nodes"
OUTBOUND_DIR=STATE/"outbounds"
BACKUP_DIR=STATE/"web-backups"
SYSTEMD_DIR=Path("/etc/systemd/system")
LIB=Path(__file__).resolve().parent
HY_BIN=Path("/usr/local/bin/hysteria")

HTML=r'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>HY2 Manager</title><style>
:root{color-scheme:dark;--bg:#0b1220;--panel:#111c2e;--line:#263750;--muted:#91a4bd;--text:#e8eff8;--blue:#3985f7;--green:#22c58b}*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px system-ui,-apple-system,"Segoe UI",sans-serif}aside{position:fixed;inset:0 auto 0 0;width:225px;background:#0e1929;border-right:1px solid var(--line);padding:25px 16px}.brand{font-size:21px;font-weight:750}.sub,.muted,.hint{color:var(--muted)}.sub{font-size:12px;margin:5px 0 30px}.nav{padding:12px;border-radius:9px;color:#b6c5d8}.nav.active{background:#1a3151;color:white}main{margin-left:225px;padding:30px;max-width:1500px}.top{display:flex;justify-content:space-between;align-items:center;margin-bottom:24px}.top h1{margin:0;font-size:24px}.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-bottom:20px}.card,.panel{background:var(--panel);border:1px solid var(--line);border-radius:13px;padding:18px}.metric{font-size:27px;font-weight:750;margin-top:8px}.panel{margin-bottom:18px}.panel h2{font-size:16px;margin:0 0 14px}.forms{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.field{min-width:0}label{display:block;color:var(--muted);font-size:12px;margin:0 0 6px}input,select{width:100%;background:#0b1524;border:1px solid var(--line);color:var(--text);border-radius:8px;padding:10px}button{background:var(--blue);border:0;border-radius:8px;color:white;padding:8px 12px;cursor:pointer;font-weight:600}button.secondary{background:#263750}button.danger{background:#8f3444}button:disabled{opacity:.5}table{width:100%;border-collapse:collapse}td,th{text-align:left;padding:12px 9px;border-bottom:1px solid var(--line)}th{color:var(--muted);font-size:12px;font-weight:500}.pill{padding:4px 9px;border-radius:20px;background:#173c34;color:#5ce0b0;font-size:12px}.pill.off{background:#44242d;color:#ff9da7}.actions{display:flex;gap:5px;flex-wrap:wrap}.actions button{font-size:12px;padding:6px 8px}.empty{text-align:center;padding:25px;color:var(--muted)}pre{white-space:pre-wrap;word-break:break-word;background:#08101c;border-radius:8px;padding:14px;max-height:350px;overflow:auto}.hint{font-size:12px;line-height:1.7}.toolbar{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px}.full{grid-column:1/-1}.notice{padding:10px;border:1px solid var(--line);border-radius:8px;color:var(--muted);margin-bottom:12px}@media(max-width:850px){aside{position:static;width:auto;padding:14px}.sub{margin-bottom:8px}main{margin:0;padding:15px}.cards{grid-template-columns:repeat(2,1fr)}.forms{grid-template-columns:1fr}}
</style></head><body><aside><div class="brand">◈ HY2 Manager</div><div class="sub">Hysteria 2 · Multi-node control</div><div class="nav active">▦　总览仪表盘</div><div class="nav">◉　节点与服务</div><div class="nav">⇄　出口配置</div><div class="nav">⚙　系统设置</div><div class="hint" style="position:absolute;bottom:20px">独立 Web 管理服务<br>节点服务不会随面板重启</div></aside><main>
<div class="top"><div><h1>控制面板</h1><div class="muted">HY2 Manager 多节点管理</div></div><button class="secondary" onclick="load()">刷新</button></div>
<div class="cards"><div class="card"><div class="muted">节点总数</div><div class="metric" id="total">—</div></div><div class="card"><div class="muted">运行中</div><div class="metric" id="running">—</div></div><div class="card"><div class="muted">已停止</div><div class="metric" id="stopped">—</div></div><div class="card"><div class="muted">出口配置</div><div class="metric" id="outbounds">—</div></div></div>
<section class="panel"><h2>节点管理</h2><div class="notice">证书可手动填写路径，或填写 Let’s Encrypt 邮箱自动申请并部署（HTTP-01 需要公网 TCP 80 可达）。节点 ID 支持中文、斜杠、小数点、横杠及下划线；节点配置写入前会进行参数检查。</div>
<form id="nodeForm"><div class="forms">
<div class="field"><label>节点标识</label><input name="id" required maxlength="64" placeholder="例如 香港/节点-01"></div>
<div class="field"><label>域名 / SNI</label><input name="domain" required placeholder="node.example.com"></div>
<div class="field"><label>UDP 端口起始</label><input name="start" type="number" min="1024" max="65534" required value="30000"></div>
<div class="field"><label>UDP 端口结束</label><input name="end" type="number" min="1025" max="65535" required value="30100"></div>
<div class="field"><label>TLS fullchain.pem 路径（手动模式）</label><input name="cert" placeholder="/etc/letsencrypt/live/example/fullchain.pem"></div>
<div class="field"><label>TLS privkey.pem 路径（手动模式）</label><input name="key" placeholder="/etc/letsencrypt/live/example/privkey.pem"></div>
<div class="field"><label>Let’s Encrypt 联系邮箱（自动申请证书时填写）</label><input name="acme_email" type="email" placeholder="admin@example.com"></div>
<div class="field full"><label>Cloudflare API Token（可选；填写后使用 DNS-01，无需开放 TCP 80）</label><input name="cloudflare_api_token" type="password" autocomplete="new-password" placeholder="仅在 DNS-01 模式填写；Token 会安全保存用于续期"></div>
<div class="field"><label>节点认证密码（留空自动生成）</label><input name="auth" placeholder="建议至少 32 位随机密码"></div>
<div class="field"><label>落地出口</label><select name="outbound" id="nodeOutbound"><option value="">Direct（本机出口）</option></select></div>
<div class="field"><label>Salamander 混淆密码（可空）</label><input name="obfs" placeholder="留空关闭"></div>
<div class="field"><label>伪装类型</label><select name="masq"><option value="none">不配置</option><option value="proxy">HTTPS 反向代理</option><option value="file">本地静态页</option><option value="string">自定义文本</option></select></div>
<div class="field full"><label>伪装值（代理 URL / 页面标题 / 返回文本）</label><input name="masq_value" placeholder="https://www.example.com"></div>
<div class="field full"><button type="submit">创建并启动节点</button></div></div></form>
<div style="overflow:auto;margin-top:20px"><table><thead><tr><th>节点标识</th><th>服务</th><th>监听端口</th><th>出口</th><th>状态</th><th>操作</th></tr></thead><tbody id="nodes"><tr><td colspan="6" class="empty">正在加载…</td></tr></tbody></table></div></section>
<section class="panel"><h2>出口配置管理</h2><form id="outForm"><div class="forms">
<div class="field"><label>出口 ID（字母/数字/横杠/下划线）</label><input name="id" required pattern="[A-Za-z0-9_-]{1,32}" placeholder="hk-socks"></div>
<div class="field"><label>出口类型</label><select name="type" id="outType" onchange="showOutFields()"><option value="socks5">SOCKS5 / SOCKS5H</option><option value="http">HTTP / HTTPS</option><option value="direct">Direct</option></select></div>
<div class="field" id="addrField"><label>SOCKS5 地址 host:port 或 [IPv6]:port</label><input name="addr" placeholder="127.0.0.1:1080"></div>
<div class="field" id="urlField" style="display:none"><label>HTTP 代理 URL</label><input name="url" placeholder="http://user:pass@host:port"></div>
<div class="field" id="userField"><label>用户名（可空）</label><input name="username"></div>
<div class="field" id="passField"><label>密码（可空）</label><input name="password" type="password"></div>
<div class="field" id="v4Field" style="display:none"><label>绑定 IPv4（可空）</label><input name="bind_ipv4" placeholder="203.0.113.10"></div>
<div class="field" id="v6Field" style="display:none"><label>绑定 IPv6（可空）</label><input name="bind_ipv6"></div>
<div class="field" id="devField" style="display:none"><label>绑定网卡（可空）</label><input name="bind_device" placeholder="eth0"></div>
<div class="field full"><button type="submit">保存出口配置</button></div></div></form>
<div style="overflow:auto;margin-top:16px"><table><thead><tr><th>出口 ID</th><th>类型</th><th>操作</th></tr></thead><tbody id="outboundsList"></tbody></table></div></section>
<section class="panel"><h2>证书管理</h2><div class="notice">自动续期状态：<span id="renewalStatus">检查中…</span>。证书成功续期后，只会验证并重启引用该证书且当前正在运行的节点。支持对已有节点申请并部署 Let’s Encrypt 证书（HTTP-01/Certbot standalone）。申请时需要公网 TCP 80 可达；系统不会自动停止占用 80 端口的服务。签发成功后自动备份节点配置、更新证书路径并重启对应节点。</div><div class="forms" style="margin-bottom:16px"><div class="field"><label>目标节点</label><select id="acmeNode"></select></div><div class="field"><label>域名（必须与节点 SNI 一致）</label><input id="acmeDomain" placeholder="node.example.com"></div><div class="field"><label>联系邮箱</label><input id="acmeEmail" type="email" placeholder="admin@example.com"></div><div class="field" style="align-self:end"><button type="button" onclick="issueCertificate()">申请证书并部署</button></div></div><div class="notice">Cloudflare DNS-01 不需要开放 TCP 80。域名须由 Cloudflare DNS 托管，Token 仅需目标 Zone 的 Zone:Read 与 DNS:Edit 权限。Token 会以 root-only 文件保存供续期使用，不会回显。</div><div class="forms" style="margin-bottom:16px"><div class="field full"><label>Cloudflare API Token（提交后清空，不会回显）</label><input id="cloudflareToken" type="password" autocomplete="off" placeholder="粘贴 Cloudflare API Token"></div><div class="field full"><button type="button" class="secondary" onclick="issueCertificateDNS01()">使用 DNS-01 申请证书并部署</button></div></div><div class="cards" style="grid-template-columns:repeat(4,1fr)"><div class="card"><div class="muted">有效</div><div class="metric" id="certValid">—</div></div><div class="card"><div class="muted">30 天内到期</div><div class="metric" id="certExpiring">—</div></div><div class="card"><div class="muted">已过期/异常</div><div class="metric" id="certInvalid">—</div></div><div class="card"><div class="muted">未配置</div><div class="metric" id="certMissing">—</div></div></div><div style="overflow:auto"><table><thead><tr><th>节点</th><th>域名</th><th>证书状态</th><th>颁发者</th><th>到期时间</th><th>剩余天数</th><th>证书路径</th></tr></thead><tbody id="certificates"><tr><td colspan="7" class="empty">正在加载…</td></tr></tbody></table></div></section><section class="panel"><h2>服务日志</h2><pre id="logs">选择节点操作中的“日志”查看最近日志。</pre></section><section class="panel"><h2>面板访问</h2><div class="hint" id="access">读取配置中…</div></section></main>
<script>
async function api(path,method,body){let r=await fetch(path,{method:method||'GET',headers:{'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined,cache:'no-store'});let d={};try{d=await r.json()}catch(e){}if(!r.ok)throw Error(d.error||('HTTP '+r.status));return d}
function esc(s){return String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function showOutFields(){let t=document.querySelector('#outType').value;for(let id of ['addrField','userField','passField','urlField','v4Field','v6Field','devField'])document.getElementById(id).style.display='none';if(t==='socks5'){for(let id of ['addrField','userField','passField'])document.getElementById(id).style.display='block'}else if(t==='http'){for(let id of ['urlField'])document.getElementById(id).style.display='block'}else{for(let id of ['v4Field','v6Field','devField'])document.getElementById(id).style.display='block'}}
async function load(){try{let d=await api('/api/overview');let certData=await api('/api/certificates');renderCertificates(certData);let renewal=await api('/api/certificates/renewal');document.querySelector('#renewalStatus').textContent=renewal.timer_active&&renewal.deploy_hook_installed?'已启用（'+renewal.timer+'）':(!renewal.certbot_installed?'未安装 Certbot':!renewal.deploy_hook_installed?'续期钩子未安装':'定时器未运行');document.querySelector('#acmeNode').innerHTML=d.nodes.map(n=>'<option value="'+esc(n.id)+'">'+esc(n.id)+'</option>').join('');document.querySelector('#total').textContent=d.nodes.length;document.querySelector('#running').textContent=d.nodes.filter(x=>x.active).length;document.querySelector('#stopped').textContent=d.nodes.filter(x=>!x.active).length;document.querySelector('#outbounds').textContent=d.outbounds.length;let sel=document.querySelector('#nodeOutbound');sel.innerHTML='<option value="">Direct（本机出口）</option>'+d.outbounds.map(x=>'<option value="'+esc(x.id)+'">'+esc(x.id)+' · '+esc(x.type)+'</option>').join('');document.querySelector('#nodes').innerHTML=d.nodes.map(n=>'<tr><td><b>'+esc(n.id)+'</b></td><td class="muted">'+esc(n.service)+'</td><td>'+esc(n.listen||'—')+'</td><td>'+esc(n.outbound||'Direct')+'</td><td><span class="pill '+(n.active?'':'off')+'">'+(n.active?'运行中':'已停止')+'</span></td><td><div class="actions"><button onclick="act(this.dataset.id,\'restart\')" data-id="'+esc(n.id)+'">重启</button><button class="secondary" onclick="act(this.dataset.id,\'start\')" data-id="'+esc(n.id)+'">启动</button><button class="danger" onclick="act(this.dataset.id,\'stop\')" data-id="'+esc(n.id)+'">停止</button><button class="secondary" onclick="logs(this.dataset.id)" data-id="'+esc(n.id)+'">日志</button><button class="secondary" onclick="assign(this.dataset.id)" data-id="'+esc(n.id)+'">分配出口</button><button class="secondary" onclick="editNode(this.dataset.id)" data-id="'+esc(n.id)+'">编辑</button><button class="danger" onclick="removeNode(this.dataset.id)" data-id="'+esc(n.id)+'">删除</button></div></td></tr>').join('')||'<tr><td colspan="6" class="empty">暂无节点</td></tr>';document.querySelector('#outboundsList').innerHTML=d.outbounds.map(x=>'<tr><td>'+esc(x.id)+'</td><td>'+esc(x.type)+'</td><td><button class="danger" onclick="removeOutbound(this.dataset.id)" data-id="'+esc(x.id)+'">删除</button></td></tr>').join('')||'<tr><td colspan="3" class="empty">暂无出口</td></tr>';document.querySelector('#access').textContent='监听地址：'+d.web.host+':'+d.web.port+'；建议保持 127.0.0.1 并通过 SSH 隧道访问。'}catch(e){document.querySelector('#nodes').innerHTML='<tr><td colspan="6" class="empty">'+esc(e.message)+'</td></tr>'}}
async function issueCertificate(){let node=document.querySelector("#acmeNode").value,domain=document.querySelector("#acmeDomain").value.trim(),email=document.querySelector("#acmeEmail").value.trim();if(!node||!domain||!email){alert("请填写节点、域名和联系邮箱");return}if(!confirm("将使用 Certbot standalone HTTP-01 申请证书。请确认域名已解析到本 VPS，且公网 TCP 80 可达。继续？"))return;try{let d=await api("/api/certificates/issue","POST",{node,domain,email});alert(d.message+"\\n证书："+d.cert);await load()}catch(e){alert(e.message)}}\nasync function issueCertificateDNS01(){let node=document.querySelector("#acmeNode").value,domain=document.querySelector("#acmeDomain").value.trim(),email=document.querySelector("#acmeEmail").value.trim(),cloudflare_api_token=document.querySelector("#cloudflareToken").value;if(!node||!domain||!email||!cloudflare_api_token){alert("请填写节点、域名、邮箱和 Cloudflare API Token");return}if(!confirm("将通过 Cloudflare DNS-01 创建 DNS TXT 验证记录。Token 将以 0600 权限保存在 VPS 供自动续期使用。继续？"))return;try{let d=await api("/api/certificates/issue-dns01","POST",{node,domain,email,cloudflare_api_token});document.querySelector("#cloudflareToken").value="";alert(d.message+"\\n证书："+d.cert);await load()}catch(e){alert(e.message)}}function renderCertificates(d){let c=d.counts||{};document.querySelector('#certValid').textContent=c.valid||0;document.querySelector('#certExpiring').textContent=c.expiring||0;document.querySelector('#certInvalid').textContent=(c.expired||0)+(c.invalid||0)+(c.unknown||0);document.querySelector('#certMissing').textContent=c.missing||0;let labels={valid:'有效',expiring:'即将到期',expired:'已过期',invalid:'验证失败',missing:'未配置',unknown:'无法判断'};document.querySelector('#certificates').innerHTML=(d.certificates||[]).map(x=>'<tr><td><b>'+esc(x.node)+'</b></td><td>'+esc(x.domain||'—')+'</td><td><span class="pill '+(x.status==='valid'?'': 'off')+'">'+esc(labels[x.status]||x.status)+'</span><div class="hint">'+esc(x.message||'')+'</div></td><td>'+esc(x.issuer||'—')+'</td><td>'+esc(x.not_after||'—')+'</td><td>'+esc(x.days_left==null?'—':x.days_left)+'</td><td class="hint">'+esc(x.cert||'—')+'</td></tr>').join('')||'<tr><td colspan="7" class="empty">暂无节点</td></tr>'}
async function act(id,action){try{await api('/api/node/action','POST',{id:id,action:action});await load()}catch(e){alert(e.message)}}
async function logs(id){try{let d=await api('/api/node/logs?id='+encodeURIComponent(id));document.querySelector('#logs').textContent=d.logs}catch(e){alert(e.message)}}
async function editNode(id){let auth=prompt('新的节点认证密码（至少 16 位；留空不变）：','');if(auth===null)return;let obfs=prompt('新的 Salamander 密码；留空不变，输入 NONE 关闭：','');if(obfs===null)return;let cert=prompt('新的 fullchain.pem 路径；留空不变：','');if(cert===null)return;let key=prompt('新的 privkey.pem 路径；留空不变：','');if(key===null)return;try{let d=await api('/api/node/update','POST',{id:id,auth:auth,obfs:obfs,cert:cert,key:key});alert(d.message+(d.share_uri?'\\n分享链接：\\n'+d.share_uri:''));await load()}catch(e){alert(e.message)}}
async function removeNode(id){if(!confirm('确定删除节点 '+id+'？将先备份节点目录，再停止并删除该节点服务。'))return;try{let d=await api('/api/node/delete','POST',{id:id});alert(d.message);await load()}catch(e){alert(e.message)}}
async function assign(id){let choices=Array.from(document.querySelector('#nodeOutbound').options);let val=prompt('输入出口 ID；留空表示 Direct：',choices.length>1?choices[1].value:'');if(val===null)return;try{await api('/api/node/assign','POST',{id:id,outbound:val});await load()}catch(e){alert(e.message)}}
async function removeOutbound(id){if(!confirm('确定删除出口 '+id+'？如果仍有节点引用，系统会拒绝删除。'))return;try{await api('/api/outbound/delete','POST',{id:id});await load()}catch(e){alert(e.message)}}
document.querySelector('#nodeForm').addEventListener('submit',async e=>{e.preventDefault();let b=Object.fromEntries(new FormData(e.target));b.start=Number(b.start);b.end=Number(b.end);if(b.cloudflare_api_token&&!b.acme_email){alert('使用 Cloudflare DNS-01 时必须填写 Let’s Encrypt 联系邮箱');return}if(b.cloudflare_api_token&&!confirm('将通过 Cloudflare DNS-01 申请证书。Token 会以 0600 权限保存在 VPS 供自动续期使用；不需要开放公网 TCP 80。继续？'))return;try{let d=await api('/api/node/create','POST',b);alert(d.message+(d.share_uri?'\\n分享链接：\\n'+d.share_uri:''));e.target.reset();await load()}catch(err){alert(err.message)}finally{e.target.elements.cloudflare_api_token.value=''}});
document.querySelector('#outForm').addEventListener('submit',async e=>{e.preventDefault();let b=Object.fromEntries(new FormData(e.target));try{let d=await api('/api/outbound/create','POST',b);alert(d.message);e.target.reset();showOutFields();await load()}catch(err){alert(err.message)}});
showOutFields();load();setInterval(load,20000);
</script></body></html>'''

def run(args, timeout=20):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)
def load_config():
    if not CONFIG.is_file(): raise RuntimeError("Web 面板未初始化，请运行 hy2 web")
    return json.loads(CONFIG.read_text(encoding="utf-8"))
def verify_password(password,cfg):
    got=hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(cfg["password_salt"]),310000).hex()
    return hmac.compare_digest(got,cfg["password_hash"])
def valid_node_id(value):
    if not isinstance(value,str) or not value or len(value)>64 or value=="main" or value.startswith("/") or value.endswith("/") or "//" in value: return False
    parts=value.split("/")
    return all(p not in ("",".","..") and all(ch.isalnum() or ch in "._-" for ch in p) for p in parts)
def node_slug(value):
    if re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,30}",value): return value
    return "id-"+hashlib.sha256(value.encode()).hexdigest()[:24]
def node_dir(value): return NODE_DIR/node_slug(value)
def node_config(value): return BASE/"config.yaml" if value=="main" else node_dir(value)/"config.yaml"
def node_service(value):
    if value=="main": return "hysteria2-hop"
    if re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,30}",value): return "hysteria2-hop-"+value
    return "hysteria2-hop-n"+hashlib.sha256(value.encode()).hexdigest()[:16]
def node_ids():
    ids=[]
    if (BASE/"config.yaml").is_file(): ids.append("main")
    if NODE_DIR.exists():
        for p in NODE_DIR.iterdir():
            cfg=p/"config.yaml"
            if cfg.is_file():
                meta=p/"node.id"
                ids.append(meta.read_text(encoding="utf-8").strip() if meta.is_file() else p.name)
    return ids
def node_outbound(node):
    try:
        doc=yaml.safe_load(node_config(node).read_text(encoding="utf-8")) or {}
        items=doc.get("outbounds") or []
        return items[0].get("name","Direct") if items else "Direct"
    except Exception: return "unknown"
def backup_dir(path,label):
    BACKUP_DIR.mkdir(parents=True,exist_ok=True,mode=0o700)
    dest=BACKUP_DIR/(label+"-"+time.strftime("%Y%m%d-%H%M%S")+"-"+str(os.getpid()))
    shutil.copytree(path,dest)
    return dest
def service_action(node,action):
    if node not in node_ids(): raise ValueError("节点不存在")
    if action not in ("start","stop","restart"): raise ValueError("操作无效")
    p=run(["systemctl",action,node_service(node)],30)
    if p.returncode: raise RuntimeError(p.stdout+p.stderr or "systemctl 操作失败")
def list_outbounds():
    result=[]
    if OUTBOUND_DIR.exists():
        for f in sorted(OUTBOUND_DIR.glob("*.yaml")):
            try:
                d=yaml.safe_load(f.read_text(encoding="utf-8")) or {}
                result.append({"id":f.stem,"type":d.get("type","unknown")})
            except Exception: result.append({"id":f.stem,"type":"invalid"})
    return result
def certificate_inventory():
    """Collect per-node TLS certificate health without exposing key material."""
    result=[]
    for node in node_ids():
        item={"node":node,"status":"missing","domain":"","cert":"","issuer":"","subject":"",
              "not_before":"","not_after":"","days_left":None,"message":"未配置证书"}
        try:
            doc=yaml.safe_load(node_config(node).read_text(encoding="utf-8")) or {}
            tls=doc.get("tls") or {}
            cert=str(tls.get("cert") or "")
            key=str(tls.get("key") or "")
            item["cert"]=cert
            if not cert or not key:
                result.append(item)
                continue
            if node=="main":
                domain=str(tls.get("sni") or tls.get("server_name") or doc.get("server_name") or "")
            else:
                domain=str(node_metadata(node).get("domain") or "")
            item["domain"]=domain
            if not domain:
                item.update(status="unknown",message="缺少节点域名，无法验证证书")
                result.append(item)
                continue
            meta=inspect_certificate_pair(cert,key,domain)
            status="expiring" if meta["days_left"]<=30 else "valid"
            item.update(meta)
            item["status"]=status
            item["message"]="即将到期" if status=="expiring" else "有效"
        except Exception as exc:
            message=str(exc)
            status="expired" if "已过期" in message else "invalid"
            item.update(status=status,message=message)
        result.append(item)
    return result



def certificate_renewal_status():
    certbot=shutil.which("certbot")
    hook=Path("/etc/letsencrypt/renewal-hooks/deploy/50-hy2-manager")
    timer=run(["systemctl","is-active","certbot.timer"])
    timer_name="certbot.timer"
    if timer.returncode:
        fallback=run(["systemctl","is-active","hy2-certbot-renew.timer"])
        if fallback.returncode==0:
            timer=fallback;timer_name="hy2-certbot-renew.timer"
    return {"certbot_installed":bool(certbot),"certbot_path":certbot or "",
            "deploy_hook_installed":hook.is_file(),"timer_active":timer.returncode==0,
            "timer":timer_name if timer.returncode==0 else "",
            "log":"/var/log/hy2-manager-cert-renew.log"}


def valid_outbound_id(value):
    return isinstance(value,str) and re.fullmatch(r"[A-Za-z0-9_-]{1,32}",value) is not None

def make_outbound(data):
    oid=data.get("id","")
    if not valid_outbound_id(oid): raise ValueError("出口 ID 仅允许 1-32 位字母、数字、下划线、横杠")
    kind=data.get("type")
    args=[str(LIB/"config.py"),"outbound-write",oid]
    if kind=="socks5":
        addr=data.get("addr","").strip()
        if not re.fullmatch(r"(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:]+\]):[0-9]{1,5}",addr): raise ValueError("SOCKS5 地址格式无效")
        port=int(addr.rsplit(":",1)[1])
        if not 1<=port<=65535: raise ValueError("SOCKS5 端口无效")
        args += ["socks5",addr,data.get("username",""),data.get("password","")]
    elif kind=="http":
        url=data.get("url","").strip()
        if not re.fullmatch(r"https?://[^\s]+",url): raise ValueError("HTTP 代理 URL 必须以 http:// 或 https:// 开头")
        args += ["http",url]
    elif kind=="direct":
        v4=data.get("bind_ipv4","").strip();v6=data.get("bind_ipv6","").strip();dev=data.get("bind_device","").strip()
        if not (v4 or v6 or dev): raise ValueError("Direct 至少填写一个绑定 IP 或网卡")
        if dev and (v4 or v6): raise ValueError("绑定网卡不能与绑定 IP 同时使用")
        if v4 and ipaddress.ip_address(v4).version!=4: raise ValueError("IPv4 地址无效")
        if v6 and ipaddress.ip_address(v6).version!=6: raise ValueError("IPv6 地址无效")
        if dev and not re.fullmatch(r"[A-Za-z0-9_.:-]{1,32}",dev): raise ValueError("网卡名称无效")
        args += ["direct",v4,v6,dev]
    else: raise ValueError("出口类型无效")
    p=run(["python3"]+args)
    if p.returncode: raise ValueError(p.stderr.strip() or "出口配置生成失败")
    return p.stdout
def node_metadata(node):
    folder=node_dir(node)
    meta=folder/"node.json"
    if meta.is_file(): return json.loads(meta.read_text(encoding="utf-8"))
    env=folder/"node.env"
    values={}
    if env.is_file():
        for line in env.read_text(encoding="utf-8").splitlines():
            m=re.match(r"^(DOMAIN|PORT_RANGE)=(.*)$",line)
            if m:
                try: values[m.group(1)]=shlex.split(m.group(2))[0]
                except Exception: values[m.group(1)] = m.group(2).strip("'").strip('\"')
    port=values.get("PORT_RANGE","")
    m=re.fullmatch(r"(\d+)-(\d+)",port)
    if not values.get("DOMAIN") or not m: raise ValueError("该旧节点缺少可编辑元数据；请先在终端管理中重新保存节点信息")
    return {"domain":values["DOMAIN"],"start":int(m.group(1)),"end":int(m.group(2))}
def write_node_metadata(folder,nid,domain,start,end):
    meta={"id":nid,"domain":domain,"start":int(start),"end":int(end)}
    p=folder/"node.json";p.write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding="utf-8");os.chmod(p,0o600)
    return meta
def sync_client_assets(node,meta,doc):
    folder=node_dir(node);auth=doc.get("auth",{}).get("password","")
    domain=meta["domain"];start=int(meta["start"]);end=int(meta["end"])
    obfs=doc.get("obfs",{}).get("salamander",{}).get("password","")
    query="&obfs=salamander&obfs-password="+urllib.parse.quote(obfs,safe="") if obfs else ""
    fragment=urllib.parse.quote(node,safe="")
    uri="hysteria2://"+urllib.parse.quote(auth,safe="")+"@"+domain+":"+str(start)+"/?mport="+str(start)+"-"+str(end)+"&sni="+urllib.parse.quote(domain,safe="")+"&insecure=0"+query+"#"+fragment
    sr="hysteria2://"+urllib.parse.quote(auth,safe="")+"@"+domain+":"+str(start)+"-"+str(end)+"/?sni="+urllib.parse.quote(domain,safe="")+"&insecure=0"+query+"#"+fragment
    links=folder/"links";links.mkdir(mode=0o700,exist_ok=True)
    for name,value in (("v2rayng.txt",uri),("v2rayn.txt",uri),("shadowrocket.txt",sr)):
        p=links/name;p.write_text(value+"\n",encoding="utf-8");os.chmod(p,0o600)
    client={"server":domain+":"+str(start)+"-"+str(end),"auth":auth,"tls":{"sni":domain,"insecure":False},"transport":{"udp":{"hopInterval":"30s"}},"socks5":{"listen":"127.0.0.1:1080"}}
    if obfs: client["obfs"]={"type":"salamander","salamander":{"password":obfs}}
    cp=folder/"client.yaml";cp.write_text(yaml.safe_dump(client,allow_unicode=True,sort_keys=False),encoding="utf-8");os.chmod(cp,0o600)
    qr=folder/"qr";qr.mkdir(mode=0o700,exist_ok=True)
    if shutil.which("qrencode"):
        for name,value in (("v2rayng.png",uri),("v2rayn.png",uri),("shadowrocket.png",sr)):
            run(["qrencode","-o",str(qr/name),"-s","8","-m","2",value],10)
            if (qr/name).is_file(): os.chmod(qr/name,0o600)
    return uri
def _update_node_unlocked(data):
    node=data.get("id","")
    if node=="main" or node not in node_ids(): raise ValueError("只能编辑已创建的附加节点")
    folder=node_dir(node);meta=node_metadata(node);cfg=node_config(node)
    dest=backup_dir(folder,"web-edit-"+node_slug(node))
    doc=yaml.safe_load(cfg.read_text(encoding="utf-8")) or {}
    cert=data.get("cert","").strip();key=data.get("key","").strip()
    if cert or key:
        cert=cert or doc.get("tls",{}).get("cert","");key=key or doc.get("tls",{}).get("key","")
        inspect_certificate_pair(cert,key,meta["domain"])
        doc.setdefault("tls",{}).update(cert=cert,key=key)
    auth=data.get("auth","").strip()
    if auth:
        if len(auth)<16 or len(auth)>256: raise ValueError("认证密码长度必须为 16-256 位")
        doc.setdefault("auth",{}).update(type="password",password=auth)
    if "obfs" in data and data.get("obfs","").strip():
        obfs=data["obfs"].strip()
        if obfs.upper()=="NONE": doc.pop("obfs",None)
        elif len(obfs)>=8: doc["obfs"]={"type":"salamander","salamander":{"password":obfs}}
        else: raise ValueError("Salamander 密码至少 8 位，或输入 NONE 关闭")
    tmp=cfg.with_suffix(".yaml.tmp")
    tmp.write_text(yaml.safe_dump(doc,allow_unicode=True,sort_keys=False),encoding="utf-8");os.chmod(tmp,0o600);os.replace(tmp,cfg)
    try:
        service_action(node,"restart")
        p=run(["systemctl","is-active",node_service(node)])
        if p.returncode: raise RuntimeError("修改后节点未正常运行")
        uri=sync_client_assets(node,meta,doc)
    except Exception:
        shutil.copy2(dest/"config.yaml",cfg)
        for rel in ("client.yaml","links","qr"):
            current=folder/rel;previous=dest/rel
            if current.is_dir(): shutil.rmtree(current)
            elif current.exists(): current.unlink()
            if previous.is_dir(): shutil.copytree(previous,current)
            elif previous.is_file(): shutil.copy2(previous,current)
        run(["systemctl","restart",node_service(node)],30)
        raise
    return {"message":"节点参数已更新；客户端配置和分享链接已重新生成。旧配置备份："+str(dest),"share_uri":uri}

_NODE_LIFECYCLE_THREAD_LOCK = threading.RLock()


@contextlib.contextmanager
def node_lifecycle_lock():
    """Serialize node lifecycle mutations across threads and processes."""
    # Windows can briefly deny a second thread opening a just-created lock file.
    # Serialize local threads before opening it; the OS lock still coordinates processes.
    with _NODE_LIFECYCLE_THREAD_LOCK:
        STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock_path = STATE / "node-create.lock"
        lock_path.touch(exist_ok=True)
        with lock_path.open("r+b") as lock_file:
            if os.name == "nt":
                import msvcrt
                if lock_file.seek(0, os.SEEK_END) == 0:
                    lock_file.write(bytes(1))
                    lock_file.flush()
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    yield
                finally:
                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _create_node_unlocked(data):
    nid=data.get("id","").strip()
    if not valid_node_id(nid): raise ValueError("节点 ID 无效；支持中文、斜杠、小数点、横杠和下划线，不能含空路径段")
    dest=node_dir(nid)
    if dest.exists() or nid in node_ids(): raise ValueError("节点 ID 已存在")
    domain=data.get("domain","").strip()
    acme_email=data.get("acme_email","").strip()
    cloudflare_api_token=data.get("cloudflare_api_token","")
    if acme_email:
        domain,acme_email=validate_acme_inputs(domain,acme_email)
    elif cloudflare_api_token:
        raise ValueError("使用 Cloudflare DNS-01 时必须填写 Let’s Encrypt 联系邮箱")
    elif not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,}",domain):
        raise ValueError("域名格式无效")
    if cloudflare_api_token and not acme_email:
        raise ValueError("Cloudflare DNS-01 需要 Let’s Encrypt 联系邮箱")
    if not HY_BIN.is_file():
        raise ValueError("未找到 Hysteria 核心，请先通过终端安装核心")
    start=int(data.get("start",0));end=int(data.get("end",0))
    if not (1024<=start<end<=65535): raise ValueError("端口范围无效")
    for existing in node_ids():
        try:
            listen=(yaml.safe_load(node_config(existing).read_text(encoding="utf-8")) or {}).get("listen","")
            m=re.search(r"(\d+)-(\d+)",str(listen))
            if m and not (end<int(m.group(1)) or start>int(m.group(2))): raise ValueError("端口范围与节点 "+existing+" 冲突")
        except ValueError: raise
        except Exception: pass
    cert_value=data.get("cert","").strip();key_value=data.get("key","").strip()
    if acme_email:
        if cert_value or key_value: raise ValueError("自动申请模式请清空手动证书和私钥路径")
    else:
        if not cert_value or not key_value: raise ValueError("请填写证书/私钥路径，或提供 Let’s Encrypt 联系邮箱自动申请")
        cert=Path(cert_value);key=Path(key_value)
        if not cert.is_absolute() or not key.is_absolute(): raise ValueError("证书和私钥必须使用绝对路径")
        inspect_certificate_pair(cert_value,key_value,domain)
    outbound_id=data.get("outbound","")
    if outbound_id and not valid_outbound_id(outbound_id): raise ValueError("出口 ID 无效")
    if outbound_id and not (OUTBOUND_DIR/(outbound_id+".yaml")).is_file(): raise ValueError("指定的出口配置不存在")
    auth=data.get("auth","").strip() or __import__("secrets").token_urlsafe(36)
    if len(auth)<16 or len(auth)>256: raise ValueError("认证密码长度必须为 16-256 位")
    obfs=data.get("obfs","").strip()
    if obfs and len(obfs)<8: raise ValueError("Salamander 密码至少 8 位")
    masq=data.get("masq","none");value=data.get("masq_value","")
    if masq=="proxy" and not re.match(r"^https://[^\s]+$",value): raise ValueError("反向代理伪装必须使用 HTTPS URL")
    if masq not in ("none","proxy","file","string"): raise ValueError("伪装类型无效")
    if acme_email:
        if cloudflare_api_token:
            issued=issue_acme_certificate_dns01(domain,acme_email,cloudflare_api_token)
        else:
            issued=issue_acme_certificate(domain,acme_email)
        cert_value,key_value=issued["cert"],issued["key"]
    cert=Path(cert_value);key=Path(key_value)
    dest.mkdir(mode=0o700,parents=True)
    try:
        profile=OUTBOUND_DIR/(outbound_id+".yaml") if outbound_id else None
        if profile is None:
            q=run(["python3",str(LIB/"config.py"),"outbound-write","default","direct","","",""])
            if q.returncode: raise RuntimeError(q.stderr)
            tmp=dest/"outbound.yaml";tmp.write_text(q.stdout,encoding="utf-8");profile=tmp
        mode={"none":"none","proxy":"proxy","file":"file","string":"string"}[masq]
        p=run(["python3",str(LIB/"node.py"),str(dest/"config.yaml"),domain,str(start),str(end),str(cert),str(key),auth,str(profile),obfs,mode,value,str(dest/"www")])
        if p.returncode: raise RuntimeError(p.stderr.strip() or "节点配置生成失败")
        (dest/"node.id").write_text(nid,encoding="utf-8")
        (dest/"node.env").write_text("NODE_ID="+nid+"\nDOMAIN="+domain+"\nPORT_RANGE="+str(start)+"-"+str(end)+"\n",encoding="utf-8")
        os.chmod(dest/"node.id",0o600);os.chmod(dest/"node.env",0o600)
        meta=write_node_metadata(dest,nid,domain,start,end)
        svc=node_service(nid);unit=SYSTEMD_DIR/(svc+".service")
        unit.write_text("[Unit]\nDescription=Hysteria 2 Managed Node ("+nid.replace("\n","")+")\nWants=network-online.target\nAfter=network-online.target\n[Service]\nType=simple\nUser=root\nExecStart="+str(HY_BIN)+" server -c "+str(dest/"config.yaml")+"\nRestart=on-failure\nRestartSec=3\nLimitNOFILE=1048576\nNoNewPrivileges=true\n[Install]\nWantedBy=multi-user.target\n",encoding="utf-8")
        os.chmod(unit,0o644)
        p=run(["systemctl","daemon-reload"])
        if p.returncode: raise RuntimeError(p.stderr)
        p=run(["systemctl","enable","--now",svc],35)
        if p.returncode: raise RuntimeError(p.stderr.strip() or "节点启动失败")
        time.sleep(1)
        p=run(["systemctl","is-active",svc])
        if p.returncode: raise RuntimeError("节点服务未进入 active 状态")
        share_uri=sync_client_assets(nid,meta,yaml.safe_load((dest/"config.yaml").read_text(encoding="utf-8")) or {})
        return {"id":nid,"service":svc,"message":"节点已创建并启动。请确认云安全组放行 UDP "+str(start)+"-"+str(end)+"。分享链接已保存到 "+str(dest/"links"),"share_uri":share_uri}
    except Exception:
        try: run(["systemctl","disable","--now",node_service(nid)],15)
        except Exception: pass
        try: (Path("/etc/systemd/system")/(node_service(nid)+".service")).unlink()
        except FileNotFoundError: pass
        shutil.rmtree(dest,ignore_errors=True)
        run(["systemctl","daemon-reload"])
        raise
def create_node(data):
    with node_lifecycle_lock():
        return _create_node_unlocked(data)


def _assign_outbound_unlocked(node,oid):
    if node not in node_ids(): raise ValueError("节点不存在")
    if oid and not valid_outbound_id(oid): raise ValueError("出口 ID 无效")
    if oid and not (OUTBOUND_DIR/(oid+".yaml")).is_file(): raise ValueError("出口配置不存在")
    cfg=node_config(node)
    BACKUP_DIR.mkdir(parents=True,exist_ok=True,mode=0o700)
    backup=BACKUP_DIR/("web-edit-"+node_slug(node)+"-"+time.strftime("%Y%m%d-%H%M%S")+"-"+str(os.getpid()))
    backup.mkdir(mode=0o700)
    shutil.copy2(cfg,backup/"config.yaml")
    backup=backup/"config.yaml"
    try:
        if oid:
            p=run(["python3",str(LIB/"config.py"),"apply-outbound",str(cfg),str(OUTBOUND_DIR/(oid+".yaml"))])
        else:
            p=run(["python3",str(LIB/"config.py"),"apply-direct",str(cfg)])
        if p.returncode: raise RuntimeError(p.stderr.strip() or "配置写入失败")
        service_action(node,"restart")
        p=run(["systemctl","is-active",node_service(node)])
        if p.returncode: raise RuntimeError("节点重启后未正常运行")
    except Exception:
        shutil.copy2(backup,cfg)
        run(["systemctl","restart",node_service(node)],30)
        raise
def _delete_node_unlocked(node):
    if node=="main": raise ValueError("主节点不能通过网页删除")
    if node not in node_ids(): raise ValueError("节点不存在")
    folder=node_dir(node)
    dest=backup_dir(folder,"web-node-"+node_slug(node))
    svc=node_service(node)
    p=run(["systemctl","disable","--now",svc],30)
    if p.returncode and "not loaded" not in (p.stderr+p.stdout).lower(): raise RuntimeError(p.stderr.strip() or "停止节点失败；备份保留在 "+str(dest))
    unit=SYSTEMD_DIR/(svc+".service")
    if unit.exists(): unit.unlink()
    shutil.rmtree(folder)
    run(["systemctl","daemon-reload"])
    return "节点已删除，删除前备份："+str(dest)+"。请手动检查 UFW 和云安全组规则。"

def update_node(data):
    with node_lifecycle_lock():
        return _update_node_unlocked(data)


def assign_outbound(node, oid):
    with node_lifecycle_lock():
        return _assign_outbound_unlocked(node, oid)


def delete_node(node):
    with node_lifecycle_lock():
        return _delete_node_unlocked(node)



def create_and_deploy_certificate(node, domain, email):
    """Issue a certificate and atomically attach it to one existing node."""
    with node_lifecycle_lock():
        if node not in node_ids():
            raise ValueError("节点不存在")
        domain, email = validate_acme_inputs(domain, email)
        cfg_path = node_config(node)
        original = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        tls = original.get("tls") or {}
        configured_domain = (tls.get("sni") or tls.get("server_name") or
                             (node_metadata(node).get("domain") if node != "main" else
                              original.get("server_name")) or "")
        if not configured_domain:
            raise ValueError("无法从该节点配置读取域名/SNI；请先补全节点域名后再申请证书")
        if str(configured_domain).lower().rstrip(".") != domain:
            raise ValueError("申请域名与节点当前 SNI/域名不一致；请先修改节点域名，避免证书和客户端配置不匹配")
        issued = issue_acme_certificate(domain, email)
        backup_dir = BACKUP_DIR / ("acme-" + node_slug(node) + "-" +
                                   time.strftime("%Y%m%d-%H%M%S") + "-" + str(os.getpid()))
        backup_dir.mkdir(parents=True, exist_ok=False, mode=0o700)
        backup = backup_dir / "config.yaml"
        shutil.copy2(cfg_path, backup)
        updated = dict(original)
        updated_tls = dict(tls)
        updated_tls.update(cert=issued["cert"], key=issued["key"])
        updated["tls"] = updated_tls
        fd, temp_path = tempfile.mkstemp(prefix=".config-acme-", dir=str(cfg_path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                yaml.safe_dump(updated, stream, allow_unicode=True, sort_keys=False)
            os.chmod(temp_path, 0o600)
            os.replace(temp_path, cfg_path)
            service = node_service(node)
            result = run(["systemctl", "restart", service], 30)
            if result.returncode:
                raise RuntimeError(result.stderr.strip() or "节点重启失败")
            active = run(["systemctl", "is-active", service])
            if active.returncode:
                raise RuntimeError("节点重启后未进入 active 状态")
        except Exception:
            try:
                if os.path.exists(temp_path):
                    os.unlink(temp_path)
                shutil.copy2(backup, cfg_path)
                run(["systemctl", "restart", node_service(node)], 30)
            except Exception:
                pass
            raise
        return {"node": node, "domain": domain, "cert": issued["cert"],
                "message": "证书申请成功，已部署到节点并完成重启；旧配置备份：" + str(backup)}


def create_and_deploy_certificate_dns01(node, domain, email, api_token):
    """Issue Cloudflare DNS-01 and atomically attach the certificate to one node."""
    with node_lifecycle_lock():
        if node not in node_ids():
            raise ValueError("节点不存在")
        domain, email = validate_acme_inputs(domain, email)
        cfg_path = node_config(node)
        original = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        tls = original.get("tls") or {}
        configured_domain = (tls.get("sni") or tls.get("server_name") or
                             (node_metadata(node).get("domain") if node != "main" else
                              original.get("server_name")) or "")
        if not configured_domain:
            raise ValueError("无法从该节点配置读取域名/SNI；请先补全节点域名后再申请证书")
        if str(configured_domain).lower().rstrip(".") != domain:
            raise ValueError("申请域名与节点当前 SNI/域名不一致")
        issued = issue_acme_certificate_dns01(domain, email, api_token)
        backup_dir = BACKUP_DIR / ("acme-dns01-" + node_slug(node) + "-" +
                                   time.strftime("%Y%m%d-%H%M%S") + "-" + str(os.getpid()))
        backup_dir.mkdir(parents=True, exist_ok=False, mode=0o700)
        backup = backup_dir / "config.yaml"
        shutil.copy2(cfg_path, backup)
        updated = dict(original)
        updated_tls = dict(tls)
        updated_tls.update(cert=issued["cert"], key=issued["key"])
        updated["tls"] = updated_tls
        fd, temp_path = tempfile.mkstemp(prefix=".config-acme-dns01-", dir=str(cfg_path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                yaml.safe_dump(updated, stream, allow_unicode=True, sort_keys=False)
            os.chmod(temp_path, 0o600)
            os.replace(temp_path, cfg_path)
            service = node_service(node)
            result = run(["systemctl", "restart", service], 30)
            if result.returncode:
                raise RuntimeError(result.stderr.strip() or "节点重启失败")
            if run(["systemctl", "is-active", service]).returncode:
                raise RuntimeError("节点重启后未进入 active 状态")
        except Exception:
            try:
                if os.path.exists(temp_path):
                    os.unlink(temp_path)
                shutil.copy2(backup, cfg_path)
                run(["systemctl", "restart", node_service(node)], 30)
            except Exception:
                pass
            raise
        return {"node": node, "domain": domain, "cert": issued["cert"],
                "message": "DNS-01 证书申请成功，已部署到节点并完成重启；旧配置已备份"}


class Handler(BaseHTTPRequestHandler):
    server_version="HY2Manager/0.2"
    def log_message(self,fmt,*args): print("%s - %s"%(self.client_address[0],fmt%args),flush=True)
    def send_json(self,code,value):
        raw=json.dumps(value,ensure_ascii=False).encode()
        self.send_response(code);self.send_header("Content-Type","application/json; charset=utf-8");self.send_header("Cache-Control","no-store");self.send_header("X-Content-Type-Options","nosniff");self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
    def authorized(self):
        cfg=load_config();header=self.headers.get("Authorization","")
        if not header.startswith("Basic "): return False
        try: user,password=base64.b64decode(header[6:],validate=True).decode().split(":",1)
        except Exception: return False
        return hmac.compare_digest(user,cfg["username"]) and verify_password(password,cfg)
    def auth_head(self):
        self.send_response(401);self.send_header("WWW-Authenticate",'Basic realm="HY2 Manager", charset="UTF-8"');self.send_header("Content-Length","0");self.end_headers()
    def body(self):
        size=int(self.headers.get("Content-Length","0"))
        if size<1 or size>16384: raise ValueError("请求体大小无效")
        value=json.loads(self.rfile.read(size))
        if not isinstance(value,dict): raise ValueError("请求格式必须是 JSON 对象")
        return value
    def do_GET(self):
        if self.path=="/health": return self.send_json(200,{"ok":True})
        try:
            if not self.authorized(): return self.auth_head()
            parsed=urlparse(self.path)
            if parsed.path=="/":
                raw=HTML.encode();self.send_response(200);self.send_header("Content-Type","text/html; charset=utf-8");self.send_header("Content-Security-Policy","default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'");self.send_header("X-Frame-Options","DENY");self.send_header("Cache-Control","no-store");self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw);return
            if parsed.path=="/api/certificates/renewal":
                return self.send_json(200,certificate_renewal_status())
            if parsed.path=="/api/certificates":
                certificates=certificate_inventory()
                counts={key:sum(1 for item in certificates if item["status"]==key)
                        for key in ("valid","expiring","expired","invalid","missing","unknown")}
                return self.send_json(200,{"certificates":certificates,"counts":counts})
            if parsed.path=="/api/overview":
                nodes=[]
                for node in node_ids():
                    service=node_service(node);active=run(["systemctl","is-active",service]).returncode==0
                    p=run(["python3",str(LIB/"config.py"),"listen",str(node_config(node))])
                    nodes.append({"id":node,"service":service,"active":active,"listen":p.stdout.strip() if p.returncode==0 else "","outbound":node_outbound(node)})
                cfg=load_config()
                return self.send_json(200,{"nodes":nodes,"outbounds":list_outbounds(),"web":{"host":cfg["host"],"port":cfg["port"]}})
            if parsed.path=="/api/node/logs":
                node=parse_qs(parsed.query).get("id",[""])[0]
                if node not in node_ids(): return self.send_json(404,{"error":"节点不存在"})
                p=run(["journalctl","-u",node_service(node),"-n","100","--no-pager"],20)
                return self.send_json(200,{"logs":p.stdout+p.stderr})
            return self.send_json(404,{"error":"Not found"})
        except Exception as exc: return self.send_json(400,{"error":str(exc)})
    def do_POST(self):
        try:
            if not self.authorized(): return self.auth_head()
            origin=self.headers.get("Origin")
            if origin:
                host=self.headers.get("Host","")
                if urlparse(origin).netloc!=host: return self.send_json(403,{"error":"跨站请求已拒绝"})
            data=self.body();path=urlparse(self.path).path
            if path=="/api/certificates/issue":
                return self.send_json(200,create_and_deploy_certificate(data.get("node",""),data.get("domain",""),data.get("email","")))
            if path=="/api/certificates/issue-dns01":
                return self.send_json(200,create_and_deploy_certificate_dns01(
                    data.get("node",""), data.get("domain",""), data.get("email",""), data.get("cloudflare_api_token","")))
            if path=="/api/node/action":
                service_action(data.get("id",""),data.get("action",""))
                return self.send_json(200,{"ok":True})
            if path=="/api/node/create":
                return self.send_json(201,create_node(data))
            if path=="/api/node/delete":
                return self.send_json(200,{"message":delete_node(data.get("id",""))})
            if path=="/api/node/update":
                return self.send_json(200,update_node(data))
            if path=="/api/node/assign":
                assign_outbound(data.get("id",""),data.get("outbound","").strip())
                return self.send_json(200,{"ok":True})
            if path=="/api/outbound/create":
                content=make_outbound(data);OUTBOUND_DIR.mkdir(parents=True,exist_ok=True,mode=0o700)
                target=OUTBOUND_DIR/(data["id"]+".yaml")
                if target.exists(): return self.send_json(409,{"error":"出口 ID 已存在"})
                fd,tmp=tempfile.mkstemp(prefix="outbound-",dir=OUTBOUND_DIR)
                with os.fdopen(fd,"w",encoding="utf-8") as f: f.write(content)
                os.chmod(tmp,0o600);os.replace(tmp,target)
                return self.send_json(201,{"message":"出口配置已保存"})
            if path=="/api/outbound/delete":
                oid=data.get("id","")
                if not valid_outbound_id(oid): return self.send_json(400,{"error":"出口 ID 无效"})
                for node in node_ids():
                    if any(x.get("name")==oid for x in ((yaml.safe_load(node_config(node).read_text(encoding="utf-8")) or {}).get("outbounds") or []) if isinstance(x,dict)):
                        return self.send_json(409,{"error":"出口仍被节点 "+node+" 引用，请先为该节点分配其他出口"})
                target=OUTBOUND_DIR/(oid+".yaml")
                if not target.is_file(): return self.send_json(404,{"error":"出口不存在"})
                target.unlink()
                return self.send_json(200,{"ok":True})
            return self.send_json(404,{"error":"Not found"})
        except Exception as exc: return self.send_json(400,{"error":str(exc)})
def serve():
    cfg=load_config();httpd=ThreadingHTTPServer((cfg["host"],int(cfg["port"])),Handler)
    if cfg.get("cert") and cfg.get("key"):
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain(cfg["cert"],cfg["key"]);httpd.socket=context.wrap_socket(httpd.socket,server_side=True)
    print("HY2 Manager web listening on %s:%s"%(cfg["host"],cfg["port"]),flush=True);httpd.serve_forever()
def main():
    p=argparse.ArgumentParser();p.add_argument("--serve",action="store_true");a=p.parse_args()
    if a.serve: serve()
if __name__=="__main__": main()
