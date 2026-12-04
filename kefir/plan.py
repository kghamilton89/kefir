"""Produce a reviewable policy plan, never executable firewall commands."""
import ipaddress
from .config import validate
from .presets import effective_sites


def build(data, environment):
    data = validate(data)
    if 'tunnels' in data:
        return dict(schema=1, mode=data['mode'], default_path='direct', tunnels=data['tunnels'],
                    routes=data['routes'], active=False,
                    requirements=['Linux root access; standalone WireGuard/AmneziaWG interfaces with Table=off',
                                  'Explicit run --experimental --managed-tunnel; restart after edits'],
                    note='Saved plan only. Shared DNS addresses assigned to different tunnels are blocked.')
    domains, ipv4, ipv6 = [], [], []
    for site in effective_sites(data):
        try:
            network = ipaddress.ip_network(site)
            (ipv4 if network.version == 4 else ipv6).append(site)
        except ValueError:
            domains.append(site)
    blockers = ["Live application is not implemented in this alpha."]
    if environment["system"] != "Linux":
        blockers.append(f"No networking backend for {environment['system']} yet.")
    if environment.get("firmware"):
        blockers.append("Router firmware integration needs a dedicated adapter.")
    if data["mode"] == "server":
        blockers.append("Server mode is a saved intent only; server planning is not implemented.")
    else:
        if not data["interface"]:
            blockers.append("An existing tunnel must be selected and verified.")
        elif data["interface"] not in environment["interfaces"]:
            blockers.append("The selected tunnel interface is not currently present.")
        for tool in ("ip", "nft", "dnsmasq"):
            if not environment["tools"].get(tool):
                blockers.append(f"Required Linux tool not detected: {tool}.")
    checks = [
        "Identify the tunnel owner and coordinate with Amnezia's routing and kill switch.",
        "Reserve non-conflicting rule priorities, routing table IDs, and packet-mark bits.",
        "Keep the VPN endpoint, local networks, and management connection reachable.",
        "Integrate DNS without displacing the existing resolver; handle cached answers and encrypted DNS.",
        "Validate IPv4 and IPv6 paths and the requested disconnect behavior.",
        "Snapshot owned resources, apply transactionally, test connectivity, and roll back on failure.",
    ]
    if data["mode"] == "gateway":
        checks.append("Select LAN interfaces/subnets; validate forwarding and NAT requirements.")
    return {"stage": "preview", "applicable": False, "mode": data["mode"],
            "policy": data, "targets": {"domains": domains, "ipv4": ipv4, "ipv6": ipv6},
            "proposed_backend": "linux-nftables" if environment["system"] == "Linux" and data["mode"] != "server" else None,
            "blockers": blockers, "required_preflight": checks,
            "network_changes_performed": False}
