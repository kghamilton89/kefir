import argparse
import json
from pathlib import Path
import sys
import platform
import subprocess
from . import __version__
from . import config
from . import presets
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


def setup(path, country=None, dual_stack=False):
    if path.exists() and 'tunnels' in config.read(path):
        raise ValueError('Use kefir tunnel add/remove to manage named tunnels, or select a new --config for single-tunnel setup')
    env = inspect()
    if env['system'] == 'Darwin':
        from .experience import setup_mac
        return setup_mac(path, env, country, dual_stack)
    if dual_stack:
        raise ValueError('The experimental dual-stack option currently requires macOS')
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
    if previous:
        for key in ("presets", "preset_exclusions"):
            if key in previous:
                data[key] = previous[key]
    if mode != "server":
        print("You can route listed destinations through VPN, or use the list as direct-connection exceptions.")
        data["routing"] = "listed-vpn" if yes("Send only listed destinations through VPN?") else "listed-direct"
        data["subdomains"] = yes("Include subdomains when you add a domain?")
        print("If VPN drops, protected traffic can be blocked or allowed over the normal connection.")
        data["on_disconnect"] = "block" if yes("Block traffic intended for VPN when the tunnel drops?") else "direct"
        data["autostart"] = yes("Request automatic startup after reboot when live support is available?")
    if country:
        show_preset(country)
        data = presets.attach(data, country)
    data = config.validate(data)
    print(json.dumps(data, indent=2))
    if yes("Save these choices? No network changes will be made."):
        config.write(path, data)
        print(f"Saved to {path}. Add sites with kefir add example.com; review with kefir plan.")
        print("Country presets: kefir preset list; kefir preset add ru (preview and confirm).")


def list_presets():
    print("Country presets — websites to send through your VPN")
    for item in presets.catalog():
        sites = ", ".join(item['service_names']) or 'No installable website list'
        print(f"{item['code']:2}  {item['name']}: {sites}")
    print("See exact domains with kefir preset show CODE.")


def show_preset(country):
    item = presets.get(country)
    print(f"{item['name']} ({item['code']})")
    if not item['services']:
        print('No installable website list is available for this country.')
        return
    print('These websites go through your VPN, including their subdomains:')
    for key in item['services']:
        name, domains = presets.SERVICES[key]
        print(f"  {name}: {', '.join(domains)}")
    print('Requires listed sites through VPN with subdomains enabled. Your VPN must already be connected.')


def manage_preset(args):
    action = args.action or "list"
    if action == "list":
        list_presets()
        return
    if action == "show":
        show_preset(args.country)
        return
    data = config.read(args.config)
    if action == "add":
        proposed = presets.attach(data, args.country)
        show_preset(args.country)
    else:
        proposed = presets.detach(data, args.country)
    before, after = set(presets.effective_sites(data)), set(presets.effective_sites(proposed))
    print(f"Effective list: +{len(after - before)} / -{len(before - after)} domains; {len(after)} total destinations.")
    print("Manual entries and saved preset exclusions are preserved. A running backend may read the saved change.")
    if getattr(args, "yes", False) or yes("Save this preset change?", False):
        config.write(args.config, proposed)
        print("Saved. Use kefir list or kefir plan to review the effective list.")


def edit_sites(data, targets, adding):
    current = set(data["sites"])
    exclusions = set(data.get("preset_exclusions", []))
    attached = presets.attached_sites(data)
    if adding:
        data["sites"] = sorted(current | targets)
        exclusions -= targets
    else:
        # Exact-entry removal is not a subdomain bypass rule. Do not claim it is.
        remaining = (current | attached) - exclusions - targets
        for name in targets:
            if "/" not in name:
                parent = next((x for x in sorted(remaining) if "/" not in x and name.endswith("." + x)), None)
                if parent and data["subdomains"]:
                    raise ValueError(f"{name} is still covered by {parent}. Remove that list entry; subdomain bypass exceptions are not implemented.")
        data["sites"] = sorted(current - targets)
        exclusions |= targets & attached
    if exclusions or "preset_exclusions" in data:
        data["preset_exclusions"] = sorted(exclusions)
    return data


