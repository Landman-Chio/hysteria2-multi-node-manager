# Hysteria 2 Multi-Node Manager v2.0.0 (Preview)

> **Preview / staging branch:** this branch is under development. Do not replace a working production manager until CI and a VPS staging test pass. The stable \`main\` branch is unchanged.

## Design goals

- Preserve the v1.5.0 layout and existing systemd units under \`/etc/hysteria2-hop\`.
- Discover and back up the v1.5.0 primary node and additional nodes without moving files or stopping services.
- Keep node config, systemd unit, logs, client artifacts and backups isolated per node.
- Support SOCKS5 outbound profiles and local source-IP/interface binding.
- Support per-node Hysteria ACL rules via \`acl.rulesFile\`.
- Validate YAML before applying changes; back up a node before edits and restore its config if restart fails.
- Keep the original v1.5.0 manager available as a compatibility entrypoint.

## Current implementation

| Area | Status in this preview |
|---|---|
| v1.5.0 node discovery / non-destructive registration | Implemented |
| Per-node systemd status, restart, log inspection | Implemented |
| New independent node with TLS certificate and UDP hop range | Implemented |\n| Per-node Salamander, masquerade, client YAML, three share links and QR codes | Implemented |
| SOCKS5 / HTTP / direct outbound profile generation | Implemented |
| Direct \`bindIPv4\`, \`bindIPv6\`, \`bindDevice\` | Implemented; source IP must already exist on the VPS |
| Per-node outbound assignment | Implemented |
| ACL rule-file writer | Implemented; requires Hysteria server 2.14.0+ expression ACL |
| YAML validation and config backup/rollback on restart failure | Implemented |
| Unit tests and CI syntax checks | Added |
| Active external UDP handshake test | Not yet implemented |
| Outbound reachability and observed egress-IP probe | Implemented via HTTPS probe; not a UDP handshake test |\n| Automated SOCKS5 credential verification | Included in HTTPS egress probe; UDP ASSOCIATE is not tested |
| Automatic certificate renewal management for newly created nodes | Use the v1.5 compatibility workflow for ACME/certificate setup |
| Complete firewall-rule ownership and cleanup | Not yet implemented; review UFW/cloud firewall rules manually |

## Launch from the staging branch

\`\`\`bash
curl -fL \
  "https://raw.githubusercontent.com/Landman-Chio/hysteria2-port-hopping-manager-/feature/v2.0.0-multi-node-manager/hysteria2_multi_node_manager_v2.sh" \
  -o /root/hy2-manager-v2.sh
chmod 0755 /root/hy2-manager-v2.sh
bash /root/hy2-manager-v2.sh
\`\`\`

The first run downloads the v2 modules into \`/usr/local/lib/hy2-manager-v2\`. Menu item 9 installs the manager as \`hy2\` and preserves a separate \`hy2-manager-v1.5\` compatibility command. Menu item 1 backs up and indexes existing v1.5.0 nodes; it does not move their config files or stop their services.

## Outbound profiles

Profiles are stored under:

\`/etc/hysteria2-hop/.manager-v2/outbounds/\`

Supported types:

- \`socks5\`: upstream SOCKS5 endpoint with optional credentials. UDP forwarding depends on upstream SOCKS5 UDP ASSOCIATE support.
- \`direct\`: optional \`bindIPv4\`, \`bindIPv6\`, or \`bindDevice\`. The address must be assigned to a local interface. \`bindDevice\` is mutually exclusive with source-IP binding.
- \`http\`: TCP-oriented HTTP/HTTPS proxy; do not expect UDP to work through it.

An outbound is added to a node's \`outbounds\` list and placed first when assigned, making it the default route. Previously attached outbounds remain available for ACL selection.

## ACL routing

The route editor writes expressions to a node-local \`routes.yaml\` and points the server config at it with \`acl.rulesFile\`. Rules are evaluated top-to-bottom; add more-specific rules before broad rules. Example expression:

\`\`\`yaml
- outbound: jp-socks
  match: suffix("example.com")
- outbound: hk-socks
  match: proto == "udp"
\`\`\`

Hysteria expression ACL syntax was introduced in server version 2.14.0. Confirm the installed core version before enabling expression rules. The default outbound remains the first entry in \`outbounds\`.

## Migration and rollback

1. Take a full backup using menu item 6 or copy \`/etc/hysteria2-hop\` before migration.
2. Run menu item 1. The migration creates \`.manager-v2/nodes.tsv\` and a root-only backup under \`/root/hysteria2-manager-backups/\`.
3. Existing primary and additional node paths and systemd service names remain unchanged.
4. For config edits, the manager backs up the node directory before writing and attempts to restore \`config.yaml\` if the service does not return to active.
5. Core upgrades retain a timestamped previous binary. If a node fails after upgrade, the manager restores the previous binary and attempts to restart all registered nodes.

Do not delete backups until all nodes and client traffic have been verified.

## Tests

CI runs:

- \`bash -n\` for the manager and shell modules.
- Python bytecode compilation for helper modules.
- Unit tests for direct IP binding, SOCKS5 credentials, outbound default ordering, ACL file writing and node config generation.

CI does not replace a real VPS staging test. Before production use, test at least one existing v1.5.0 node, one new SOCKS5 node, one local bound-IP node, ACL matching, UDP reachability from an external client, and rollback after deliberately invalid configuration.
