#!/usr/bin/env python3
"""HY2 Manager web panel. Standard-library HTTP server; no third-party web framework."""
import argparse, base64, hashlib, hmac, json, re, subprocess, ssl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

BASE=Path("/etc/hysteria2-hop")
STATE=BASE/".manager-v2"
CONFIG=STATE/"web.json"
NODE_DIR=BASE/"nodes"
OUTBOUND_DIR=STATE/"outbounds"
LIB=Path(__file__).resolve().parent
UNIT="hy2-manager-web.service"

HTML=r'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>HY2 Manager</title><style>
:root{color-scheme:dark;--bg:#0b1220;--panel:#111c2e;--line:#263750;--muted:#91a4bd;--text:#e8eff8;--blue:#3985f7}*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px system-ui}aside{position:fixed;inset:0 auto 0 0;width:225px;background:#0e1929;border-right:1px solid var(--line);padding:25px 16px}.brand{font-size:21px;font-weight:750}.sub,.muted,.hint{color:var(--muted)}.sub{font-size:12px;margin:5px 0 30px}.nav{padding:12px;border-radius:9px;color:#b6c5d8}.nav.active{background:#1a3151;color:white}main{margin-left:225px;padding:30px;max-width:1450px}.top{display:flex;justify-content:space-between;align-items:center;margin-bottom:24px}.top h1{margin:0;font-size:24px}.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-bottom:20px}.card,.panel{background:var(--panel);border:1px solid var(--line);border-radius:13px;padding:18px}.metric{font-size:27px;font-weight:750;margin-top:8px}.panel{margin-bottom:18px}.panel h2{font-size:16px;margin:0 0 14px}button{background:var(--blue);border:0;border-radius:8px;color:white;padding:8px 12px;cursor:pointer;font-weight:600}button.secondary{background:#263750}button.danger{background:#8f3444}table{width:100%;border-collapse:collapse}td,th{text-align:left;padding:12px 9px;border-bottom:1px solid var(--line)}th{color:var(--muted);font-size:12px;font-weight:500}.pill{padding:4px 9px;border-radius:20px;background:#173c34;color:#5ce0b0;font-size:12px}.pill.off{background:#44242d;color:#ff9da7}.actions{display:flex;gap:5px;flex-wrap:wrap}.actions button{font-size:12px;padding:6px 8px}.empty{text-align:center;padding:25px;color:var(--muted)}pre{white-space:pre-wrap;word-break:break-word;background:#08101c;border-radius:8px;padding:14px;max-height:350px;overflow:auto}.hint{font-size:12px;line-height:1.7}@media(max-width:850px){aside{position:static;width:auto;padding:14px}.sub{margin-bottom:8px}main{margin:0;padding:15px}.cards{grid-template-columns:repeat(2,1fr)}}
</style></head><body><aside><div class="brand">◈ HY2 Manager</div><div class="sub">Hysteria 2 · Multi-node control</div><div class="nav active">▦　总览仪表盘</div><div class="nav">◉　节点与服务</div><div class="nav">⇄　出口配置</div><div class="nav">⚙　系统设置</div><div class="hint" style="position:absolute;bottom:20px">独立 Web 管理服务<br>节点服务不会随面板重启</div></aside><main>
<div class="top"><div><h1>控制面板</h1><div class="muted">HY2 Manager 多节点管理</div></div><button class="secondary" onclick="load()">刷新</button></div>
<div class="cards"><div class="card"><div class="muted">节点总数</div><div class="metric" id="total">—</div></div><div class="card"><div class="muted">运行中</div><div class="metric" id="running">—</div></div><div class="card"><div class="muted">已停止</div><div class="metric" id="stopped">—</div></div><div class="card"><div class="muted">出口配置</div><div class="metric" id="outbounds">—</div></div></div>
<section class="panel"><h2>节点管理</h2><div style="overflow:auto"><table><thead><tr><th>节点标识</th><th>服务名称</th><th>监听端口</th><th>运行状态</th><th>操作</th></tr></thead><tbody id="nodes"><tr><td colspan="5" class="empty">正在加载…</td></tr></tbody></table></div></section>
<section class="panel"><h2>服务日志</h2><pre id="logs">选择节点操作中的“日志”查看最近日志。</pre></section><section class="panel"><h2>访问方式</h2><div class="hint" id="access">读取配置中…</div></section></main>
<script>
async function api(path,method,body){let r=await fetch(path,{method:method||'GET',headers:{'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined,cache:'no-store'});let d={};try{d=await r.json()}catch(e){}if(!r.ok)throw Error(d.error||('HTTP '+r.status));return d}
function esc(s){return String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
async function load(){try{let d=await api('/api/overview');document.querySelector('#total').textContent=d.nodes.length;document.querySelector('#running').textContent=d.nodes.filter(x=>x.active).length;document.querySelector('#stopped').textContent=d.nodes.filter(x=>!x.active).length;document.querySelector('#outbounds').textContent=d.outbounds.length;document.querySelector('#nodes').innerHTML=d.nodes.map(n=>'<tr><td><b>'+esc(n.id)+'</b></td><td class="muted">'+esc(n.service)+'</td><td>'+esc(n.listen||'—')+'</td><td><span class="pill '+(n.active?'':'off')+'">'+(n.active?'运行中':'已停止')+'</span></td><td><div class="actions"><button onclick="act(this.dataset.id,\'restart\')" data-id="'+esc(n.id)+'">重启</button><button class="secondary" onclick="act(this.dataset.id,\'start\')" data-id="'+esc(n.id)+'">启动</button><button class="danger" onclick="act(this.dataset.id,\'stop\')" data-id="'+esc(n.id)+'">停止</button><button class="secondary" onclick="logs(this.dataset.id)" data-id="'+esc(n.id)+'">日志</button></div></td></tr>').join('')||'<tr><td colspan="5" class="empty">暂无节点，请先通过 SSH 终端创建节点</td></tr>';document.querySelector('#access').textContent='监听地址：'+d.web.host+':'+d.web.port+'；访问模式：'+(d.web.host==='127.0.0.1'?'本机安全模式':'公网/指定地址模式')+'。通过 SSH 执行 hy2 web config 修改访问设置。'}catch(e){document.querySelector('#nodes').innerHTML='<tr><td colspan="5" class="empty">'+esc(e.message)+'</td></tr>'}}
async function act(id,action){try{await api('/api/node/action','POST',{id:id,action:action});await load()}catch(e){alert(e.message)}}
async function logs(id){try{let d=await api('/api/node/logs?id='+encodeURIComponent(id));document.querySelector('#logs').textContent=d.logs}catch(e){alert(e.message)}}
load();setInterval(load,15000);
</script></body></html>'''

def load_config():
    if not CONFIG.exists(): raise RuntimeError("Web 面板未初始化，请运行 hy2 web install")
    return json.loads(CONFIG.read_text())
def verify_password(password,cfg):
    got=hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(cfg["password_salt"]),310000).hex()
    return hmac.compare_digest(got,cfg["password_hash"])
def node_ids():
    ids=[]
    if (BASE/"config.yaml").is_file(): ids.append("main")
    if NODE_DIR.exists(): ids.extend(p.name for p in NODE_DIR.iterdir() if (p/"config.yaml").is_file())
    return ids
def node_service(node):
    if node=="main": return "hysteria2-hop"
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,31}",node): raise ValueError("此节点 ID 含不支持的 systemd 字符；请先通过终端管理")
    return "hysteria2-hop-"+node
def node_config(node): return BASE/"config.yaml" if node=="main" else NODE_DIR/node/"config.yaml"
def run(args,timeout=15):
    p=subprocess.run(args,capture_output=True,text=True,timeout=timeout)
    return p.returncode,(p.stdout+p.stderr).strip()
class Handler(BaseHTTPRequestHandler):
    server_version="HY2Manager/0.1"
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
    def do_GET(self):
        if self.path=="/health": return self.send_json(200,{"ok":True})
        try:
            if not self.authorized(): return self.auth_head()
            parsed=urlparse(self.path)
            if parsed.path=="/":
                raw=HTML.encode();self.send_response(200);self.send_header("Content-Type","text/html; charset=utf-8");self.send_header("Content-Security-Policy","default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'");self.send_header("X-Frame-Options","DENY");self.send_header("Cache-Control","no-store");self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw);return
            if parsed.path=="/api/overview":
                nodes=[]
                for node in node_ids():
                    service=node_service(node);code,_=run(["systemctl","is-active",service]);code2,listen=run(["python3",str(LIB/"config.py"),"listen",str(node_config(node))])
                    nodes.append({"id":node,"service":service,"active":code==0,"listen":listen if code2==0 else ""})
                outbounds=sorted(p.stem for p in OUTBOUND_DIR.glob("*.yaml")) if OUTBOUND_DIR.exists() else []
                cfg=load_config();return self.send_json(200,{"nodes":nodes,"outbounds":outbounds,"web":{"host":cfg["host"],"port":cfg["port"]}})
            if parsed.path=="/api/node/logs":
                node=parse_qs(parsed.query).get("id",[""])[0]
                if node not in node_ids(): return self.send_json(404,{"error":"节点不存在"})
                _,logs=run(["journalctl","-u",node_service(node),"-n","100","--no-pager"],20);return self.send_json(200,{"logs":logs})
            return self.send_json(404,{"error":"Not found"})
        except Exception as exc: return self.send_json(500,{"error":str(exc)})
    def do_POST(self):
        try:
            if not self.authorized(): return self.auth_head()
            if self.path!="/api/node/action": return self.send_json(404,{"error":"Not found"})
            size=int(self.headers.get("Content-Length","0"))
            if size>4096: return self.send_json(413,{"error":"请求过大"})
            data=json.loads(self.rfile.read(size) or b"{}");node=data.get("id","");action=data.get("action","")
            if node not in node_ids(): return self.send_json(404,{"error":"节点不存在"})
            if action not in ("start","stop","restart"): return self.send_json(400,{"error":"操作无效"})
            code,out=run(["systemctl",action,node_service(node)],30)
            if code: return self.send_json(500,{"error":out or "systemctl 操作失败"})
            return self.send_json(200,{"ok":True})
        except Exception as exc: return self.send_json(500,{"error":str(exc)})
def serve():
    cfg=load_config();httpd=ThreadingHTTPServer((cfg["host"],int(cfg["port"])),Handler)
    if cfg.get("cert") and cfg.get("key"):
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain(cfg["cert"],cfg["key"]);httpd.socket=context.wrap_socket(httpd.socket,server_side=True)
    print("HY2 Manager web listening on %s:%s"%(cfg["host"],cfg["port"]),flush=True);httpd.serve_forever()
def main():
    p=argparse.ArgumentParser();p.add_argument("--serve",action="store_true");a=p.parse_args()
    if a.serve: serve()
if __name__=="__main__": main()
