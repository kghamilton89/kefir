"""Experimental macOS direct exceptions with opt-in dual-stack host routes."""
import argparse
from contextlib import contextmanager
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import signal
import subprocess
import sys
import time

from . import config
from .session import fingerprint
from .macos_trial import command, route, owned_route, same_address, ROUTE

RUNTIME = Path('/var/run/kefir-macos')
PUBLIC_STATUS = None
WATCHDOG_COMMAND = None


def policy(path):
    return validate_policy(config.read(path))


def validate_policy(data):
    if data['mode'] != 'device' or data['routing'] != 'listed-direct':
        raise ValueError('Mac companion requires device mode and listed-direct routing')
    if data['on_disconnect'] != 'direct':
        raise ValueError('Mac kill switch is not implemented; on_disconnect must be direct')
    if data['subdomains'] or data['autostart']:
        raise ValueError('Mac subdomain expansion and autostart are not implemented; disable both')
    if len(data['sites']) > 64:
        raise ValueError('First Mac companion supports at most 64 explicit entries')
    for item in data['sites']:
        try:
            network = ipaddress.ip_network(item)
        except ValueError:
            continue
        if (network.version != 4 and not data.get('dual_stack')) or network.prefixlen != network.max_prefixlen or not network.network_address.is_global or getattr(network.network_address, 'ipv4_mapped', None) is not None:
            raise ValueError('Only public host addresses in the configured address families and explicit hostnames are supported')
    return data


def resolve_sites(sites, dual_stack=False):
    # Bound DNS work in a separate process so a stuck system resolver cannot
    # indefinitely prevent route cleanup. No shell or arbitrary code from input.
    code = '''import json,socket,sys,ipaddress
out={}
for host in json.load(sys.stdin):
 try:
  ip=ipaddress.ip_network(host).network_address
  out[host]=[str(ip)]
 except ValueError:
  out[host]=sorted({x[4][0] for x in socket.getaddrinfo(host,443,(socket.AF_UNSPEC if sys.argv[1]=='dual' else socket.AF_INET),socket.SOCK_STREAM)})
print(json.dumps(out))'''
    result = subprocess.run([sys.executable, '-I', '-S', '-c', code, 'dual' if dual_stack else 'ipv4'], input=json.dumps(sites),
                            text=True, capture_output=True, timeout=15)
    if result.returncode:
        raise ValueError('A hostname could not be resolved; exceptions will be removed until resolution succeeds')
    mapping = json.loads(result.stdout)
    for addresses in mapping.values():
        for value in addresses:
            address = ipaddress.ip_address(value)
            if (address.version != 4 and not dual_stack) or not address.is_global or getattr(address, 'ipv4_mapped', None) is not None:
                raise ValueError('DNS returned an unsupported or non-public address; refusing direct routing')
    if len({ip for values in mapping.values() for ip in values}) > 64:
        raise ValueError('Resolved address limit exceeded (64)')
    return mapping


class DNSCache:
    """Periodic system-resolver snapshot, not interception of browser DNS."""
    def __init__(self, dual_stack=False):
        self.dual_stack = dual_stack
        self.sites = None
        self.mapping = {}
        self.refreshed = 0
        self.generation = 0

    def update(self, sites):
        if sites != self.sites or time.monotonic()-self.refreshed >= 60:
            try:
                self.mapping = resolve_sites(sites, True) if self.dual_stack else resolve_sites(sites)
            except (ValueError, OSError, subprocess.SubprocessError):
                self.invalidate()
                raise
            self.sites = list(sites)
            self.refreshed = time.monotonic()
            self.generation += 1
        return self.mapping

    def invalidate(self):
        self.sites = None
        self.mapping = {}


