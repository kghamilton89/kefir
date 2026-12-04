"""Read-only capability discovery. Interface names are hints, not proof."""
from pathlib import Path
import platform
import shutil
import subprocess
import json
import plistlib


def inspect():
    system = platform.system()
    tools = {name: bool(shutil.which(name)) for name in ("ip", "nft", "dnsmasq", "awg", "wg", "systemctl")}
    if system == 'Linux':
        from .system_tools import available, executable, environment
        for name in tools:
            try:
                tools[name] = available(name)
            except (OSError, ValueError):
                tools[name] = False
    interfaces = []
    errors = []
    apple_apps = []
    default_tunnel = physical_interface = None
    vpn_service = None
    if system == "Darwin":
        # Read application metadata only, never exported profiles or Keychain.
        for base in (Path("/Applications"), Path.home() / "Applications"):
            for name in ("AmneziaWG", "AmneziaVPN"):
                metadata = base / (name + ".app") / "Contents" / "Info.plist"
                if not metadata.exists():
                    continue
                try:
                    data = plistlib.loads(metadata.read_bytes())
                    apple_apps.append({"name": name, "bundle_id": data.get("CFBundleIdentifier"),
                                       "version": data.get("CFBundleShortVersionString"),
                                       "live_integration_verified": False})
                except (OSError, ValueError, plistlib.InvalidFileException):
                    errors.append(f"Could not read {name} application metadata")
        try:
            result = subprocess.run(["/sbin/ifconfig", "-l"], capture_output=True, text=True, timeout=5, check=True)
            interfaces = result.stdout.split()
        except (OSError, subprocess.SubprocessError):
            errors.append("Could not inspect macOS interfaces")
        try:
            table = subprocess.run(["/usr/sbin/netstat", "-rn", "-f", "inet"], capture_output=True, text=True, timeout=5, check=True)
            vpn, physical = set(), set()
            for line in table.stdout.splitlines():
                fields = line.split()
                if len(fields) >= 4 and fields[0] == 'default':
                    if fields[3].startswith(('utun', 'ipsec')) and 'I' not in fields[2]:
                        vpn.add(fields[3])
                    elif fields[3].startswith('en'):
                        physical.add(fields[3])
            default_tunnel = next(iter(vpn)) if len(vpn) == 1 else None
            physical_interface = next(iter(physical)) if len(physical) == 1 else None
        except (OSError, subprocess.SubprocessError):
            errors.append('Could not inspect default routes')
        if default_tunnel:
            try:
                from .connection import discover
                vpn_service = discover(default_tunnel)
            except (OSError, ValueError, subprocess.SubprocessError):
                errors.append('Could not identify the VPN service for reconnect tracking')
    if system == "Linux" and tools["ip"]:
        try:
            result = subprocess.run([executable("ip"), "-j", "link", "show"], capture_output=True, text=True, timeout=5, check=True, env=environment())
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
            "tunnel_candidates": [x for x in interfaces if x.startswith(("awg", "wg", "tun", "utun", "ipsec"))],
            "apple_apps": apple_apps,
            "default_tunnel": default_tunnel, "physical_interface": physical_interface,
            "vpn_service": vpn_service,
            "chrome_available": Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome').is_file() if system == 'Darwin' else False,
            "ipv4_forwarding": forwarding, "errors": errors,
            "role": "unknown", "live_apply_supported": False}
