"""Dual-stack WireGuard and isolated IPv6 paths on a disposable lab host only."""
import ipaddress
import json
import os
from pathlib import Path
import socket
import subprocess
import sys

BASE = Path('/root/kefir-ipv6-lab')


def run(*args, data=None):
    return subprocess.check_output(args, input=data, text=True)


def write(path, value):
    Path(path).write_text(value)
    Path(path).chmod(0o600)


def keypair(name):
    key = run('wg', 'genkey').strip()
    public = run('wg', 'pubkey', data=key+'\n').strip()
    write(BASE/(name+'.key'), key+'\n')
    return key, public


def main(v4, v6):
    if os.geteuid() != 0 or not socket.gethostname().startswith('kefir-vpn-lab-ipv6-'):
        raise ValueError('Dedicated IPv6 lab host required')
    if BASE.exists():
        raise ValueError('Already provisioned; refusing overwrite')
    os.umask(0o077)
    BASE.mkdir(mode=0o700)
    v4 = str(ipaddress.IPv4Address(v4))
    v6 = str(ipaddress.IPv6Address(v6))
    direct6 = str(ipaddress.IPv6Address(int(ipaddress.IPv6Address(v6))+1))
    interface = json.loads(run('ip','-j','route','show','default'))[0]['dev']
    if not interface.isalnum(): raise ValueError('Unexpected interface')
    server_key, server_pub = keypair('server')
    client_key, client_pub = keypair('namespace')
    mac_key, mac_pub = keypair('mac')
    write('/etc/wireguard/wg0.conf', f'''[Interface]
Address = 10.78.0.1/24, fd42:78::1/64
ListenPort = 51820
PrivateKey = {server_key}
MTU = 1280
[Peer]
PublicKey = {client_pub}
AllowedIPs = 10.78.0.2/32, fd42:78::2/128
[Peer]
PublicKey = {mac_pub}
AllowedIPs = 10.78.0.3/32, fd42:78::3/128
''')
    write(BASE/'kefir-ipv6.conf', f'''[Interface]
PrivateKey = {mac_key}
Address = 10.78.0.3/32, fd42:78::3/128
DNS = 1.1.1.1
MTU = 1280
[Peer]
PublicKey = {server_pub}
Endpoint = {v4}:51820
AllowedIPs = 0.0.0.0/0, ::/0
PersistentKeepalive = 25
''')
    write(BASE/'namespace.conf', f'''[Interface]
PrivateKey = {client_key}
[Peer]
PublicKey = {server_pub}
Endpoint = 127.0.0.1:51820
AllowedIPs = 0.0.0.0/0, ::/0
PersistentKeepalive = 15
''')
    run('sysctl','-w','net.ipv4.ip_forward=1','net.ipv6.conf.all.forwarding=1')
    run('ip','-6','addr','add',direct6+'/64','dev',interface)
    rules=f'''table inet kefir_v6_lab {{
 chain forward {{
  type filter hook forward priority 0; policy drop;
  ct state established,related accept
  iifname {{ "wg0", "lab0" }} oifname "{interface}" accept
 }}
 chain postrouting {{
  type nat hook postrouting priority srcnat; policy accept;
  ip saddr {{ 10.78.0.0/24, 10.90.0.0/24 }} oifname "{interface}" masquerade
  ip6 saddr fd42:78::/64 oifname "{interface}" snat ip6 to {v6}
  ip6 saddr fd42:79::/64 oifname "{interface}" snat ip6 to {direct6}
 }}
}}
'''
    write(BASE/'lab.nft',rules)
    run('nft','-c','-f',str(BASE/'lab.nft'));run('nft','-f',str(BASE/'lab.nft'))
    run('wg-quick','up','wg0')
    run('ip','netns','add','kefir-v6')
    run('ip','link','add','lab0','type','veth','peer','name','lan0')
    run('ip','link','set','lan0','netns','kefir-v6')
    for address in ('10.90.0.1/24','fd42:79::1/64'):
        run('ip','addr','add',address,'dev','lab0')
    run('ip','link','set','lab0','up')
    ns=['ip','netns','exec','kefir-v6']
    for address in ('10.90.0.2/24','fd42:79::2/64'):
        run(*ns,'ip','addr','add',address,'dev','lan0')
    run(*ns,'ip','link','set','lan0','up');run(*ns,'ip','link','set','lo','up')
    # Create the WireGuard UDP socket in the host namespace; move only the interface.
    run('ip','link','add','wgtest','type','wireguard')
    run('wg','setconf','wgtest',str(BASE/'namespace.conf'))
    run('ip','link','set','wgtest','netns','kefir-v6')
    for address in ('10.78.0.2/32','fd42:78::2/128'):
        run(*ns,'ip','addr','add',address,'dev','wgtest')
    run(*ns,'ip','link','set','wgtest','mtu','1280','up')
    run(*ns,'ip','route','add','default','dev','wgtest')
    run(*ns,'ip','-6','route','add','default','dev','wgtest')
    resolver=Path('/etc/netns/kefir-v6');resolver.mkdir(parents=True)
    write(resolver/'resolv.conf','nameserver 1.1.1.1\n')
    write(BASE/'ready.json',json.dumps(dict(vpn_exit6=v6,direct_exit6=direct6,public_ip=v4)))
    print('Dual-stack lab ready; credentials remain private.')


if __name__ == '__main__': main(*sys.argv[1:])
