"""Run packet-path tests in temporary Linux namespaces inside a container.

No host networking, host /etc, Docker socket, or VPN credentials are mounted.
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import sys
import uuid
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kefir.linux import command


def main():
    if not Path("/.dockerenv").exists():
        raise SystemExit("Run this lab in the documented disposable Docker container")
    prefix = "kf" + uuid.uuid4().hex[:6]
    client, server, lan = [prefix + x for x in ("c", "s", "l")]
    names = []
    dns = None
    awg = os.environ.get("KEFIR_LAB_PROTOCOL") == "awg"
    tool = "awg" if awg else "wg"
    server_if = "awgs" if awg else "wg0"
    try:
        for name in (client, server, lan):
            command(["ip", "netns", "add", name])
            names.append(name)
            command(["ip", "-n", name, "link", "set", "lo", "up"])
        def ns(name, *args, **kwargs):
            return command(["ip", "netns", "exec", name, *args], **kwargs)
        command(["ip", "link", "add", "cwan", "type", "veth", "peer", "name", "swan"])
        command(["ip", "link", "set", "cwan", "netns", client])
        command(["ip", "link", "set", "swan", "netns", server])
        command(["ip", "link", "add", "clan", "type", "veth", "peer", "name", "lwan"])
        command(["ip", "link", "set", "clan", "netns", client])
        command(["ip", "link", "set", "lwan", "netns", lan])
        for name, interface, address, ipv6 in (
            (client, "cwan", "192.0.2.2/24", "2001:db8:1::2/64"),
            (server, "swan", "192.0.2.1/24", "2001:db8:1::1/64"),
            (client, "clan", "10.44.0.1/24", "fd44::1/64"),
            (lan, "lwan", "10.44.0.2/24", "fd44::2/64"),
        ):
            ns(name, "ip", "addr", "add", address, "dev", interface)
            ns(name, "ip", "-6", "addr", "add", ipv6, "dev", interface, "nodad")
            ns(name, "ip", "link", "set", interface, "up")
        ns(client, "ip", "route", "add", "default", "via", "192.0.2.1")
        ns(client, "ip", "-6", "route", "add", "default", "via", "2001:db8:1::1")
        ns(lan, "ip", "route", "add", "default", "via", "10.44.0.1")
        ns(lan, "ip", "-6", "route", "add", "default", "via", "fd44::1")
        ns(server, "ip", "route", "add", "10.44.0.0/24", "via", "192.0.2.2")
        ns(server, "ip", "-6", "route", "add", "fd44::/64", "via", "2001:db8:1::2")
        for address in ("198.18.0.10/32", "198.18.0.20/32", "198.18.0.53/32", "198.18.0.99/32"):
            ns(server, "ip", "addr", "add", address, "dev", "lo")
        for address in ("2001:db8:100::10/128", "2001:db8:100::20/128", "2001:db8:100::99/128"):
            ns(server, "ip", "-6", "addr", "add", address, "dev", "lo", "nodad")
        ns(client, "sysctl", "-qw", "net.ipv4.ip_forward=1", "net.ipv6.conf.all.forwarding=1")
        ns(client, "sysctl", "-qw", "net.ipv4.conf.all.rp_filter=0", "net.ipv4.conf.cwan.rp_filter=0")
        with tempfile.TemporaryDirectory(prefix="kefir-lab-") as tmp:
            directory = Path(tmp)
            keys = {}
            for name in (client, server):
                private = command([tool, "genkey"]).stdout
                keys[name] = command([tool, "pubkey"], text=private).stdout.strip()
                keyfile = directory / name
                keyfile.write_text(private)
                keyfile.chmod(0o600)
                interface = "wg0" if name == client else server_if
                if awg:
                    subprocess.Popen(["ip", "netns", "exec", name, "amneziawg-go", "-f", interface],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    for _ in range(100):
                        if ns(name, tool, "show", interface, "fwmark", check=False).returncode == 0:
                            break
                        time.sleep(0.05)
                    else:
                        raise RuntimeError("AmneziaWG interface failed to start")
                else:
                    ns(name, "ip", "link", "add", interface, "type", "wireguard")
                ns(name, tool, "set", interface, "private-key", str(keyfile), "listen-port", "51820")
                if awg:
                    ns(name, tool, "set", interface, "jc", "4", "jmin", "40", "jmax", "70",
                       "s1", "50", "s2", "60", "h1", "111111", "h2", "222222", "h3", "333333", "h4", "444444")
            ns(client, tool, "set", "wg0", "peer", keys[server], "allowed-ips", "0.0.0.0/0,::/0", "endpoint", "192.0.2.1:51820")
            ns(server, tool, "set", server_if, "peer", keys[client], "allowed-ips", "10.99.0.2/32,fd99::2/128")
            for name, address, ipv6 in ((client, "10.99.0.2/32", "fd99::2/128"), (server, "10.99.0.1/32", "fd99::1/128")):
                interface = "wg0" if name == client else server_if
                ns(name, "ip", "addr", "add", address, "dev", interface)
                ns(name, "ip", "-6", "addr", "add", ipv6, "dev", interface, "nodad")
                ns(name, "ip", "link", "set", interface, "up")
            ns(server, "ip", "route", "add", "10.99.0.2/32", "dev", server_if)
            ns(server, "ip", "-6", "route", "add", "fd99::2/128", "dev", server_if)
            ns(server, "nft", "-f", "-", text='''table inet observations {
              counter direct4 {}
              counter tunnel4 {}
              counter direct6 {}
              counter tunnel6 {}
              chain input { type filter hook input priority 0; policy accept;
                iifname "swan" ip protocol icmp ip daddr {198.18.0.10,198.18.0.20} counter name direct4
                iifname "wg0" ip protocol icmp ip daddr {198.18.0.10,198.18.0.20} counter name tunnel4
                iifname "swan" meta l4proto ipv6-icmp ip6 daddr {2001:db8:100::10,2001:db8:100::20} counter name direct6
                iifname "wg0" meta l4proto ipv6-icmp ip6 daddr {2001:db8:100::10,2001:db8:100::20} counter name tunnel6
              }
            }'''.replace('iifname "wg0"', f'iifname "{server_if}"'))
            if os.environ.get('KEFIR_LAB_MULTI'):
                second_server = 'awgs1' if awg else 'wg1'
                second_keys = {}
                for name, interface in ((client, 'wg1'), (server, second_server)):
                    private = command([tool, 'genkey']).stdout
                    second_keys[name] = command([tool, 'pubkey'], text=private).stdout.strip()
                    keyfile = directory/(name+'-second')
                    keyfile.write_text(private)
                    keyfile.chmod(0o600)
                    if awg:
                        subprocess.Popen(['ip','netns','exec',name,'amneziawg-go','-f',interface],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        for _ in range(100):
                            if ns(name, tool, 'show', interface, 'fwmark', check=False).returncode == 0:
                                break
                            time.sleep(.05)
                    else:
                        ns(name, 'ip', 'link', 'add', interface, 'type', 'wireguard')
                    ns(name, tool, 'set', interface, 'private-key', str(keyfile), 'listen-port', '51821')
                    if awg:
                        ns(name, tool, 'set', interface, 'jc','4','jmin','40','jmax','70',
                           's1','50','s2','60','h1','111111','h2','222222','h3','333333','h4','444444')
                ns(client, tool, 'set', 'wg1', 'peer', second_keys[server], 'allowed-ips','0.0.0.0/0,::/0','endpoint','192.0.2.1:51821')
                ns(server, tool, 'set', second_server, 'peer', second_keys[client], 'allowed-ips','10.98.0.2/32,fd98::2/128')
                for name, interface, v4, v6 in ((client,'wg1','10.98.0.2/32','fd98::2/128'),
                                               (server,second_server,'10.98.0.1/32','fd98::1/128')):
                    ns(name,'ip','addr','add',v4,'dev',interface)
                    ns(name,'ip','-6','addr','add',v6,'dev',interface,'nodad')
                    ns(name,'ip','link','set',interface,'up')
                ns(server,'ip','route','add','10.98.0.2/32','dev',second_server)
                ns(server,'ip','-6','route','add','fd98::2/128','dev',second_server)
                for address in ('198.18.0.30/32','198.18.0.54/32'):
                    ns(server,'ip','addr','add',address,'dev','lo')
                ns(server,'ip','-6','addr','add','2001:db8:100::30/128','dev','lo','nodad')
                ns(server,'nft','-f','-',text=f'''table inet multi_observations {{
                 counter direct4 {{}}
                 counter a4 {{}}
                 counter b4 {{}}
                 counter direct6 {{}}
                 counter a6 {{}}
                 counter b6 {{}}
                 chain input {{ type filter hook input priority 0; policy accept;
                  iifname "swan" ip protocol icmp ip daddr {{198.18.0.10,198.18.0.20,198.18.0.30}} counter name direct4
                  iifname "{server_if}" ip protocol icmp ip daddr {{198.18.0.10,198.18.0.20,198.18.0.30}} counter name a4
                  iifname "{second_server}" ip protocol icmp ip daddr {{198.18.0.10,198.18.0.20,198.18.0.30}} counter name b4
                  iifname "swan" meta l4proto ipv6-icmp ip6 daddr {{2001:db8:100::10,2001:db8:100::20,2001:db8:100::30}} counter name direct6
                  iifname "{server_if}" meta l4proto ipv6-icmp ip6 daddr {{2001:db8:100::10,2001:db8:100::20,2001:db8:100::30}} counter name a6
                  iifname "{second_server}" meta l4proto ipv6-icmp ip6 daddr {{2001:db8:100::10,2001:db8:100::20,2001:db8:100::30}} counter name b6
                 }}
                }}''')
            # Sentinel verifies rollback never touches unrelated firewall rules.
            ns(client, "nft", "add", "table", "inet", "sentinel")
            dns_config = directory / "upstream.conf"
            dns_config.write_text(f"port=53\nno-resolv\nno-hosts\nuser=root\nbind-interfaces\ninterface=swan\ninterface={server_if}\ninterface=lo\n"
                                  "address=/selected.test/198.18.0.10\naddress=/selected.test/2001:db8:100::10\n"
                                  "address=/direct.test/198.18.0.20\naddress=/direct.test/2001:db8:100::20\n")
            if os.environ.get('KEFIR_LAB_MULTI'):
                with dns_config.open('a') as stream:
                    stream.write(f'interface={second_server}\naddress=/conflict.test/198.18.0.10\n')
            dns = subprocess.Popen(["ip", "netns", "exec", server, "dnsmasq", "--keep-in-foreground", f"--conf-file={dns_config}"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            env = os.environ.copy()
            env.update(KEFIR_LAB_SERVER=server, KEFIR_LAB_LAN=lan, KEFIR_LAB_CLIENT=client, KEFIR_LAB_TMP=str(directory))
            tests = [os.environ["KEFIR_LAB_TEST"]] if os.environ.get("KEFIR_LAB_TEST") else []
            result = subprocess.run(["ip", "netns", "exec", client, "python3", "lab/multi_scenarios.py" if os.environ.get("KEFIR_LAB_MULTI") else "lab/scenarios.py", *tests], env=env)
            return result.returncode
    finally:
        if dns:
            dns.terminate()
            dns.wait(timeout=5)
        for name in reversed(names):
            # Terminate any helper left by a failed test, then release the namespace.
            pids = command(["ip", "netns", "pids", name], check=False).stdout.split()
            for pid in pids:
                subprocess.run(["/bin/kill", "-TERM", pid], check=False, timeout=5, capture_output=True)
            command(["ip", "netns", "del", name], check=False)


if __name__ == "__main__":
    raise SystemExit(main())
