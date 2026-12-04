import argparse
import json
from pathlib import Path
import sys
from . import __version__
from . import config
from .detect import inspect
from .plan import build


def yes(question, default=True):
    while True:
        reply = input(f"{question} [{'Y/n' if default else 'y/N'}] ").strip().lower()
        if not reply:
            return default
        if reply in ("y", "yes", "n", "no"):
            return reply in ("y", "yes")
        print("Please enter yes or no.")


def setup(path):
    env = inspect()
    print(f"Kefir {__version__} — configuration preview\nDetected: {env['system']}")
    print("This alpha saves your choices. It does not change routing, DNS, or firewall rules.")
    if path.exists() and not yes("Replace setup choices? Your site list will be kept.", False):
        return
    previous = config.read(path) if path.exists() else None
    print("Device: this computer. Gateway: devices behind this router. Server: the VPN exit.")
    while True:
        mode = input("What should Kefir manage? [device/gateway/server] (device): ").strip() or "device"
        if mode in config.MODES:
            break
        print("Choose device, gateway, or server.")
    if mode == "server":
        print("Server support is planned. It cannot select which traffic bypasses VPN on clients.")
    print("Possible tunnel interfaces: " + (", ".join(env["tunnel_candidates"]) or "none detected"))
    while True:
        interface = input("Existing tunnel interface (leave blank if unknown): ").strip()
        import re
        if re.fullmatch(r"[a-zA-Z0-9_.-]{0,15}", interface):
            break
        print("Use an interface name of at most 15 letters, digits, dots, underscores, or hyphens.")
    data = {"schema": 1, "mode": mode, "interface": interface,
            "routing": "listed-vpn", "subdomains": True,
            "on_disconnect": "block", "autostart": False,
            "sites": previous["sites"] if previous else []}
    if mode != "server":
        print("You can route listed destinations through VPN, or use the list as direct-connection exceptions.")
        data["routing"] = "listed-vpn" if yes("Send only listed destinations through VPN?") else "listed-direct"
        data["subdomains"] = yes("Include subdomains when you add a domain?")
        print("If VPN drops, protected traffic can be blocked or allowed over the normal connection.")
        data["on_disconnect"] = "block" if yes("Block traffic intended for VPN when the tunnel drops?") else "direct"
        data["autostart"] = yes("Request automatic startup after reboot when live support is available?")
    print(json.dumps(data, indent=2))
    if yes("Save these choices? No network changes will be made."):
        config.write(path, data)
        print(f"Saved to {path}. Add sites with kefir add example.com; review with kefir plan.")


def menu():
    print("Kefir\n1. Set up\n2. Add a site\n3. Remove a site\n4. List sites\n5. Status\n6. Review plan\n7. Diagnose\n0. Exit")
    options = {"1": "setup", "2": "add", "3": "remove", "4": "list", "5": "status", "6": "plan", "7": "doctor"}
    while True:
        choice = input("Choose: ").strip()
        if choice == "0":
            return None, []
        if choice in options:
            command = options[choice]
            return command, [input("Domain or IP/CIDR: ")] if command in ("add", "remove") else []
        print("Choose a number from 0 to 7.")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Kefir: guided Amnezia routing configuration (preview alpha)")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--config", type=Path, default=config.default_path())
    subs = parser.add_subparsers(dest="command")
    for name in ("setup", "list", "status", "doctor", "plan", "apply"):
        subs.add_parser(name)
    for name in ("add", "remove"):
        subs.add_parser(name).add_argument("targets", nargs="+")
    args = parser.parse_args(argv)
    try:
        if args.command is None:
            if not sys.stdin.isatty():
                parser.print_help()
                return 0
            args.command, args.targets = menu()
        if args.command is None:
            return 0
        if args.command == "setup":
            setup(args.config)
        elif args.command == "doctor":
            print(json.dumps(inspect(), indent=2))
        elif args.command == "apply":
            raise ValueError("Live apply is not available in this alpha. Run kefir plan to review saved intent.")
        else:
            data = config.read(args.config)
            if args.command in ("add", "remove"):
                targets = {config.target(x) for x in args.targets}
                current = set(data["sites"])
                data["sites"] = sorted(current | targets if args.command == "add" else current - targets)
                config.write(args.config, data)
                print(f"Saved {len(data['sites'])} destination(s). Routing has not been applied.")
            elif args.command == "list":
                print("\n".join(data["sites"]) or "No destinations yet. Use kefir add example.com.")
            elif args.command == "status":
                print(f"Mode: {data['mode']}\nPolicy: {data['routing']}\nDestinations: {len(data['sites'])}\nState: saved only; no live network management")
            elif args.command == "plan":
                print(json.dumps(build(data, inspect()), indent=2))
        return 0
    except (ValueError, OSError) as exc:
        print(f"kefir: {exc}", file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("\nCancelled; no pending setup changes saved.", file=sys.stderr)
        return 130
