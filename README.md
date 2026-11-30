# Hysteria 2 Port-Hopping Manager

**Version: v1.4.4
**Platform:** Ubuntu 22.04 / 24.04 (Debian-based systems may work)

A Bash-based interactive manager for deploying and maintaining a standalone Hysteria 2 port-hopping server. It is designed to coexist with S-UI/Xray and does not intentionally modify their configuration.

## Features

- Install or reconfigure a Hysteria 2 server.
- Configure UDP port hopping (default range: `20000-50000`).
- Use an existing TLS certificate or request one with Let's Encrypt HTTP-01.
- Optional Salamander obfuscation.
- Configure masquerade responses.
- Select direct, SOCKS5/SOCKS5H, or HTTP/HTTPS outbound proxy.
- Generate client configuration, share links, and QR codes for v2rayNG, v2rayN, and Shadowrocket.
- View service status and logs, restart the service, update the Hysteria binary, and back up configuration.
- Change outbound proxy settings without rebuilding the node.
- Uninstall the service while retaining configuration, or perform a confirmed full cleanup.

## Quick start

The repository is public. On a new Ubuntu VPS, run the following as root:

```bash
bash <(curl -fsSL "https://raw.githubusercontent.com/Landman-Chio/hysteria2-port-hopping-manager-/main/hysteria2_port_hopping_manager.sh")
```

The process-substitution launcher is supported. On first launch, the script installs a persistent copy at `/usr/local/sbin/hy2-manager` and creates `/usr/local/bin/hy2`. If you prefer a conventional local file:

```bash
curl -fL "https://raw.githubusercontent.com/Landman-Chio/hysteria2-port-hopping-manager-/main/hysteria2_port_hopping_manager.sh" -o /root/hysteria2_port_hopping_manager.sh
chmod +x /root/hysteria2_port_hopping_manager.sh
bash /root/hysteria2_port_hopping_manager.sh
```

After installation, run `hy2` to open the manager. Menu item **12** checks GitHub for the latest manager version, validates the downloaded script with `bash -n`, backs up the current manager, and updates it. A manager update does not rebuild the Hysteria service configuration or node.

Versioned release file: [hysteria2_port_hopping_manager_v1.5.0.sh](hysteria2_port_hopping_manager_v1.5.0.sh)


## v1.4.4 additions

- Certificate status menu: inspect ACME mode, domain, likely certificate storage locations, certificate expiry (when the certificate file is discoverable), and recent ACME-related service logs.
- Boot autostart menu: enable or disable systemd startup at boot without stopping the currently running service.
- Existing installation behavior continues to enable the Hysteria systemd service during deployment.

Run the stable manager from the public repository:

```bash
bash <(curl -fsSL "https://raw.githubusercontent.com/Landman-Chio/hysteria2-port-hopping-manager-/main/hysteria2_port_hopping_manager.sh")
```


## v1.5.0 additions

- Multi-node management from menu item **15**.
- Each additional node has its own systemd service, configuration directory, UDP port-hopping range, authentication credentials, client links, QR codes, and outbound proxy.
- Set a separate SOCKS5/SOCKS5H (or HTTP/HTTPS) outbound when creating each node; change one node's outbound without changing other nodes.
- List, restart, and delete additional nodes independently.
- Use non-overlapping UDP port ranges for nodes on the same VPS. Open each range in the cloud firewall/security group.
- For multiple nodes, existing certificates are recommended. Multiple HTTP-01 ACME instances may compete for TCP port 80.


## v2.0.0 development preview

A separate staging implementation is available on branch `feature/v2.0.0-multi-node-manager`. It adds modular multi-node management, SOCKS5 and local source-IP outbound profiles, per-node ACL routing, migration discovery, configuration backups, and CI checks. It is **not yet a production replacement** for the stable v1.5.0 manager; see [README-v2.0.0.md](README-v2.0.0.md) for the feature matrix, limitations, staging install command, and test plan.
