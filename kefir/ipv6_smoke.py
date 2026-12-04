"""Read-only Mac IPv6 VPN/browser socket acceptance; does not change routes."""
import argparse
import http.client
import ipaddress
import json
import platform
import socket
import ssl

from .browser import connect_bound
from .connection import PinnedVPN
from .detect import inspect
from .ipv6 import native_ipv6
from .macos import physical_ipv6_gateway
from .macos_trial import route


def fetch(address, interface, index):
    host='api64.ipify.org'
    raw=connect_bound(address,443,interface,index,dual_stack=True)
    try:
        with ssl.create_default_context().wrap_socket(raw,server_hostname=host) as conn:
            if not native_ipv6(conn.getpeername()[0]) or not native_ipv6(conn.getsockname()[0],False):
                raise ValueError('Connection did not use actual IPv6')
            conn.sendall(f'GET / HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n'.encode())
            response=http.client.HTTPResponse(conn);response.begin()
            if response.status!=200:raise ValueError('IPv6 exit endpoint returned an error')
            exit_ip=response.read(256).decode().strip()
            if not native_ipv6(exit_ip):raise ValueError('Endpoint did not observe a public IPv6 exit')
            return str(ipaddress.IPv6Address(exit_ip))
    finally:
        raw.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--expected-exit',required=True,help='Expected lab VPN IPv6 exit address')
    args=parser.parse_args()
    if platform.system()!='Darwin':raise ValueError('This acceptance command requires macOS')
    expected=str(ipaddress.IPv6Address(args.expected_exit))
    env=inspect();identity=env.get('vpn_service')
    links=PinnedVPN(identity)()
    addresses=sorted({r[4][0] for r in socket.getaddrinfo('api64.ipify.org',443,socket.AF_INET6,socket.SOCK_STREAM) if native_ipv6(r[4][0])})
    if not addresses:raise ValueError('No real public IPv6 endpoint resolved; mapped IPv4 is not sufficient')
    target=addresses[0]
    if route(target,family=6).get('interface')!=links['vpn'][0]:raise ValueError('IPv6 destination does not use the selected VPN')
    observed=fetch(target,*links['vpn'])
    if observed!=expected:raise ValueError('IPv6 VPN exit does not match the lab')
    report=dict(vpn_ipv6='passed',bound_browser_ipv6='passed',vpn_exit=observed,direct_ipv6='not-tested',device_routes='not-tested',network_changed=False)
    try:
        physical_ipv6_gateway(links['direct'][0])
    except (OSError,ValueError,RuntimeError):
        report['direct_reason']='No verified physical IPv6 gateway; direct IPv6 cannot be established on this network'
    else:
        direct=fetch(target,*links['direct'])
        if direct==observed:raise ValueError('Direct and VPN IPv6 exits did not differ')
        report.update(direct_ipv6='passed',direct_exit=direct)
    print(json.dumps(report,indent=2))
    print('This checks real interface-bound IPv6 sockets. Privileged macOS IPv6 route changes, reconnect and crash cleanup require separate acceptance.')


if __name__=='__main__':main()
