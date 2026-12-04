"""Read-only capability discovery. Interface names are hints, not proof."""
from pathlib import Path
import platform
import shutil
import subprocess
import json


def inspect():
    system = platform.system()
    tools = {name: bool(shutil.which(name)) for name in ("ip", "nft", "dnsmasq", "awg", "wg", "systemctl")}
    interfaces = []
    errors = []
    if system == "Linux" and tools["ip"]:
        try:
            result = subprocess.run(["ip", "-j", "link", "show"], capture_output=True, text=True, timeout=5, check=True)
            interfaces = [x["ifname"] for x in json.loads(result.stdout)]
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
            errors.append(f"Could not inspect interfaces: {type(exc).__name__}")
    forwarding = False
    try:
        forwarding = Path("/proc/sys/net/ipv4/ip_forward").read_text().strip() == "1"
    except OSError:
        pass
    firmware = "OpenWrt" if Path("/etc/openwrt_release").exists() else None
    return {"system": system, "firmware": firmware, "tools": tools,
            "interfaces": interfaces,
            "tunnel_candidates": [x for x in interfaces if x.startswith(("awg", "wg", "tun"))],
            "ipv4_forwarding": forwarding, "errors": errors,
            "role": "unknown", "live_apply_supported": False}
