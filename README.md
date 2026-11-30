# Hysteria 2 Multi-Node Manager

**Current track: v2.1.0 Web Panel Preview**

A standalone Hysteria 2 multi-node manager with a terminal interface and an optional browser dashboard. The legacy v1.5.0 manager remains available as a compatibility tool.

## Quick start

```bash
bash <(curl -fsSL "https://raw.githubusercontent.com/Landman-Chio/hysteria2-multi-node-manager/main/hysteria2_multi_node_manager_v2.sh")
```

Choose menu item **9** to install the `hy2` command. Then:

- `hy2` — terminal manager
- `hy2 web` — install on first run / start the web panel
- `hy2 web status` — panel service status
- `hy2 web logs` — panel logs
- `hy2 web config` — change local/public bind and TLS settings
- `hy2 web restart` / `hy2 web stop` — manage panel service
- `hy2 status` — show node status

## Web panel access

The first-run setup creates an administrator account and stores a PBKDF2 password hash. The panel listens on **127.0.0.1:8765 by default**. Use an SSH tunnel from your computer:

```bash
ssh -L 8765:127.0.0.1:8765 root@YOUR_VPS
```

Then open `http://127.0.0.1:8765` in your local browser.

To bind to a public/interface address, run `hy2 web config`. Public/interface mode requires an existing TLS certificate and private key. Configure your cloud firewall/UFW yourself; the installer deliberately does not open firewall ports. Do not expose the panel over plain HTTP.

## Web preview scope

The first dashboard preview provides node overview, service start/stop/restart, recent node logs, outbound-profile count, HTTP Basic authentication, local-only default binding, and optional HTTPS listener. It is an initial control-panel foundation; node creation/editing, outbound editing, QR/link management, ACL editor, account/session management, and a dedicated login page are not yet included in the web UI. Use the terminal manager for those operations.

The panel is a separate systemd service and does not restart Hysteria nodes when the panel itself restarts. It runs with root privileges because it needs to control systemd services; keep it bound to localhost unless you have configured TLS and understand the exposure.

## Testing and limitations

CI checks cover Bash syntax, Python compilation, and unit tests. A real VPS staging test is still required. This preview does not yet verify external UDP handshakes, SOCKS5 UDP ASSOCIATE, or complete firewall cleanup. Back up existing node configurations before upgrades.

## Documentation

- [v2.0.0 architecture and preview notes](README-v2.0.0.md)
- [Legacy v1.5.0 manager](hysteria2_port_hopping_manager_v1.5.0.sh)