def save(directory, state):
    tmp = directory / 'state.tmp'
    with tmp.open('w') as stream:
        json.dump(state, stream, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, directory / 'state.json')
    if PUBLIC_STATUS is not None:
        # Publish observations without destination lists or DNS mappings. The
        # root-owned journal remains authoritative for cleanup and ownership.
        public = {key: state[key] for key in ('phase', 'lease', 'pid', 'config_path', 'policy_hash') if key in state}
        public['routes'] = ['pending'] if state.get('routes') else []
        public['message'] = {'running':'Active', 'paused':'Exceptions paused; inspect administrator logs',
                             'stopped':'Owned routes removed'}.get(state['phase'], state['phase'])
        temporary = PUBLIC_STATUS.with_suffix('.tmp')
        with temporary.open('w') as stream:
            json.dump(public, stream)
        temporary.chmod(0o644)
        temporary.replace(PUBLIC_STATUS)


@contextmanager
def transaction(directory):
    with (directory / 'transaction.lock').open('a') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def current_route(ip):
    try:
        return route(ip)
    except RuntimeError as exc:
        if 'not in table' in str(exc).lower() or 'not found' in str(exc).lower():
            return {}
        raise


def physical_ipv6_gateway(interface):
    observed = route('default', interface, family=6)
    if observed.get('interface') != interface:
        raise ValueError('No physical IPv6 default route on the selected interface')
    value = observed.get('gateway', '')
    base, _, scope = value.partition('%')
    address = ipaddress.IPv6Address(base)
    if address.is_multicast or address.is_unspecified or address.is_loopback or address.ipv4_mapped:
        raise ValueError('Invalid physical IPv6 gateway')
    if scope and scope != interface:
        raise ValueError('IPv6 gateway belongs to a different interface')
    return str(address) + ('%'+interface if address.is_link_local else '')


class Routes:
    def __init__(self, directory, state):
        self.directory, self.state = directory, state

    def remove(self, ip):
        record = self.state['routes'][ip]
        current = current_route(ip)
        if owned_route(current, record):
            command([ROUTE, '-n', 'delete', *(['-inet6'] if ':' in ip else []), '-host', ip, record['gateway']])
        elif same_address(current.get('gateway'), record['gateway']):
            raise RuntimeError(f'Route ownership changed for {ip}; refusing removal')
        del self.state['routes'][ip]
        save(self.directory, self.state)

    def clear(self):
        errors = []
        for ip in list(self.state['routes']):
            try:
                self.remove(ip)
            except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                errors.append(f'{ip}: {exc}')
        if errors:
            raise RuntimeError('Some routes need recovery: ' + '; '.join(errors))

    def reconcile(self, addresses, gateway, interface, tunnel, gateway6=None):
        def next_hop(ip):
            return gateway6 if ':' in ip else gateway
        if any(':' in ip for ip in addresses) and not gateway6:
            raise ValueError('A verified physical IPv6 gateway is required')
        for ip, old in list(self.state['routes'].items()):
            if ip not in addresses or old['gateway'] != next_hop(ip) or old['interface'] != interface:
                self.remove(ip)
        for ip in sorted(addresses):
            current = current_route(ip)
            if ip in self.state['routes']:
                if owned_route(current, self.state['routes'][ip]):
                    continue
                self.remove(ip)
                current = current_route(ip)
            if current.get('interface') != tunnel or (same_address(current.get('destination'), ip) and 'STATIC' in current.get('flags', '')):
                raise ValueError(f'{ip} has a conflicting route or bypasses the selected VPN; refusing adoption')
            record = dict(target_ip=ip, gateway=next_hop(ip), interface=interface)
            # Durable intent before mutation also covers a crash after route add.
            self.state['routes'][ip] = record
            save(self.directory, self.state)
            command([ROUTE, '-n', 'add', *(['-inet6'] if ':' in ip else []), '-host', ip, next_hop(ip)])
            if not owned_route(current_route(ip), record):
                raise RuntimeError(f'Could not verify installed route for {ip}')


def runtime():
    if platform.system() != 'Darwin' or os.geteuid() != 0:
        raise ValueError('Mac run/recover requires administrator access on macOS')
    RUNTIME.mkdir(mode=0o700, exist_ok=True)
    if RUNTIME.is_symlink() or RUNTIME.stat().st_uid != 0 or RUNTIME.stat().st_mode & 0o077:
        raise ValueError('Runtime directory must be root-owned and private')


