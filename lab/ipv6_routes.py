"""Exercise Kefir's route journal/reconciler against real Linux IPv6 paths.

A lab-only command adapter translates macOS route operations to Linux iproute2.
This tests shared ownership/recovery logic, NOT macOS kernel command acceptance.
Run inside the disposable kefir-v6 namespace. Never on a normal client.
"""
import ipaddress
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, '/root/kefir-code')
from kefir import macos


def run(*args):
    return subprocess.check_output(args, text=True, timeout=15)


def lookup(ip):
    rows=json.loads(run('ip','-6','-j','route','get',ip))
    row=rows[0]
    exact=json.loads(run('ip','-6','-j','route','show','exact',ip+'/128'))
    return dict(destination=ip if exact else 'default', gateway=row.get('gateway',''),
                interface=row['dev'],flags='<HOST,STATIC,GATEWAY>' if exact and exact[0].get('protocol')=='static' else '')


def mutate(args):
    action=args[2];ip,gateway=args[-2:]
    if '-inet6' not in args or not ipaddress.ip_address(ip).is_global:
        raise ValueError('Only public IPv6 routes in this isolated test')
    return run('ip','-6','route',action,ip+'/128','via',gateway,'dev','lan0','proto','static')


def adapt(directory):
    macos.current_route=lookup
    macos.command=mutate
    macos.RUNTIME=directory
    macos.runtime=lambda:None


def fetch(host, ip):
    value=run('curl','-q','-6','--noproxy','*','-fsS','--connect-timeout','4','--max-time','8',
              '--resolve',f'{host}:443:[{ip}]','https://'+host+'/').strip()
    address=ipaddress.ip_address(value)
    if address.version!=6 or address.ipv4_mapped:
        raise ValueError('Not actual IPv6 egress')
    return str(address)


def resolve(host):
    return sorted({r[4][0] for r in socket.getaddrinfo(host,443,socket.AF_INET6,socket.SOCK_STREAM)})[0]


def main():
    if not socket.gethostname().startswith('kefir-vpn-lab-ipv6-') or os.geteuid()!=0:
        raise ValueError('Dedicated lab only')
    if len(sys.argv)>1:
        directory=Path(sys.argv[2]);adapt(directory)
        if sys.argv[1]=='watchdog':
            macos.watchdog();return
        state=dict(routes={},phase='running',lease=time.monotonic()+4,pid=os.getpid())
        macos.Routes(directory,state).reconcile({sys.argv[3]},'','lan0','wgtest','fd42:79::1')
        (directory/'worker-ready').touch()
        signal.pause();return
    settings=json.loads(Path('/root/kefir-ipv6-lab/ready.json').read_text())
    vpn=str(ipaddress.ip_address(settings['vpn_exit6']));direct=str(ipaddress.ip_address(settings['direct_exit6']))
    host,control='api64.ipify.org','ipv6.icanhazip.com'
    target,control_ip=resolve(host),resolve(control)
    if target==control_ip:raise ValueError('Need distinct destinations')
    results=[]
    with tempfile.TemporaryDirectory(prefix='kefir-v6-') as tmp:
        directory=Path(tmp);adapt(directory)
        if fetch(host,target)!=vpn or fetch(control,control_ip)!=vpn:raise ValueError('Baseline mismatch')
        results.append('native IPv6 VPN baseline')
        state=dict(routes={},phase='running',lease=time.monotonic()+45,pid=os.getpid())
        manager=macos.Routes(directory,state)
        try:
            manager.reconcile({target},'','lan0','wgtest','fd42:79::1')
            if fetch(host,target)!=direct or fetch(control,control_ip)!=vpn:raise ValueError('Split mismatch')
            results.append('real IPv6 direct exception and VPN control')
            manager.reconcile(set(),'','lan0','wgtest')
            if fetch(host,target)!=vpn:raise ValueError('Removal failed')
            results.append('live IPv6 removal restored VPN')
            manager.reconcile({target},'','lan0','wgtest','fd42:79::1')
            if fetch(host,target)!=direct:raise ValueError('Re-add failed')
            results.append('live IPv6 addition restored direct')
        finally:
            manager.clear()
        worker=subprocess.Popen([sys.executable,__file__,'worker',tmp,target])
        watchdog=None
        try:
            until=time.monotonic()+10
            while not (directory/'worker-ready').exists():
                if worker.poll() is not None or time.monotonic()>until:raise RuntimeError('Worker did not install route')
                time.sleep(.1)
            watchdog=subprocess.Popen([sys.executable,__file__,'watchdog',tmp])
            worker.kill();worker.wait(timeout=5)
            watchdog.wait(timeout=15)
            if watchdog.returncode or fetch(host,target)!=vpn:raise RuntimeError('Watchdog recovery failed')
            results.append('SIGKILL followed by independent watchdog IPv6 cleanup and restored HTTPS VPN exit')
        finally:
            for child in (worker,watchdog):
                if child and child.poll() is None:child.kill();child.wait()
            if (directory/'state.json').exists():
                macos.Routes(directory,json.loads((directory/'state.json').read_text())).clear()
    print(json.dumps(dict(passed=results,limitation='Linux command adapter; macOS kernel, physical Mac IPv6 and browser IPv6 not established'),indent=2))


if __name__=='__main__':main()
