"""Real remote VPN transport check in an isolated disposable Docker container.

This checks the lab endpoint and IPv4 exit, not the macOS client or Kefir backend.
Profiles are read-only mounts. No host networking or Docker socket is needed.
"""
import configparser
import ipaddress
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import time

PROFILES=Path('/profiles')


def run(*args,data=None):
    return subprocess.run(args,input=data,capture_output=True,check=True).stdout


def text(path,value):
    Path(path).write_text(value)
    Path(path).chmod(0o600)


def wireguard():
    parser=configparser.ConfigParser()
    parser.read(PROFILES/'kefir-wireguard.conf')
    endpoint=parser['Peer']['Endpoint'].split(':')[0]
    ipaddress.IPv4Address(endpoint)
    default=json.loads(run('ip','-j','route','show','default'))[0]
    run('ip','route','add',endpoint+'/32','via',default['gateway'],'dev',default['dev'])
    run('ip','link','add','wg-lab','type','wireguard')
    contents='[Interface]\nPrivateKey = '+parser['Interface']['PrivateKey']+'\n\n[Peer]\n'
    for key in ('PublicKey','AllowedIPs','Endpoint','PersistentKeepalive'):
        contents+=key+' = '+parser['Peer'][key]+'\n'
    text('/tmp/wg.conf',contents)
    run('wg','setconf','wg-lab','/tmp/wg.conf')
    run('ip','address','add',parser['Interface']['Address'],'dev','wg-lab')
    run('ip','link','set','wg-lab','up')
    run('ip','route','replace','default','dev','wg-lab')
    return endpoint,None


def openvpn():
    profile=PROFILES/'kefir-openvpn.ovpn'
    endpoint=next(line.split()[1] for line in profile.read_text().splitlines() if line.startswith('remote '))
    log=open('/tmp/openvpn.log','wb')
    process=subprocess.Popen(['openvpn','--config',str(profile),'--auth-nocache'],stdout=log,stderr=log)
    until=time.monotonic()+60
    while time.monotonic()<until:
        content=Path('/tmp/openvpn.log').read_text(errors='replace')
        if 'Initialization Sequence Completed' in content:
            return endpoint,process
        if process.poll() is not None:
            raise RuntimeError('OpenVPN exited: '+content[-1500:])
        time.sleep(.5)
    raise RuntimeError('OpenVPN handshake timed out: '+content[-1500:])


def ikev2():
    profile=plistlib.loads((PROFILES/'kefir-ikev2.mobileconfig').read_bytes())
    payloads=profile['PayloadContent']
    identity=next(p for p in payloads if p['PayloadType']=='com.apple.security.pkcs12')
    ca=next(p for p in payloads if p['PayloadType']=='com.apple.security.root')
    vpn=next(p for p in payloads if p['PayloadType']=='com.apple.vpn.managed')['IKEv2']
    for directory in ('private','x509','x509ca'):
        Path('/etc/swanctl',directory).mkdir(parents=True,exist_ok=True)
    Path('/tmp/client.p12').write_bytes(identity['PayloadContent'])
    text('/tmp/p12-password',identity['Password'])
    run('openssl','pkcs12','-legacy','-in','/tmp/client.p12','-passin','file:/tmp/p12-password','-nocerts','-nodes','-out','/etc/swanctl/private/client.pem')
    run('openssl','pkcs12','-legacy','-in','/tmp/client.p12','-passin','file:/tmp/p12-password','-clcerts','-nokeys','-out','/etc/swanctl/x509/client.pem')
    run('openssl','x509','-inform','DER','-out','/etc/swanctl/x509ca/ca.pem',data=ca['PayloadContent'])
    endpoint=vpn['RemoteAddress']
    text('/etc/swanctl/swanctl.conf',f'''connections {{
 lab {{
  version = 2
  remote_addrs = {endpoint}
  vips = 0.0.0.0
  proposals = aes256-sha256-modp2048
  local {{
   auth = pubkey
   certs = client.pem
   id = @kefir-mac
  }}
  remote {{
   auth = pubkey
   id = @kefir-vpn-lab.invalid
  }}
  children {{
   net {{
    remote_ts = 0.0.0.0/0
    esp_proposals = aes256-sha256
   }}
  }}
 }}
}}
''')
    log=open('/tmp/charon.log','wb')
    process=subprocess.Popen(['/usr/lib/ipsec/charon'],stdout=log,stderr=log)
    for _ in range(40):
        if Path('/var/run/charon.vici').exists(): break
        if process.poll() is not None: raise RuntimeError('charon exited before VICI was ready')
        time.sleep(.25)
    run('swanctl','--load-all')
    result=subprocess.run(['swanctl','--initiate','--child','net','--timeout','45'],capture_output=True,text=True,timeout=55)
    if result.returncode:
        raise RuntimeError('IKEv2 handshake failed: '+(result.stdout+result.stderr)[-2000:])
    return endpoint,process


def main(protocol):
    os.umask(0o077)
    process=None
    try:
        endpoint,process={'wireguard':wireguard,'openvpn':openvpn,'ikev2':ikev2}[protocol]()
        # Docker's private host resolver is unreachable after replacing the
        # container default route. Use the same public DNS as the client profiles.
        text('/etc/resolv.conf','nameserver 1.1.1.1\noptions timeout:2 attempts:2\n')
        actual=None
        for _ in range(3):
            result=subprocess.run(['curl','-q','--silent','--show-error','--fail','--noproxy','*','--ipv4',
                                   '--connect-timeout','5','--max-time','12','https://api.ipify.org'],capture_output=True,text=True,timeout=15)
            if result.returncode==0:
                actual=result.stdout.strip()
                break
            time.sleep(1)
        if actual!=endpoint:
            raise RuntimeError(f'{protocol}: exit mismatch: expected {endpoint}, got {actual}')
        if protocol=='wireguard' and not any(int(line.split()[1]) for line in run('wg','show','wg-lab','latest-handshakes').decode().splitlines()):
            raise RuntimeError('No WireGuard handshake recorded')
        print(json.dumps(dict(protocol=protocol,remote_exit=actual,passed=True,scope='Linux container transport only; macOS/Kefir compatibility unverified')))
    finally:
        if process is not None:
            process.terminate()
            try: process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill();process.wait()


if __name__=='__main__':
    main(sys.argv[1])