def lock_owner():
    # Share the lock with the bounded trial. The watchdog inherits it.
    fd = os.open('/var/run/kefir-macos-trial.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        if os.fstat(fd).st_uid != 0:
            raise ValueError('Lock is not root-owned')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except BaseException:
        os.close(fd)
        raise


def watchdog():
    runtime()
    (RUNTIME / 'ready').touch()
    while True:
        with transaction(RUNTIME):
            state = json.loads((RUNTIME / 'state.json').read_text())
            if state['phase'] == 'stopped':
                return
            if time.monotonic() > state['lease']:
                state['phase'] = 'recovering'
                state['recovery_actor'] = 'watchdog'
                state['message'] = 'Heartbeat expired; removing owned routes'
                save(RUNTIME, state)
                try:
                    Routes(RUNTIME, state).clear()
                except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                    state.update(phase='recovery_failed', message=str(exc))
                    save(RUNTIME, state)
                    raise
                state['phase'] = 'stopped'
                state['message'] = 'Watchdog removed owned routes after heartbeat expiry'
                save(RUNTIME, state)
                return
        time.sleep(1)


def run(path, interface, expected_tunnel, duration=None, policy_loader=None):
    runtime()
    if not re.fullmatch(r'en[0-9]+', interface):
        raise ValueError('Physical interface must be en0, en1, etc.')
    if not re.fullmatch(r'(?:utun|ipsec)[0-9]+', expected_tunnel):
        raise ValueError('Supply the current VPN interface, such as --tunnel utun10 or --tunnel ipsec0')
    load_policy = policy_loader or (lambda: policy(path))
    initial = load_policy()
    from .connection import PinnedVPN
    connection = PinnedVPN(initial['vpn_service']) if initial.get('vpn_service') else None
    fd = lock_owner()
    child = None
    log = None
    state = None
    try:
        if (RUNTIME / 'state.json').exists():
            old = json.loads((RUNTIME / 'state.json').read_text())
            if old['routes'] or old['phase'] != 'stopped':
                raise ValueError('Unfinished run: use mac recover first')
        (RUNTIME / 'ready').unlink(missing_ok=True)
        state = dict(phase='starting', routes={}, lease=time.monotonic()+45,
                     mapping={}, message='Preparing', pid=os.getpid(), config_path=str(path.resolve()))
        save(RUNTIME, state)
        log = (RUNTIME / 'watchdog.log').open('a')
        child = subprocess.Popen(WATCHDOG_COMMAND or [sys.executable, '-m', 'kefir.macos', '_watchdog'],
                                 cwd=Path(__file__).resolve().parents[1], start_new_session=True,
                                 stdin=subprocess.DEVNULL, stdout=log, stderr=log, pass_fds=(fd,))
        until = time.monotonic() + 5
        while not (RUNTIME / 'ready').exists():
            if child.poll() is not None or time.monotonic() > until:
                raise RuntimeError('Watchdog failed to start')
            time.sleep(.05)
        print('Mac companion running; no kill switch. Ctrl-C restores owned routes.', flush=True)
        dns = DNSCache(initial.get('dual_stack', False))
        mapping = {}
        finish = time.monotonic() + duration if duration else None
        while True:
            if finish and time.monotonic() >= finish:
                break
            if child.poll() is not None:
                raise RuntimeError('Watchdog exited; stopping')
            message = 'Active'
            try:
                data = load_policy()
                if data.get('dual_stack', False) != dns.dual_stack:
                    dns = DNSCache(data.get('dual_stack', False))
                mapping = dns.update(data['sites'])
                if connection:
                    links = connection()
                    expected_tunnel, _ = links['vpn']
                    interface, _ = links['direct']
                tunnel = route('default').get('interface')
                if tunnel != expected_tunnel:
                    raise ValueError('VPN interface changed or disconnected. Exceptions paused; restart with the verified tunnel interface')
                gateway = route('default', interface).get('gateway', '')
                ipaddress.IPv4Address(gateway)
                addresses = {ip for values in mapping.values() for ip in values}
                gateway6 = None
                if any(':' in ip for ip in addresses):
                    gateway6 = physical_ipv6_gateway(interface)
                    if route('default', family=6).get('interface') != expected_tunnel:
                        raise ValueError('Selected VPN does not own the IPv6 default route')
            except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
                addresses, gateway, gateway6, tunnel = set(), '', None, expected_tunnel
                message = f'Paused: {exc}'
                dns.invalidate()
            with transaction(RUNTIME):
                state = json.loads((RUNTIME / 'state.json').read_text())
                if state['phase'] in ('stopped', 'recovering') or time.monotonic() > state['lease']:
                    raise RuntimeError('Watchdog lease expired; stopping')
                manager = Routes(RUNTIME, state)
                manager.reconcile(addresses, gateway, interface, tunnel, gateway6)
                state.update(phase='running' if message == 'Active' else 'paused',
                             mapping=mapping if addresses else {}, dns_generation=dns.generation,
                             policy_hash=fingerprint(data) if message == 'Active' else None,
                             message=message, lease=time.monotonic()+45)
                save(RUNTIME, state)
            print(f'{message}; {len(addresses)} direct addresses', flush=True)
            time.sleep(5)
    finally:
        try:
            if state is not None:
                with transaction(RUNTIME):
                    state = json.loads((RUNTIME / 'state.json').read_text())
                    Routes(RUNTIME, state).clear()
                    state.update(phase='stopped', message='Owned routes removed')
                    save(RUNTIME, state)
                if child:
                    child.wait(timeout=5)
        finally:
            os.close(fd)
            if log:
                log.close()


def recover():
    runtime()
    fd = lock_owner()  # Refuse while either parent or watchdog still holds it.
    try:
        with transaction(RUNTIME):
            state = json.loads((RUNTIME / 'state.json').read_text())
            Routes(RUNTIME, state).clear()
            state.update(phase='stopped', message='Recovered owned routes')
            save(RUNTIME, state)
    finally:
        os.close(fd)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=config.default_path())
    parser.add_argument('action', choices=('setup', 'plan', 'run', 'status', 'recover', '_watchdog'))
    parser.add_argument('--interface', default='en0')
    parser.add_argument('--tunnel', default='')
    parser.add_argument('--duration', type=int, help='Stop and restore routes after this many seconds (minimum 10)')
    args = parser.parse_args(argv)
    try:
        if args.duration is not None and args.duration < 10:
            raise ValueError('Duration must be at least 10 seconds')
        if args.action == 'setup':
            from .cli import yes
            if args.config.exists():
                raise ValueError('Configuration exists; choose a separate --config path or edit the existing policy')
            print('Mac experiment: VPN by default; exact listed hostnames/public IPv4 hosts go direct.\nNo IPv6 management, subdomain expansion, autostart, or kill switch.')
            if yes('Save this experimental direct-exception policy?', False):
                config.write(args.config, dict(schema=1, mode='device', interface='', routing='listed-direct',
                                              on_disconnect='direct', subdomains=False, autostart=False, sites=[]))
        elif args.action == 'plan':
            data = policy(args.config)
            print(json.dumps({'mapping': resolve_sites(data['sites'], data.get('dual_stack', False)), 'network_changed': False,
                              'ipv6': 'experimental direct exceptions' if data.get('dual_stack') else 'unmanaged', 'disconnect': 'no kill switch'}, indent=2))
        elif args.action == 'run':
            def stop(signum, frame):
                raise KeyboardInterrupt
            signal.signal(signal.SIGTERM, stop)
            run(args.config.resolve(), args.interface, args.tunnel, args.duration)
        elif args.action == 'recover':
            recover()
        elif args.action == 'status':
            print((RUNTIME / 'state.json').read_text())
        else:
            watchdog()
        return 0
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f'Kefir Mac: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
