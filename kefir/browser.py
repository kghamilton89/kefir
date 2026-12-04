"""Experimental macOS hostname-aware SOCKS5 proxy with opt-in dual-stack TCP."""
import argparse
import ipaddress
import json
from pathlib import Path
import platform
import re
import select
import socket
import socketserver
import struct
import subprocess
import threading
import time
import os
import fcntl

from . import config
from . import session
from .presets import effective_sites, SERVICES

IP_BOUND_IF = 25  # macOS SDK netinet/in.h
IPV6_BOUND_IF = 125  # macOS SDK netinet6/in6.h


def hostname(value):
    value = value.rstrip('.').lower()
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        normalized = config.target(value)
        if '/' in normalized:
            raise ValueError('Expected a hostname, not a network')
        return normalized


def matches(host, entries, subdomains):
    host = hostname(host)
    for entry in entries:
        try:
            network = ipaddress.ip_network(entry)
        except ValueError:
            if host == entry or (subdomains and host.endswith('.'+entry)):
                return True
        else:
            try:
                if ipaddress.ip_address(host) in network:
                    return True
            except ValueError:
                pass  # CIDRs apply only to literal-IP URLs, never DNS answers.
    return False


def read_policy(path):
    data = config.read(path)
    if data['mode'] != 'device' or data['autostart']:
        raise ValueError('Browser mode requires device mode and autostart=false')
    if data['on_disconnect'] != 'block':
        raise ValueError('Browser mode requires on_disconnect=block; protected sockets never fall back to direct')
    if len(effective_sites(data)) > 4096:
        raise ValueError('Browser rule limit exceeded')
    return data


def decision(host, data):
    selected = matches(host, effective_sites(data), data['subdomains'])
    return 'direct' if selected == (data['routing'] == 'listed-direct') else 'vpn'


def recv_exact(sock, size):
    result = b''
    while len(result) < size:
        piece = sock.recv(size-len(result))
        if not piece:
            raise ConnectionError('Incomplete SOCKS message')
        result += piece
    return result


def connect_bound(host, port, interface, index, dual_stack=False):
    if socket.if_nametoindex(interface) != index:
        raise OSError('Interface identity changed; restart after verifying the tunnel')
    records = socket.getaddrinfo(host, port, socket.AF_UNSPEC if dual_stack else socket.AF_INET, socket.SOCK_STREAM)
    addresses = sorted({x[4][0] for x in records})
    if not addresses or any(not ipaddress.ip_address(ip).is_global or getattr(ipaddress.ip_address(ip), 'ipv4_mapped', None) is not None for ip in addresses):
        raise ValueError('Only public, non-mapped destination addresses are allowed')
    # Bound attempts and DNS answer fanout; no unbound fallback under any error.
    last = None
    for ip in addresses[:4]:
        family = socket.AF_INET6 if ':' in ip else socket.AF_INET
        if family == socket.AF_INET6 and not dual_stack:
            raise ValueError('IPv6 is not enabled')
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            sock.settimeout(5)
            sock.setsockopt(socket.IPPROTO_IPV6 if family == socket.AF_INET6 else socket.IPPROTO_IP,
                            IPV6_BOUND_IF if family == socket.AF_INET6 else IP_BOUND_IF, index)
            sock.connect((ip, port))
            return sock
        except OSError as exc:
            last = exc
            sock.close()
    raise OSError('No destination address connected on the selected interface') from last