def manage_tunnel(args):
    from .tunnels import initial
    if args.action == 'list':
        data = config.read(args.config)
        entries = data.get('tunnels', {})
        print(json.dumps(dict(schema=1, tunnels=entries), indent=2) if args.json else
              '\n'.join(f"{name}: {spec['interface']}; DNS {spec['dns']}; on disconnect: {spec['on_disconnect']}"
                        for name, spec in entries.items()) or 'No named tunnels configured.')
        return
    with config.edit_lock(args.config):
        data = config.read(args.config) if args.config.exists() else initial()
        tunnels = dict(data.get('tunnels', {}))
        if args.action == 'add':
            if args.mode:
                data['mode'] = args.mode
            tunnels[args.name] = dict(interface=args.interface, dns=args.dns, probe=args.probe,
                                      probe6=args.probe6, on_disconnect=args.on_disconnect)
            data['tunnels'] = tunnels
        else:
            if args.name not in tunnels:
                raise ValueError('Unknown tunnel name')
            if args.name in data.get('routes', {}).values():
                raise ValueError('Remove this tunnel’s destination rules before removing the tunnel')
            del tunnels[args.name]
            if tunnels:
                data['tunnels'] = tunnels
            else:
                data.pop('tunnels', None)
                data.pop('routes', None)
        config.write(args.config, data)
    print('Saved. Reinstall an installed Linux service to authorize tunnel changes; restart a foreground runner.')


