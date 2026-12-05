"""Experimental Linux policy engine for explicitly managed tunnels.

The public run command is deliberately opt-in. No automatic adoption of the
Amnezia desktop application's routes. All subprocess arguments are arrays.
"""
from dataclasses import dataclass, asdict
import ipaddress
import json
import math
import os
from pathlib import Path
import pwd
import re
import signal
import socket
import subprocess
import time
import uuid
import fcntl

from .system_tools import executable, available, environment
from .config import validate
from .presets import effective_sites

TABLE = 51888
PRIORITY = 11088
MARK = 0x10000000
BYPASS = 0x20000000
PROTO = 186
NFT = "kefir"
DNS_PORT = 1053


def command(args, *, text=None, check=True):
    args = [executable(args[0]), *args[1:]]
    result = subprocess.run(args, input=text, capture_output=True, text=True, timeout=15, env=environment())
    if check and result.returncode:
        raise RuntimeError(f"{' '.join(args[:5])}: {result.stderr.strip() or 'command failed'}")
    return result


def ipjson(*args):
    return json.loads(command(["ip", "-j", *args]).stdout)


def valid_interface(name):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,14}", name):
        raise ValueError("A valid existing tunnel interface is required")
    return name


def namespace_lock():
    """Serialize owners even when they supply different runtime directories."""
    inode = os.stat("/proc/self/ns/net").st_ino
    fd = os.open(f"/run/kefir-netns-{inode}.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        if os.fstat(fd).st_uid != 0:
            raise ValueError("Network-namespace lock is not owned by root")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except BaseException:
        os.close(fd)
        raise


@dataclass
class Options:
    dns_direct: str = "9.9.9.9"
    dns_vpn: str = "1.1.1.1"
    probe: str = "1.1.1.1"
    probe6: str | None = None
    interval: float = 5
    lan: tuple = ()
    bypass: tuple = ()

    def validate(self):
        for value in (self.dns_direct, self.dns_vpn, self.probe):
            address = ipaddress.ip_address(value)
            if getattr(address, "scope_id", None) is not None:
                raise ValueError("Scoped addresses are not supported for DNS/probe options")
        if ipaddress.ip_address(self.probe).version != 4:
            raise ValueError("--probe must be IPv4; use --probe6 for IPv6")
        if self.probe6 and (ipaddress.ip_address(self.probe6).version != 6 or getattr(ipaddress.ip_address(self.probe6), "scope_id", None) is not None):
            raise ValueError("--probe6 must be IPv6")
        if self.dns_direct == self.dns_vpn:
            raise ValueError("Direct and VPN DNS upstream addresses must differ")
        if not math.isfinite(self.interval) or self.interval < 1:
            raise ValueError("Health interval must be finite and at least one second")
        for interface in self.lan:
            valid_interface(interface)
        for network in self.bypass:
            if getattr(ipaddress.ip_network(network, strict=False).network_address, "scope_id", None) is not None:
                raise ValueError("Scoped bypass addresses are unsupported")


class Engine:
    table = TABLE
    priority = PRIORITY
    mark = MARK
    mask = MARK

    def __init__(self, policy, directory, options=None):
        self.policy = validate(policy)
        self.interface = valid_interface(policy["interface"])
        self.directory = Path(directory)
        self.options = options or Options()
        self.options.validate()
        self.token = "kefir-" + uuid.uuid4().hex
        self.dns = None
        self.dns_log = None
        self.lock = None
        self.original_mark = None
        self.wg = None
        self.active = False
        self.uid = pwd.getpwnam("nobody").pw_uid
        self.local4 = ["127.0.0.0/8", "224.0.0.0/4", "255.255.255.255/32"]
        self.local6 = ["::1/128", "fe80::/10", "ff00::/8"]
        self.address_families = set()

    def preflight(self):
        if os.uname().sysname != "Linux" or os.geteuid() != 0:
            raise ValueError("The experimental backend requires root on Linux")
        if self.policy["mode"] == "server":
            raise ValueError("Server mode is not implemented")
        if self.policy["mode"] == "gateway" and not self.options.lan:
            raise ValueError("Gateway mode requires explicit --lan interfaces")
        if self.policy["mode"] == "device" and self.options.lan:
            raise ValueError("--lan requires gateway mode")
        if self.interface in self.options.lan:
            raise ValueError("The tunnel cannot also be a LAN interface")
        if self.directory.exists() and (self.directory / "journal.json").exists():
            raise ValueError("An unfinished run exists. Use kefir recover before starting again.")
        ruleset = command(["nft", "-j", "list", "ruleset"]).stdout
        # Refuse existing mark-based managers rather than guessing which bits are free.
        if re.search(r'"(?:meta|ct)"\s*:\s*\{\s*"key"\s*:\s*"mark"', ruleset):
            raise ValueError("Existing firewall packet/connection marks detected; automatic coexistence is unsupported")
        if command(["nft", "list", "table", "inet", NFT], check=False).returncode == 0:
            raise ValueError("The nftables table inet kefir already exists; refusing to replace it")
        links = {x["ifname"]: x for x in ipjson("link", "show")}
        for interface in (self.interface, *self.options.lan):
            if interface not in links:
                raise ValueError(f"Interface missing: {interface}")
        for family in (4, 6):
            result = command(["ip", "-j", f"-{family}", "route", "show", "table", str(self.table)], check=False)
            if result.returncode and "FIB table does not exist" not in result.stderr:
                raise RuntimeError(result.stderr.strip())
            routes = [] if result.returncode else json.loads(result.stdout or "[]")
            if routes:
                raise ValueError(f"Routing table {self.table} is already in use for IPv{family}")
            for rule in ipjson(f"-{family}", "rule", "show"):
                if rule.get("priority") not in (0, 32766, 32767):
                    raise ValueError("Existing policy routing detected; automatic coexistence is not supported")
            for route in ipjson(f"-{family}", "route", "show", "table", "main"):
                dst = route.get("dst", "default")
                if route.get("dev") == self.interface:
                    if dst == "default" or ipaddress.ip_network(dst).prefixlen <= 1:
                        raise ValueError("Tunnel already owns default routes. Use a standalone tunnel with Table=off.")
                elif dst != "default" and "gateway" not in route:
                    (self.local4 if family == 4 else self.local6).append(str(ipaddress.ip_network(dst)))
        bypass = list(self.options.bypass)
        # Preserve established SSH management paths, including nonstandard ports.
        sessions = command(["ss", "-Htnp"], check=False)
        if sessions.returncode:
            raise ValueError("Cannot inspect SSH management connections")
        for line in sessions.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 6 and parts[0] == "ESTAB" and re.search(r'\("ssh(?:d(?:-session)?)?"', line):
                peer = parts[4].rsplit(":", 1)[0].strip("[]").split("%")[0]
                bypass.append(str(ipaddress.ip_address(peer)))
        if os.environ.get("SSH_CONNECTION"):
            bypass.append(str(ipaddress.ip_address(os.environ["SSH_CONNECTION"].split()[0])))
        for value in bypass:
            network = ipaddress.ip_network(value, strict=False)
            (self.local4 if network.version == 4 else self.local6).append(str(network))
        vpn_dns = ipaddress.ip_address(self.options.dns_vpn)
        local = self.local4 if vpn_dns.version == 4 else self.local6
        if any(vpn_dns in ipaddress.ip_network(prefix) for prefix in local):
            raise ValueError("VPN DNS upstream conflicts with a preserved direct/local network")
        addresses = ipjson("address", "show", "dev", self.interface)[0].get("addr_info", [])
        self.address_families = {4 if x["family"] == "inet" else 6 for x in addresses if x.get("scope") == "global"}
        if not self.address_families:
            raise ValueError("Tunnel has no global-scope IPv4 or IPv6 address")
        if self.policy["mode"] == "gateway":
            for path in ("/proc/sys/net/ipv4/ip_forward", "/proc/sys/net/ipv6/conf/all/forwarding"):
                if Path(path).read_text().strip() != "1":
                    raise ValueError("Gateway forwarding must already be enabled for IPv4 and IPv6")
        for tool in ("awg", "wg"):
            if available(tool) and command([tool, "show", self.interface, "fwmark"], check=False).returncode == 0:
                self.wg = tool
                break
        if not self.wg:
            raise ValueError("Cannot identify a standalone AmneziaWG/WireGuard interface; desktop TUN adoption is unsupported")
        mark = command([self.wg, "show", self.interface, "fwmark"]).stdout.strip()
        self.original_mark = 0 if mark == "off" else int(mark, 0)
        if self.original_mark & (MARK | BYPASS):
            raise ValueError("Tunnel uses Kefir's reserved mark bits")
        peers = command([self.wg, "show", self.interface, "allowed-ips"]).stdout.splitlines()
        if len(peers) != 1 or "0.0.0.0/0" not in peers[0]:
            raise ValueError("First backend supports one peer with full-tunnel AllowedIPs only")
        if 6 in self.address_families and "::/0" not in peers[0]:
            raise ValueError("IPv6 tunnel requires ::/0 in the peer's AllowedIPs")
        version = command(["dnsmasq", "--version"]).stdout
        if "no-nftset" in version or "nftset" not in version:
            raise ValueError("dnsmasq was built without nftset support")
        for family, address in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
            for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
                with socket.socket(family, kind) as sock:
                    sock.bind((address, DNS_PORT))

    def selected(self):
        domains, v4, v6 = [], [], []
        for entry in effective_sites(self.policy):
            try:
                network = ipaddress.ip_network(entry)
                (v4 if network.version == 4 else v6).append(str(network))
            except ValueError:
                domains.append(entry)
        return domains, v4, v6

    def nft_config(self):
        from .linux_live import declarations
        _, v4, v6 = self.selected()
        def elements(values):
            return "elements = { " + ", ".join(values) + " };" if values else ""
        lan = ", ".join('"' + x + '"' for x in self.options.lan)
        marking = []
        for family, selector, local in ((4, "ip", self.local4), (6, "ip6", self.local6)):
            marking += [f"{selector} daddr {{ {', '.join(sorted(set(local)))} }} return"]
        # Resolver traffic has explicit upstream routing; never redirect itself.
        for addr, protected in ((self.options.dns_direct, False), (self.options.dns_vpn, True)):
            selector = "ip" if ipaddress.ip_address(addr).version == 4 else "ip6"
            marking.append(f"{selector} daddr {addr} " + (f"meta mark set meta mark | {MARK} return" if protected else "return"))
        for selector, family in (("ip", 4), ("ip6", 6)):
            if self.policy["routing"] == "listed-vpn":
                marking += [f"{selector} daddr @static{family} meta mark set meta mark | {MARK}",
                            f"{selector} daddr @dns{family} meta mark set meta mark | {MARK}"]
            else:
                marking += [f"{selector} daddr @static{family} return", f"{selector} daddr @dns{family} return"]
        if self.policy["routing"] == "listed-direct":
            marking += [f"meta mark set meta mark | {MARK}"]
        guard = f'meta mark & {MARK} != 0 oifname != "{self.interface}" drop' if self.policy["on_disconnect"] == "block" else ""
        return f'''create table inet {NFT}
table inet {NFT} {{
 comment "{self.token}"
 chain owner_{self.token.removeprefix('kefir-')} {{}}
 set static4 {{ type ipv4_addr; flags interval; auto-merge; {elements(v4)} }}
 set static6 {{ type ipv6_addr; flags interval; auto-merge; {elements(v6)} }}
 set dns4 {{ type ipv4_addr; }}
 set dns6 {{ type ipv6_addr; }}
 {declarations(self)}
 chain classify {{
  meta mark & {BYPASS} != 0 return
  {'; '.join(marking)}
 }}
 chain output_mark {{ type route hook output priority mangle; policy accept;
  meta skuid != {self.uid} meta l4proto {{ tcp, udp }} th dport 53 return
  jump classify
 }}
 chain input_mark {{ type filter hook prerouting priority mangle; policy accept;
  meta l4proto {{ tcp, udp }} th dport 53 return
  {f'iifname {{ {lan} }} jump classify;' if lan else ''}
 }}
 chain egress_guard {{ type filter hook postrouting priority 110; policy accept; {guard + ';' if guard else ''} }}
 chain dns_output {{ type nat hook output priority -100; policy accept;
  meta skuid {self.uid} return
  meta l4proto {{ tcp, udp }} th dport 53 redirect to :{DNS_PORT}
 }}
 chain dns_input {{ type nat hook prerouting priority dstnat; policy accept;
  {f'iifname {{ {lan} }} meta l4proto {{ tcp, udp }} th dport 53 redirect to :{DNS_PORT};' if lan else ''}
 }}
 chain tunnel_nat {{ type nat hook postrouting priority srcnat; policy accept;
  meta mark & {MARK} != 0 oifname "{self.interface}" masquerade
 }}
}}
'''

    def dns_config(self):
        from .linux_live import domain_set
        domains, _, _ = self.selected()
        default = self.options.dns_direct if self.policy["routing"] == "listed-vpn" else self.options.dns_vpn
        selected = self.options.dns_vpn if self.policy["routing"] == "listed-vpn" else self.options.dns_direct
        lines = [f"port={DNS_PORT}", "no-resolv", "no-hosts", "cache-size=0", "bind-interfaces",
                 "user=nobody", "interface=lo", "pid-file=", f"server={default}"]
        lines += [f"interface={x}" for x in self.options.lan]
        for domain in domains:
            # dnsmasq /example.com/ includes subdomains; /=example.com/ is exact.
            pattern = domain if self.policy["subdomains"] else "=" + domain
            lines += [f"server=/{pattern}/{selected}",
                      f"nftset=/{pattern}/4#inet#{NFT}#dns4,6#inet#{NFT}#dns6,4#inet#{NFT}#{domain_set(domain,4)},6#inet#{NFT}#{domain_set(domain,6)}"]
        return "\n".join(lines) + "\n"

    def resources(self):
        return dict(token=self.token, interface=self.interface, wg=self.wg, original_mark=self.original_mark)

    @property
    def fail_closed(self):
        return self.policy['on_disconnect'] == 'block'

    def journal(self):
        data = dict(self.resources(), live_schema=1, policy=self.policy, options=asdict(self.options),
                    local4=self.local4, local6=self.local6, pid=os.getpid(),
                    start=Path(f"/proc/{os.getpid()}/stat").read_text().split()[21],
                    directory=str(self.directory), dns_pid=self.dns.pid if self.dns else None)
        path = self.directory / "journal.json"
        temporary = self.directory / "journal.tmp"
        with temporary.open("w") as stream:
            json.dump(data, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)

    def probe(self, family):
        address = self.options.probe if family == 4 else self.options.probe6
        if not address:
            return False
        return command(["ping", f"-{family}", "-n", "-c", "1", "-W", "1", "-m", str(self.mark), "-I", self.interface,
                        address], check=False).returncode == 0

    def route(self, family, connected):
        base = ["ip", f"-{family}", "route"]
        if connected:
            command(base + ["replace", "default", "dev", self.interface, "table", str(self.table), "metric", "10", "proto", str(PROTO)])
        else:
            command(base + ["del", "default", "dev", self.interface, "table", str(self.table), "metric", "10", "proto", str(PROTO)], check=False)

    def install_routes(self):
        if self.wg:
            command([self.wg, "set", self.interface, "fwmark", str(self.original_mark | BYPASS)])
        # Rules and routes first; nftables atomically enables marking + guard.
        for family in (4, 6):
            if self.policy["on_disconnect"] == "block":
                command(["ip", f"-{family}", "route", "add", "blackhole", "default", "table", str(self.table), "metric", "32767", "proto", str(PROTO)])
            command(["ip", f"-{family}", "rule", "add", "pref", str(self.priority), "fwmark", f"{self.mark}/{self.mask}", "lookup", str(self.table), "protocol", str(PROTO)])
            if family in self.address_families:
                self.route(family, True)

    def check_initial(self):
        for family, address in ((4, self.options.probe), (6, self.options.probe6)):
            if address:
                if family not in self.address_families or not self.probe(family):
                    raise RuntimeError(f"IPv{family} tunnel connectivity check failed; rolling back")
            else:
                self.route(family, False)

    def start(self):
        if os.uname().sysname != "Linux" or os.geteuid() != 0:
            raise ValueError("The experimental backend requires root on Linux")
        self.directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        if self.directory.is_symlink() or self.directory.stat().st_uid != 0 or self.directory.stat().st_mode & 0o022:
            raise ValueError("Runtime directory must be root-owned and not writable by other users")
        self.lock = namespace_lock()
        try:
            self.preflight()
        except BaseException:
            os.close(self.lock)
            self.lock = None
            raise
        try:
            self.journal()  # Durable intent before any network mutation.
            script = self.nft_config()
            command(["nft", "--check", "-f", "-"], text=script)
            dns_path = self.directory / "dnsmasq.conf"
            dns_path.write_text(self.dns_config())
            command(["dnsmasq", "--test", f"--conf-file={dns_path}"])
            self.install_routes()
            command(["nft", "-f", "-"], text=script)
            self.active = True
            self.dns_log = (self.directory / "dnsmasq.log").open("a")
            self.dns = subprocess.Popen([executable("dnsmasq"), "--keep-in-foreground", f"--conf-file={dns_path}"],
                                        stdout=self.dns_log, stderr=self.dns_log, env=environment())
            self.journal()
            time.sleep(0.2)
            if self.dns.poll() is not None:
                raise RuntimeError("DNS helper failed to start; see dnsmasq.log")
            self.check_initial()
            print("Kefir experimental routing active; only explicitly probed address families are enabled.", flush=True)
        except BaseException:
            self.stop()
            raise

    def reconcile(self):
        if self.dns.poll() is not None:
            raise RuntimeError("DNS helper exited; stopping and rolling back")
        link = command(["ip", "-j", "link", "show", "dev", self.interface], check=False)
        up = link.returncode == 0 and "UP" in json.loads(link.stdout)[0].get("flags", [])
        if up:
            addresses = ipjson("address", "show", "dev", self.interface)[0].get("addr_info", [])
            self.address_families = {4 if x["family"] == "inet" else 6 for x in addresses if x.get("scope") == "global"}
        if up and self.wg:
            current = command([self.wg, "show", self.interface, "fwmark"], check=False)
            if current.returncode:
                raise RuntimeError("Tunnel was replaced by an unsupported interface")
            mark = 0 if current.stdout.strip() == "off" else int(current.stdout.strip(), 0)
            if mark not in (self.original_mark, self.original_mark | BYPASS):
                raise RuntimeError("Tunnel mark changed externally; stopping")
            command([self.wg, "set", self.interface, "fwmark", str(self.original_mark | BYPASS)])
        for family in (4, 6):
            if up and family in self.address_families and (family == 4 or self.options.probe6):
                self.route(family, True)
                if not self.probe(family):
                    self.route(family, False)
            else:
                self.route(family, False)

    def stop(self):
        if self.dns and self.dns.poll() is None:
            self.dns.terminate()
            try:
                self.dns.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.dns.kill()
                self.dns.wait()
        if self.dns_log:
            self.dns_log.close()
        cleanup(self.resources())
        (self.directory / "journal.json").unlink(missing_ok=True)
        self.active = False
        if self.lock is not None:
            os.close(self.lock)
            self.lock = None


def validate_cleanup(state):
    valid_interface(state['interface'])
    if state.get('wg') not in (None, 'wg', 'awg'):
        raise ValueError('Invalid tunnel tool in recovery journal')
    if not re.fullmatch(r'kefir-[a-f0-9]{32}', state['token']):
        raise ValueError('Invalid ownership token in recovery journal')
    if state.get('original_mark') is not None and (type(state['original_mark']) is not int or not 0 <= state['original_mark'] <= 0xffffffff):
        raise ValueError('Invalid original mark in recovery journal')


def cleanup(state, *, slot=None):
    if 'tunnels' in state:
        from .linux_multi import cleanup_multi
        return cleanup_multi(state)
    validate_cleanup(state)
    if slot is not None and (type(slot) is not int or not 0 <= slot < 8):
        raise ValueError('Invalid recovery slot')
    table_id, priority = TABLE+(slot or 0), PRIORITY+(slot or 0)
    mark, mask = MARK | ((slot or 0) << 16), MARK if slot is None else MARK | 0x00ff0000
    table = command(["nft", "-j", "list", "table", "inet", NFT], check=False)
    if table.returncode == 0:
        objects = json.loads(table.stdout)["nftables"]
        owner = "owner_" + state["token"].removeprefix("kefir-")
        if not any(x.get("chain", {}).get("name") == owner for x in objects):
            raise ValueError("Kefir table ownership changed; refusing cleanup")
        command(["nft", "delete", "table", "inet", NFT])
    for family in (4, 6):
        command(["ip", f"-{family}", "rule", "del", "pref", str(priority), "fwmark", f"{mark}/{mask}",
                 "lookup", str(table_id), "protocol", str(PROTO)], check=False)
        command(["ip", f"-{family}", "route", "del", "default", "dev", state["interface"], "table", str(table_id),
                 "metric", "10", "proto", str(PROTO)], check=False)
        command(["ip", f"-{family}", "route", "del", "blackhole", "default", "table", str(table_id),
                 "metric", "32767", "proto", str(PROTO)], check=False)
    if state.get("wg"):
        current = command([state["wg"], "show", state["interface"], "fwmark"], check=False)
        if current.returncode == 0 and current.stdout.strip() not in ("", "off"):
            if int(current.stdout.strip(), 0) == state["original_mark"] | BYPASS:
                command([state["wg"], "set", state["interface"], "fwmark", str(state["original_mark"])])


def stop_resolvers(directory):
    # Scan to cover a crash between launching the helper and journaling its
    # PID. Never terminate processes that do not reference this exact config.
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            cmdline = (proc / "cmdline").read_bytes().split(b"\0")
            expected = f"--conf-file={directory / 'dnsmasq.conf'}".encode()
            if expected in cmdline and Path(cmdline[0].decode()).name == "dnsmasq":
                os.kill(int(proc.name), signal.SIGTERM)
                deadline=time.monotonic()+5
                while (proc/'cmdline').exists() and time.monotonic()<deadline:
                    try:
                        if expected not in (proc/'cmdline').read_bytes().split(b"\0"):
                            break
                    except FileNotFoundError:
                        break
                    time.sleep(.05)
        except (FileNotFoundError, ProcessLookupError):
            pass


def recover(directory):
    if os.uname().sysname != "Linux" or os.geteuid() != 0:
        raise ValueError("Recovery requires root on Linux")
    directory = Path(directory)
    if directory.is_symlink() or directory.stat().st_uid != 0 or directory.stat().st_mode & 0o022:
        raise ValueError("Runtime directory must be root-owned and not writable by other users")
    lock = namespace_lock()
    try:
        path = directory / "journal.json"
        state = json.loads(path.read_text())
        try:
            start = Path(f"/proc/{state['pid']}/stat").read_text().split()[21]
            if start == state["start"]:
                raise ValueError("Kefir is still running; stop its service/process first")
        except FileNotFoundError:
            pass
        stop_resolvers(directory)
        cleanup(state)
        path.unlink()
    finally:
        os.close(lock)


def run(policy, directory, options):
    if 'tunnels' in policy:
        from .linux_multi import MultiEngine
        engine = MultiEngine(policy, directory, options)
    else:
        engine = Engine(policy, directory, options)
    stopping = False
    def stop_signal(signum, frame):
        nonlocal stopping
        stopping = True
    old = {s: signal.signal(s, stop_signal) for s in (signal.SIGTERM, signal.SIGINT)}
    failed = False
    try:
        engine.start()
        while not stopping:
            engine.reconcile()
            deadline = time.monotonic() + options.interval
            while not stopping and time.monotonic() < deadline:
                time.sleep(0.1)
    except BaseException:
        failed = True
        if engine.active and engine.fail_closed:
            # Preserve guard, journal, and blackhole fallback on runtime faults.
            # Explicit recovery restores prior networking; never silently fail open.
            for family in (4, 6):
                engine.route(family, False)
            print("Runtime failure: blocking policy retained. Stop/recover explicitly after inspection.", flush=True)
        raise
    finally:
        if engine.active and not (failed and engine.fail_closed):
            engine.stop()
        for s, handler in old.items():
            signal.signal(s, handler)