def relay(client, upstream, idle_timeout=60):
    """Bounded-buffer bidirectional relay; TLS stays browser-to-origin."""
    peers = {client:upstream, upstream:client}
    pending = {client:bytearray(), upstream:bytearray()}
    reading = set(peers)
    for sock in peers:
        sock.setblocking(False)
    last = time.monotonic()
    while reading or any(pending.values()):
        readers = [sock for sock in reading if len(pending[peers[sock]]) < 65536]
        writers = [sock for sock in peers if pending[sock]]
        ready, writable, _ = select.select(readers, writers, [], 1)
        if time.monotonic()-last > idle_timeout:
            return
        for sock in ready:
            try:
                chunk = sock.recv(16384)
            except BlockingIOError:
                continue
            if chunk:
                pending[peers[sock]].extend(chunk)
                last = time.monotonic()
            else:
                reading.remove(sock)
                if not pending[peers[sock]]:
                    peers[sock].shutdown(socket.SHUT_WR)
        for sock in writable:
            try:
                count = sock.send(pending[sock])
            except BlockingIOError:
                continue
            if not count:
                return
            del pending[sock][:count]
            last = time.monotonic()
            if not pending[sock] and peers[sock] not in reading:
                sock.shutdown(socket.SHUT_WR)


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        client = self.request
        client.settimeout(10)
        negotiated = False
        upstream = None
        try:
            version, count = recv_exact(client, 2)
            methods = recv_exact(client, count)
            if version != 5 or 0 not in methods:
                client.sendall(b'\x05\xff')
                return
            client.sendall(b'\x05\x00')
            version, operation, reserved, kind = recv_exact(client, 4)
            negotiated = True
            if version != 5 or operation != 1 or reserved != 0:
                raise ValueError('Only SOCKS5 CONNECT is supported')
            if kind == 3:
                length = recv_exact(client, 1)[0]
                host = hostname(recv_exact(client, length).decode('ascii'))
            elif kind == 1:
                host = socket.inet_ntoa(recv_exact(client, 4))
            elif kind == 4:
                host = socket.inet_ntop(socket.AF_INET6, recv_exact(client, 16))
            else:
                raise ValueError('Unsupported SOCKS address type')
            port = struct.unpack('!H', recv_exact(client, 2))[0]
            if port not in (80, 443):
                raise ValueError('Browser proxy supports destination ports 80 and 443 only')
            data = read_policy(self.server.path)
            if hasattr(self.server, 'note_policy'):
                self.server.note_policy(data)
            if ':' in host and not data.get('dual_stack'):
                raise ValueError('IPv6 literal destinations require dual-stack mode')
            chosen = decision(host, data)
            interface, index = (self.server.route_choice(chosen) if hasattr(self.server,'route_choice')
                                else self.server.interfaces[chosen])
            upstream = (connect_bound(host, port, interface, index, dual_stack=True) if data.get('dual_stack')
                        else connect_bound(host, port, interface, index))
            client.sendall(b'\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00')
            negotiated = False
            relay(client, upstream)
        except (OSError, ValueError, UnicodeError):
            if negotiated:
                try:
                    client.sendall(b'\x05\x01\x00\x01\x00\x00\x00\x00\x00\x00')
                except OSError:
                    pass
        finally:
            if upstream:
                upstream.close()


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, path, direct, tunnel, port=1088, link_provider=None):
        if platform.system() != 'Darwin':
            raise ValueError('Interface-bound browser mode currently requires macOS')
        if not re.fullmatch(r'en[0-9]+', direct) or not re.fullmatch(r'(?:utun|ipsec)[0-9]+', tunnel):
            raise ValueError('Specify a physical en interface and the verified utun or ipsec interface')
        read_policy(path)
        self.path = path
        self.link_provider = link_provider
        self.connection_error = None
        self.interfaces = {} if link_provider else {key:(name, socket.if_nametoindex(name)) for key,name in (('direct',direct),('vpn',tunnel))}
        self.slots = threading.BoundedSemaphore(64)
        super().__init__(('127.0.0.1', port), Handler)
        self.observation = session.runtime_path(path)
        self.observation_lock = None
        try:
            self.observation_lock = os.open(str(self.observation)+'.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            fcntl.flock(self.observation_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            super().server_close()
            if self.observation_lock is not None:
                os.close(self.observation_lock)
            raise
        self.last_policy = None
        self.finished = threading.Event()
        self.reporter = threading.Thread(target=self.observe, daemon=True)
        self.reporter.start()

    def note_policy(self, data):
        self.last_policy = session.fingerprint(data)

    def refresh_links(self):
        if self.link_provider:
            try:
                self.interfaces = self.link_provider()
                self.connection_error = None
            except (OSError,ValueError,subprocess.SubprocessError) as exc:
                self.interfaces = {}
                self.connection_error = str(exc)
                raise OSError('Selected VPN is not ready; browser requests paused') from exc

    def route_choice(self, chosen):
        self.refresh_links()
        return self.interfaces[chosen]

    def observe(self):
        while not self.finished.is_set():
            try:
                try:
                    self.refresh_links()
                except OSError:
                    pass
                self.report('paused' if self.connection_error else 'running')
            except OSError:
                pass  # Missing/stale observation must not be reported as healthy.
            self.finished.wait(2)

    def report(self, phase):
        session.write(self.observation, dict(config_path=str(self.path.resolve()), pid=os.getpid(), phase=phase,
                      lease=time.monotonic()+8, policy_hash=self.last_policy,
                      interfaces=self.interfaces, port=self.server_address[1],
                      message=self.connection_error or 'Proxy process observed; traffic path has not been tested. Rules are read on each new connection.'))

    def server_close(self):
        try:
            if hasattr(self, 'finished') and self.observation_lock is not None:
                self.finished.set()
                self.reporter.join(timeout=3)
                try:
                    self.report('stopped')
                finally:
                    os.close(self.observation_lock)
                    self.observation_lock = None
        finally:
            super().server_close()

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def handle_error(self, request, address):
        # Never log URLs, credentials, or payloads from browser traffic.
        pass


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=config.default_path().with_name('browser.json'))
    parser.add_argument('action', choices=('setup', 'add', 'remove', 'list', 'explain', 'run', 'launch', 'bundles', 'add-bundle'))
    parser.add_argument('names', nargs='*')
    parser.add_argument('--tunnel')
    parser.add_argument('--interface', default='en0')
    parser.add_argument('--port', type=int, default=1088)
    args = parser.parse_args(argv)
    try:
        if args.action == 'setup':
            from .cli import yes
            if args.config.exists():
                raise ValueError('Configuration exists; choose a separate browser config')
            print('Browser mode: VPN by default, listed domains and their subdomains go direct.\nOnly the separate proxied browser is affected. IPv4 TCP ports 80/443; no system-wide kill switch.')
            if yes('Save this browser policy?', False):
                config.write(args.config, dict(schema=1, mode='device', interface='', routing='listed-direct',
                                              on_disconnect='block', subdomains=True, autostart=False, sites=[]))
            return 0
        if args.action == 'bundles':
            for name, (title, domains) in SERVICES.items():
                print(f'{name}: {title}: ' + ', '.join(domains))
            return 0
        if args.action in ('add', 'remove', 'list', 'explain'):
            data = read_policy(args.config)
            if args.action == 'list':
                print('\n'.join(effective_sites(data)) or 'No browser exceptions yet')
            elif args.action == 'explain':
                if not args.names:
                    raise ValueError('Specify hostnames to explain')
                for name in args.names:
                    print(f'{hostname(name)}: {decision(name, data)} (new proxied connections)')
            else:
                if not args.names:
                    raise ValueError('Specify domains or literal IP/CIDR rules')
                from .cli import edit_sites
                targets = {config.target(name) for name in args.names}
                config.write(args.config, edit_sites(data, targets, args.action == 'add'))
                print('Saved browser rules. New proxied connections read the update; existing connections retain their path.')
            return 0
        if args.action == 'add-bundle':
            if not args.names or any(name not in SERVICES for name in args.names):
                raise ValueError('Specify known bundle names; use bundles to list them')
            data = read_policy(args.config)
            if not data['subdomains']:
                raise ValueError('Service starter bundles require subdomains=true')
            data['sites'] = sorted(set(data['sites']) | {domain for name in args.names for domain in SERVICES[name][1]})
            config.write(args.config, data)
            print('Added starter domains. Third-party sign-in/CDN dependencies may need explicit additions; existing connections keep their current path.')
            return 0
        if not args.tunnel:
            raise ValueError('Specify the verified --tunnel interface (utun or ipsec)')
        with Server(args.config, args.interface, args.tunnel, args.port) as server:
            print(f'Browser SOCKS5 proxy: 127.0.0.1:{server.server_address[1]}. No system proxy settings changed.', flush=True)
            if args.action == 'launch':
                from .browser_smoke import chrome_args, SECURE_DNS
                profile = Path.home()/'.local/share/kefir/chrome'
                profile.mkdir(parents=True, mode=0o700, exist_ok=True)
                local_state = profile/'Local State'
                if not local_state.exists():
                    local_state.write_text(json.dumps({'dns_over_https':SECURE_DNS}))
                worker = threading.Thread(target=server.serve_forever, daemon=True)
                worker.start()
                try:
                    print('Opening a separate Kefir Chrome profile. Keep this terminal running; normal browser windows are unaffected.', flush=True)
                    subprocess.run(chrome_args(profile, server.server_address[1], 'example.com', headless=False), check=True)
                finally:
                    server.shutdown()
                    worker.join(timeout=5)
            else:
                server.serve_forever(poll_interval=.2)
        return 0
    except KeyboardInterrupt:
        return 0
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, f'Kefir browser: {exc}\n')


if __name__ == '__main__':
    raise SystemExit(main())