def menu():
    print("Kefir\n1. Set up\n2. Add a site\n3. Remove a site\n4. List sites\n5. Status\n6. Review plan\n7. Diagnose\n8. Country presets\n0. Exit")
    options = {"1": "setup", "2": "add", "3": "remove", "4": "list", "5": "status", "6": "plan", "7": "doctor", "8": "preset"}
    while True:
        choice = input("Choose: ").strip()
        if choice == "0":
            return None, []
        if choice in options:
            command = options[choice]
            if command == "preset":
                list_presets()
                country = input("Country name/code to preview and add (blank to return): ").strip()
                return command, [country] if country else []
            return command, [input("Domain or IP/CIDR: ")] if command in ("add", "remove") else []
        print("Choose a number from 0 to 8.")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "mac":
        from .macos import main as mac_main
        return mac_main(argv[1:])
    if argv and argv[0] == "browser":
        from .browser import main as browser_main
        return browser_main(argv[1:])
    parser = argparse.ArgumentParser(description="Kefir: guided split routing for existing VPN connections (experimental)")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--config", type=Path, default=config.default_path())
    subs = parser.add_subparsers(dest="command")
    subs.add_parser("mac", help="Experimental macOS direct-exception companion; run kefir mac --help")
    subs.add_parser("browser", help="Experimental hostname-aware browser proxy; run kefir browser --help")
    setup_parser = subs.add_parser("setup")
    setup_parser.add_argument("--preset", metavar="COUNTRY", help="Preview a country preset during setup")
    setup_parser.add_argument('--dual-stack', action='store_true', help='Opt into experimental IPv4/IPv6 routing (requires IPv6 on VPN and direct paths)')
    subs.add_parser('upgrade', help='Update the protected device helper after upgrading the Kefir package')
    subs.add_parser('uninstall', help='Remove the selected background service, preserving your policy and VPN')
    for name in ("list", "status", "doctor", "plan", "apply", "start", "stop", "restart", "open"):
        sub = subs.add_parser(name)
        if name in ('list', 'status', 'doctor'):
            sub.add_argument('--json', action='store_true', help='Machine-readable output')
        if name == 'doctor':
            sub.add_argument('--ipv6', action='store_true', help='Opt-in IPv6 HTTPS/address-family probe (macOS; no network changes)')
        if name == 'start':
            sub.add_argument('--foreground', action='store_true', help='Use the legacy foreground runner')
    startup = subs.add_parser('startup', help='Manage per-user browser login startup')
    startup.add_argument('action', choices=('enable','disable','status'))
    device = subs.add_parser('device-service', help='Install/remove the experimental protected macOS device helper')
    device.add_argument('action', choices=('install','uninstall'))
    device.add_argument('--python', type=Path, help='Advanced: existing protected root-owned Python >=3.11 runtime')
    device.add_argument('--runtime-archive', type=Path, help='Pinned standalone Python archive for a protected private runtime')
    why = subs.add_parser('explain', help='Explain a hostname/IP policy without claiming actual traffic measurement')
    why.add_argument('target')
    why.add_argument('--json', action='store_true')
    live = subs.add_parser("run", help="Run the experimental Linux backend in the foreground")
    live.add_argument("--experimental", action="store_true", help="Acknowledge the backend is experimental")
    live.add_argument("--managed-tunnel", action="store_true", help="Confirm this standalone tunnel uses Table=off and Kefir may manage its routes")
    live.add_argument("--runtime-dir", type=Path, default=Path("/run/kefir"))
    live.add_argument("--dns-direct", default="9.9.9.9")
    live.add_argument("--dns-vpn", default="1.1.1.1")
    live.add_argument("--probe", default="1.1.1.1", help="IPv4 address that responds to ICMP through the tunnel")
    live.add_argument("--probe6", help="IPv6 ICMP target; without it, protected IPv6 follows the disconnect policy")
    live.add_argument("--interval", type=float, default=5)
    live.add_argument("--lan", action="append", default=[], help="Explicit LAN interface (gateway mode only); repeat for multiple LANs")
    live.add_argument("--bypass", action="append", default=[], help="Preserve a direct management IP/CIDR; repeat as needed")
    daemon = subs.add_parser('linux-service', help='Install the protected Linux systemd helper')
    daemon.add_argument('action', choices=('install',))
    daemon.add_argument('--managed-tunnel', action='store_true', required=True)
    daemon.add_argument('--dns-direct', default='9.9.9.9')
    daemon.add_argument('--dns-vpn', default='1.1.1.1')
    daemon.add_argument('--probe', default='1.1.1.1')
    daemon.add_argument('--probe6')
    daemon.add_argument('--interval', type=float, default=5)
    daemon.add_argument('--lan', action='append', default=[])
    daemon.add_argument('--bypass', action='append', default=[])
    recovery = subs.add_parser("recover", help="Restore networking after an interrupted experimental run")
    recovery.add_argument("--runtime-dir", type=Path, default=Path("/run/kefir"))
    for name in ("add", "remove"):
        sub = subs.add_parser(name)
        sub.add_argument("targets", nargs="+")
        sub.add_argument("--via", help="Named Linux outbound tunnel (required for adding multi-tunnel rules)")
        sub.add_argument('--json', action='store_true')
    tunnels = subs.add_parser('tunnel', help='Manage named Linux outbound tunnels')
    tunnel_actions = tunnels.add_subparsers(dest='action', required=True)
    tunnel_actions.add_parser('list').add_argument('--json', action='store_true')
    tunnel_add = tunnel_actions.add_parser('add')
    tunnel_add.add_argument('name')
    tunnel_add.add_argument('--interface', required=True)
    tunnel_add.add_argument('--mode', choices=('device','gateway'), help='Manage this machine or forwarded LAN traffic')
    tunnel_add.add_argument('--dns', required=True)
    tunnel_add.add_argument('--probe', default='1.1.1.1')
    tunnel_add.add_argument('--probe6')
    tunnel_add.add_argument('--on-disconnect', choices=('block','direct'), default='block')
    tunnel_remove = tunnel_actions.add_parser('remove')
    tunnel_remove.add_argument('name')
    preset_parser = subs.add_parser("preset", help="Review and manage country starter lists")
    actions = preset_parser.add_subparsers(dest="action")
    actions.add_parser("list")
    for action in ("show", "add", "remove"):
        child = actions.add_parser(action)
        child.add_argument("country")
        if action != "show":
            child.add_argument("--yes", action="store_true", help="Save without interactive confirmation")
    args = parser.parse_args(argv)
    try:
        if args.command is None:
            if not sys.stdin.isatty():
                parser.print_help()
                return 0
            args.command, args.targets = menu()
            if args.command == "preset":
                args.action = "add" if args.targets else "list"
                args.country = args.targets[0] if args.targets else None
        if args.command is None:
            return 0
        if args.command == "setup":
            setup(args.config, getattr(args, "preset", None), args.dual_stack)
        elif args.command == "tunnel":
            manage_tunnel(args)
        elif args.command == "preset":
            manage_preset(args)
        elif args.command == "doctor":
            result = inspect()
            if args.ipv6:
                if result['system'] != 'Darwin':
                    raise ValueError('This IPv6 diagnostic currently supports macOS only')
                from .ipv6 import probe
                result['ipv6_probe'] = probe(result.get('default_tunnel'))
            if args.config.exists():
                from .experience import status
                result['configured_runtime'] = status(args.config)
            print(json.dumps(result, indent=2))
        elif args.command == 'start':
            from .experience import start
            return start(args.config, args.foreground)
        elif args.command == 'linux-service':
            from .linux_service import install
            from .linux import Options
            return install(args.config, Options(dns_direct=args.dns_direct,dns_vpn=args.dns_vpn,
                           probe=args.probe,probe6=args.probe6,interval=args.interval,
                           lan=tuple(args.lan),bypass=tuple(args.bypass)))
        elif args.command == 'device-service':
            from . import device_service
            if args.action == 'uninstall':
                return device_service.uninstall(args.config)
            return device_service.install(args.config, args.python, args.runtime_archive)
        elif args.command == 'upgrade':
            from .onboarding import upgrade
            return upgrade(args.config)
        elif args.command == 'uninstall':
            if platform.system() == 'Linux':
                from .linux_service import remove
                return remove(args.config)
            from .onboarding import uninstall
            return uninstall(args.config)
        elif args.command in ('stop','restart','open','startup'):
            if platform.system() == 'Linux' and args.command in ('stop','restart'):
                from .linux_service import control
                return control(args.config,args.command)
            from . import service
            from . import device_service
            if args.command in ('stop','restart') and device_service.matches(args.config):
                device_service.control(args.config, 'stop')
                return device_service.control(args.config, 'start') if args.command == 'restart' else 0
            if args.command == 'stop':
                return service.stop(args.config)
            if args.command == 'restart':
                service.stop(args.config)
                return service.start(args.config)
            if args.command == 'open':
                return service.open_browser(args.config)
            if args.action == 'status':
                print('Login startup enabled' if service.installed(args.config) else 'Login startup disabled')
                return 0
            return service.startup(args.config, args.action == 'enable')
        elif args.command == 'explain':
            from .experience import explain
            result = explain(args.config, args.target)
            if args.json:
                print(json.dumps(result, indent=2))
            else:
                print(f"{result['target']}: configured for {result['configured_path']}; matching rules: {', '.join(result['matched_rules']) or 'default policy'}\nRuntime: {result['runtime']}\n{result['note']}")
        elif args.command == "apply":
            raise ValueError("Live apply is not available in this alpha. Run kefir plan to review saved intent.")
        elif args.command in ("run", "recover"):
            if platform.system() != "Linux":
                raise ValueError("The experimental networking backend requires Linux; this device is " + platform.system())
            from .linux import Options, run, recover
            if args.command == "recover":
                recover(args.runtime_dir)
                print("Owned networking resources removed; tunnel mark restored where unchanged.")
            else:
                if not args.experimental or not args.managed_tunnel:
                    raise ValueError("run requires --experimental --managed-tunnel and a standalone Table=off tunnel. Read docs/linux-backend.md first.")
                run(config.read(args.config), args.runtime_dir,
                    Options(dns_direct=args.dns_direct, dns_vpn=args.dns_vpn, probe=args.probe,
                            probe6=args.probe6, interval=args.interval, lan=tuple(args.lan), bypass=tuple(args.bypass)))
        else:
            data = config.read(args.config)
            if args.command in ("add", "remove"):
                targets = {config.target(x) for x in args.targets}
                with config.edit_lock(args.config):
                    data = config.read(args.config)
                    if 'tunnels' in data:
                        via = getattr(args, 'via', None)
                        if args.command == 'add' and via not in data['tunnels']:
                            raise ValueError('Use --via NAME to choose a configured tunnel')
                        if via is not None and via not in data['tunnels']:
                            raise ValueError('Unknown tunnel name')
                        routes = dict(data.get('routes', {}))
                        for entry in targets:
                            if args.command == 'add':
                                routes[entry] = via
                            elif via is None or routes.get(entry) == via:
                                routes.pop(entry, None)
                        data['routes'] = routes
                    else:
                        if getattr(args, 'via', None):
                            raise ValueError('Configure a named tunnel with kefir tunnel add first')
                        data = edit_sites(data, targets, args.command == "add")
                    config.write(args.config, data)
                backend = data.get('backend', 'unselected')
                effect = ('New proxied connections read the updated list; existing connections keep their path.' if backend == 'mac-browser'
                          else 'A running Mac companion reads edits on its next cycle (normally within five seconds).' if backend == 'mac-routes'
                          else 'Saved. An installed Linux service applies destination edits automatically; foreground runners require restart.')
                result = dict(schema=1, saved=True, destinations=len(data['routes'] if 'tunnels' in data else presets.effective_sites(data)), backend=backend,
                              effect=effect, active_application_verified=False)
                print(json.dumps(result, indent=2) if getattr(args,'json',False) else f"Saved {result['destinations']} effective destination(s). {effect}")
            elif args.command == "list":
                if 'tunnels' in data:
                    routes = data.get('routes', {})
                    print(json.dumps(dict(schema=1, routes=routes), indent=2) if getattr(args, 'json', False)
                          else '\n'.join(f'{entry} → {via}' for entry, via in routes.items()) or 'No destination rules yet.')
                    return 0
                entries = presets.effective_sites(data)
                print(json.dumps(dict(schema=1, sites=entries), indent=2) if getattr(args,'json',False) else "\n".join(entries) or "No destinations yet. Use kefir add example.com.")
            elif args.command == "status":
                from .experience import status
                result = status(args.config)
                startup = ("Boot startup: " + ('installed' if result.get('boot_service_installed') else 'not installed')
                           if result['backend'] in ('mac-routes','linux-service') else
                           "Login startup: " + ('enabled' if result['autostart_installed'] else 'disabled'))
                if not getattr(args, 'json', False):
                    if result.get('helper_upgrade_pending'):
                        print('Helper upgrade needs completion: run kefir upgrade.')
                    elif result.get('helper_update_available'):
                        print('Helper update available: run kefir upgrade.')
                print(json.dumps(result, indent=2) if getattr(args,'json',False) else
                      f"Backend: {result['backend']}\nState: {result['state']}\nPolicy: {result['routing']}\nDestinations: {result['destination_count']}\n{result['message']}\n{startup}. Connectivity has not been verified by this status check.")
            elif args.command == "plan":
                print(json.dumps(build(data, inspect()), indent=2))
        return 0
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        if getattr(args, 'json', False):
            print(json.dumps(dict(schema=1, error=str(exc))), file=sys.stderr)
        else:
            print(f"kefir: {exc}", file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("\nCancelled; no pending setup changes saved.", file=sys.stderr)
        return 130
