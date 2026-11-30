# Hysteria 2 Multi-Node Manager

**Current track: v2.0.0 Preview**

This is the standalone repository for the modular Hysteria 2 multi-node manager. The original v1.x manager is retained here as a compatibility/legacy script; this repository does not modify the original project.

## Quick start (Ubuntu/Debian VPS)

Run as root to launch the v2.0.0 preview:

```bash
bash <(curl -fsSL "https://raw.githubusercontent.com/Landman-Chio/hysteria2-multi-node-manager/main/hysteria2_multi_node_manager_v2.sh")
```

The manager can also be downloaded and run locally:

```bash
curl -fL "https://raw.githubusercontent.com/Landman-Chio/hysteria2-multi-node-manager/main/hysteria2_multi_node_manager_v2.sh" -o /root/hysteria2_multi_node_manager_v2.sh
chmod +x /root/hysteria2_multi_node_manager_v2.sh
bash /root/hysteria2_multi_node_manager_v2.sh
```

The first launch offers a menu option to install the manager as `hy2`. Review the preview limitations before installing it on a production VPS.

## Documentation

- [v2.0.0 preview feature matrix, limitations and test plan](README-v2.0.0.md)
- [Legacy v1.5.0 manager](hysteria2_port_hopping_manager_v1.5.0.sh)

## Preview status

CI checks cover Bash syntax, Python compilation and unit tests. Real VPS staging/integration testing is still required. In particular, external UDP handshake verification, SOCKS5 UDP ASSOCIATE validation, automatic ACME renewal for newly created v2 nodes, and complete firewall cleanup are not yet implemented.
