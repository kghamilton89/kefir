"""Real IPv6 TLS requests using Kefir socket selection with Linux binding adapter.

The adapter translates Apple's IPV6_BOUND_IF into Linux SO_BINDTODEVICE. This
cannot prove Apple's socket option works; it exercises the selection/fallback
logic and real interface paths in the disposable namespace.
"""
import http.client
import ipaddress
import json
import socket
import ssl
import sys
from pathlib import Path
sys.path.insert(0, '/root/kefir-code')
from kefir import browser

OriginalSocket = socket.socket

class BoundSocket(OriginalSocket):
    def setsockopt(self, level, option, value):
        if (level,option) in ((socket.IPPROTO_IPV6,125),(socket.IPPROTO_IP,25)):
            return super().setsockopt(socket.SOL_SOCKET,socket.SO_BINDTODEVICE,socket.if_indextoname(value).encode()+b'\0')
        return super().setsockopt(level,option,value)


def main():
    if not socket.gethostname().startswith('kefir-vpn-lab-ipv6-'):
        raise ValueError('Dedicated lab only')
    settings=json.loads(Path('/root/kefir-ipv6-lab/ready.json').read_text())
    host='api64.ipify.org'
    ip=next(r[4][0] for r in socket.getaddrinfo(host,443,socket.AF_INET6,socket.SOCK_STREAM))
    # This explicit route makes the non-default direct path available, as on a
    # real dual-stack LAN; the selected-interface socket must still stay bound.
    import subprocess
    subprocess.run(['ip','-6','route','add',ip+'/128','via','fd42:79::1','dev','lan0','metric','500'],check=True)
    try:
        socket.socket=BoundSocket
        for interface,expected in [('wgtest',settings['vpn_exit6']),('lan0',settings['direct_exit6'])]:
            raw=browser.connect_bound(ip,443,interface,socket.if_nametoindex(interface),True)
            with ssl.create_default_context().wrap_socket(raw,server_hostname=host) as conn:
                conn.sendall(f'GET / HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n'.encode())
                response=http.client.HTTPResponse(conn);response.begin()
                actual=str(ipaddress.ip_address(response.read().decode().strip()))
                if actual!=str(ipaddress.ip_address(expected)):raise RuntimeError('Wrong bound-interface IPv6 exit')
            print('PASS: IPv6 TLS stays on selected '+interface+' path')
    finally:
        socket.socket=OriginalSocket
        subprocess.run(['ip','-6','route','del',ip+'/128','via','fd42:79::1','dev','lan0','metric','500'],check=True)

if __name__=='__main__':main()
