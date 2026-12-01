# Hysteria 2 Multi-Node Manager

**Current track: v2.2.0 — Web management preview**

A standalone Hysteria 2 multi-node manager with terminal and browser-based management. The legacy v1.5.0 manager remains available for compatibility.

## Quick start

```bash
bash <(curl -fsSL "https://raw.githubusercontent.com/Landman-Chio/hysteria2-multi-node-manager/main/hysteria2_multi_node_manager_v2.sh")
```

Choose menu item **9** to install the `hy2` command.

## Web panel

Start the panel:

```bash
hy2 web
```

On first run, set an administrator username and password. The panel binds to **127.0.0.1:8765** by default. From your computer, open an SSH tunnel:

```bash
ssh -L 8765:127.0.0.1:8765 root@YOUR_VPS
```

Then visit `http://127.0.0.1:8765`.

Keep the panel on localhost whenever possible. `hy2 web config` can configure an interface/public bind, but public mode requires an existing TLS certificate and private key. Configure cloud firewall/UFW rules yourself. Never expose the panel over plain HTTP.

## Web features in v2.2.0

- Dashboard: node totals, active/stopped state, listener, and outbound assignment.
- Node creation and editing from the browser: ID, domain/SNI, UDP hopping range, TLS certificate/key paths or automatic Let’s Encrypt HTTP-01 / Cloudflare DNS-01 issuance, auth password, Salamander obfuscation, masquerade mode, and outbound profile.
- Client YAML and share links are regenerated when creating/editing nodes; QR image files are generated when `qrencode` is installed.
- Node start/stop/restart and recent journal logs.
- Certbot pre-hook snapshots the actual current certificate and private-key bytes before Certbot switches its live symlinks. The deploy hook validates the renewed pair and restarts only active matching nodes; if renewed-certificate validation or a node restart fails, it switches that node to a protected copy of its previous certificate/key and attempts to restore service. Stopped nodes remain stopped. Shared-lineage nodes are handled independently. Backups are stored under the manager state directory with private-key mode 0600 and unreferenced snapshots and fallback copies are pruned after 30 days; a fallback still referenced by a node is retained. Renewal actions are logged to `/var/log/hy2-manager-cert-renew.log`.
- Node deletion with a pre-delete directory backup. The main legacy node cannot be deleted from the web UI.
- Outbound profile creation: SOCKS5/SOCKS5H, HTTP/HTTPS, and Direct with bind IPv4/IPv6/device.
- Assign an outbound to a node. The configuration is backed up before applying; a failed restart restores the previous config.
- Outbound deletion is refused while any node still references that profile.
- Node IDs support Unicode letters/numbers plus slash, dot, underscore, and hyphen. Complex IDs are mapped to safe filesystem and systemd names while preserving the original display ID.

The web service is independent from Hysteria node services. Restarting the panel does not restart nodes.

## Terminal commands

- `hy2` — terminal manager
- `hy2 status` — list nodes
- `hy2 web status` — panel service status
- `hy2 web logs` — panel logs
- `hy2 web config` — bind/TLS settings
- `hy2 web renewal` — install/update the Certbot deploy hook and enable automatic renewal
- `hy2 web restart` / `hy2 web stop` — panel service control

## Safety and current limitations

For automatic certificate issuance, `hy2 web install` and `hy2 web renewal` attempt to install Certbot and the Cloudflare DNS authenticator automatically on Debian/Ubuntu when `apt-get` is available. On other distributions, install Certbot and (for DNS-01) its Cloudflare plugin manually. During node creation, leave the manual certificate/key fields empty and enter a Let’s Encrypt contact email. The domain must resolve to this VPS and inbound TCP 80 must be reachable; the manager checks DNS and local port availability but cannot prove external reachability. Certbot standalone will not stop or replace an existing listener on port 80. After installing Certbot, run `hy2 web renewal` (or install/start the Web panel) to install the deploy hook and enable the system Certbot timer; if the distribution timer is unavailable, the manager installs a twice-daily fallback timer. Check status in the certificate panel and inspect `/var/log/hy2-manager-cert-renew.log`. Renewal uses the original Certbot authenticator, so standalone HTTP-01 still requires port 80 to be available at renewal time.

Certificate deployment preserves the node's prior run state: a stopped node remains stopped. If applying a newly issued certificate or restarting an active node fails, the manager restores the previous node configuration and attempts to restore its active service state; any rollback failure is reported with the backup location. Certbot's pre-hook backs up the actual certificate and private-key contents before renewal; the deploy hook validates the new pair, restarts only matching active nodes, and restores a protected old certificate/key copy plus the prior node configuration if a restart fails. Nodes that were stopped remain stopped. If a node was rolled back, its lineage marker allows a later renewal to retry deployment. Backups are stored below `/etc/hysteria2-hop/.manager-v2/` with private keys restricted to mode 0600; snapshots older than 30 days are pruned.

The panel runs with root privileges to manage systemd and protected node configuration. Only give panel credentials to trusted administrators. Node deletion creates a backup, but firewall rules are not automatically removed; inspect UFW and cloud security groups after deleting a node. The panel does not yet provide a browser-based QR image preview/download, a full ACL editor, DNS providers other than Cloudflare, or a dedicated account/session management screen. Use the terminal's legacy-compatible features for workflows not present in the panel.

Automated testing now runs on GitHub Actions across Ubuntu and Windows with Python 3.11, 3.12, and 3.13. The Linux integration job downloads the official Hysteria core, generates a temporary certificate and node config, exercises real server port-range startup/shutdown, and checks a systemd start/stop cycle. See [test instructions](tests/README.md). These hosted-runner checks still do not prove reachability from an external public network or validate a real upstream SOCKS5 UDP ASSOCIATE. Back up existing configurations before updating a production VPS.

## Documentation

- [v2.0.0 architecture and preview notes](README-v2.0.0.md)
- [Legacy v1.5.0 manager](hysteria2_port_hopping_manager_v1.5.0.sh)


## Cloudflare DNS-01 certificate issuance

The certificate panel supports Cloudflare DNS-01 for existing nodes, and the node-creation form can also request a certificate in one step. On Debian/Ubuntu, install the authenticator with `sudo apt-get install python3-certbot-dns-cloudflare`; `hy2 web renewal` attempts this automatically when apt is available. Create a Cloudflare API Token scoped to the relevant zone with **Zone / Zone / Read** and **Zone / DNS / Edit** permissions. Enter the token only in the authenticated node-creation or certificate form. It is stored in `/etc/letsencrypt/hy2-cloudflare/<domain>.ini` with mode `0600`, in a directory with mode `0700`. The token is not returned by the API or included in Certbot command-line arguments. Certbot's renewal configuration reuses the DNS authenticator and credentials file, and the existing deploy hook handles post-renewal node validation and restarts. For a new node, leave manual certificate/key paths empty, enter the contact email and Cloudflare token, and submit the form. DNS-01 does not require inbound TCP 80. The token remains on the VPS to permit unattended renewal; revoke it in Cloudflare if it is no longer needed.
