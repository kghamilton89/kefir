"""Provision ONLY a disposable kefir-vpn-lab-* Ubuntu host; never a user's VPN server.

Run as root with the host's public IPv4 argument. Credentials stay under
/root/kefir-vpn-lab; nothing secret is printed. Reprovisioning is refused.
"""
import ipaddress
import json
import os
from pathlib import Path
import plistlib
import secrets
import socket
import subprocess
import sys
import uuid

BASE=Path('/root/kefir-vpn-lab')


def run(*args, data=None):
    return subprocess.run(args,input=data,capture_output=True,check=True).stdout


def write(path,text,mode=0o600):
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(text)
    path.chmod(mode)


def certificate(name,common_name,extensions,ca=False):
    key=BASE/(name+'.key')
    cert=BASE/(name+'.crt')
    run('openssl','genpkey','-algorithm','RSA','-pkeyopt','rsa_keygen_bits:3072','-out',str(key))
    if ca:
        run('openssl','req','-new','-x509','-key',str(key),'-sha256','-days','7','-subj','/CN='+common_name,
            '-addext','basicConstraints=critical,CA:TRUE,pathlen:0',
            '-addext','keyUsage=critical,keyCertSign,cRLSign','-out',str(cert))
    else:
        csr=BASE/(name+'.csr');ext=BASE/(name+'.ext')
        write(ext,extensions)
        run('openssl','req','-new','-key',str(key),'-subj','/CN='+common_name,'-out',str(csr))
        run('openssl','x509','-req','-in',str(csr),'-CA',str(BASE/'ca.crt'),'-CAkey',str(BASE/'ca.key'),
            '-set_serial',str(secrets.randbits(128)),'-days','7','-sha256','-extfile',str(ext),'-out',str(cert))
    return key,cert


def main(address):
    address=str(ipaddress.IPv4Address(address))
    if os.geteuid()!=0 or not socket.gethostname().startswith('kefir-vpn-lab-'):
        raise ValueError('Refusing to provision anything except a dedicated root-owned lab droplet')
    if BASE.exists():
        raise ValueError('Lab credentials already exist; inspect the host instead of overwriting them')
    os.umask(0o077)
    BASE.mkdir(mode=0o700)
    profiles=BASE/'profiles';profiles.mkdir(mode=0o700)
    certificate('ca','Kefir temporary VPN lab CA','',ca=True)
    server_key,server_cert=certificate('server',address,
        f'basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectAltName=IP:{address},DNS:kefir-vpn-lab.invalid\n')
    client_key,client_cert=certificate('mac','kefir-mac',
        'basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=clientAuth\nsubjectAltName=DNS:kefir-mac\n')
    # WireGuard: a single peer, no credentials in stdout.
    server_wg=run('wg','genkey').decode().strip()
    client_wg=run('wg','genkey').decode().strip()
    server_pub=run('wg','pubkey',data=(server_wg+'\n').encode()).decode().strip()
    client_pub=run('wg','pubkey',data=(client_wg+'\n').encode()).decode().strip()
    write('/etc/wireguard/wg0.conf',f'[Interface]\nAddress = 10.78.0.1/24\nListenPort = 51820\nPrivateKey = {server_wg}\n\n[Peer]\nPublicKey = {client_pub}\nAllowedIPs = 10.78.0.2/32\n')
    write(profiles/'kefir-wireguard.conf',f'[Interface]\nPrivateKey = {client_wg}\nAddress = 10.78.0.2/32\nDNS = 1.1.1.1\n\n[Peer]\nPublicKey = {server_pub}\nEndpoint = {address}:51820\nAllowedIPs = 0.0.0.0/0\nPersistentKeepalive = 25\n')
    # OpenVPN: certificate authentication plus encrypted control channel.
    folder=Path('/etc/openvpn/server');folder.mkdir(parents=True,exist_ok=True)
    for name,source in [('ca.crt',BASE/'ca.crt'),('server.crt',server_cert),('server.key',server_key)]:
        write(folder/name,source.read_text())
    run('openvpn','--genkey','secret',str(folder/'tls-crypt.key'))
    write(folder/'kefir.conf','''port 1194
proto udp
dev tun-kefir
topology subnet
server 10.79.0.0 255.255.255.0
ca ca.crt
cert server.crt
key server.key
dh none
tls-crypt tls-crypt.key
tls-version-min 1.2
remote-cert-tls client
data-ciphers AES-256-GCM:AES-128-GCM:CHACHA20-POLY1305
push "redirect-gateway def1"
push "dhcp-option DNS 1.1.1.1"
keepalive 10 60
user nobody
group nogroup
persist-key
persist-tun
verb 3
''')
    profile=f'''client
dev tun
proto udp
remote {address} 1194
resolv-retry infinite
nobind
persist-key
persist-tun
remote-cert-tls server
verify-x509-name {address} name
tls-version-min 1.2
auth-nocache
verb 3
'''
    for tag,source in [('ca',BASE/'ca.crt'),('cert',client_cert),('key',client_key),('tls-crypt',folder/'tls-crypt.key')]:
        profile+=f'<{tag}>\n{source.read_text().strip()}\n</{tag}>\n'
    write(profiles/'kefir-openvpn.ovpn',profile)
    # IKEv2: mutually authenticated certificates; force NAT-T for predictable
    # UDP-only cloud firewall rules. No username/password authentication.
    for name,source in [('x509ca/ca.crt',BASE/'ca.crt'),('x509/server.crt',server_cert),('private/server.key',server_key)]:
        write(Path('/etc/swanctl')/name,source.read_text())
    write('/etc/swanctl/swanctl.conf',f'''connections {{
  kefir {{
    version = 2
    local_addrs = {address}
    remote_addrs = %any
    pools = kefir-pool
    proposals = aes256-sha256-modp2048
    send_cert = always
    fragmentation = yes
    encap = yes
    dpd_delay = 30s
    local {{
      auth = pubkey
      certs = server.crt
      id = @kefir-vpn-lab.invalid
    }}
    remote {{
      auth = pubkey
      id = @kefir-mac
    }}
    children {{
      net {{
        local_ts = 0.0.0.0/0
        esp_proposals = aes256-sha256
        dpd_action = clear
      }}
    }}
  }}
}}
pools {{
  kefir-pool {{
    addrs = 10.80.0.0/24
    dns = 1.1.1.1
  }}
}}
''')
    password=secrets.token_urlsafe(24)
    write(BASE/'p12-password',password)
    run('openssl','pkcs12','-export','-legacy','-inkey',str(client_key),'-in',str(client_cert),
        '-certfile',str(BASE/'ca.crt'),'-name','Kefir lab client','-out',str(BASE/'mac.p12'),'-passout','file:'+str(BASE/'p12-password'))
    ca_der=run('openssl','x509','-in',str(BASE/'ca.crt'),'-outform','DER')
    def payload(kind,name,suffix):
        return dict(PayloadType=kind,PayloadVersion=1,PayloadIdentifier='org.kefir.vpnlab.'+suffix,
                    PayloadUUID=str(uuid.uuid4()).upper(),PayloadDisplayName=name)
    identity=payload('com.apple.security.pkcs12','Kefir lab client identity','identity')
    identity.update(PayloadContent=(BASE/'mac.p12').read_bytes(),Password=password)
    ca=payload('com.apple.security.root','Kefir temporary VPN lab CA','ca')
    ca['PayloadContent']=ca_der
    vpn=payload('com.apple.vpn.managed','Kefir IKEv2 lab','vpn')
    vpn.update(UserDefinedName='Kefir IKEv2 lab',VPNType='IKEv2',IPv4={'OverridePrimary':1},IKEv2=dict(
        RemoteAddress=address,RemoteIdentifier='kefir-vpn-lab.invalid',LocalIdentifier='kefir-mac',
        AuthenticationMethod='Certificate',ExtendedAuthEnabled=0,PayloadCertificateUUID=identity['PayloadUUID'],
        ServerCertificateIssuerCommonName='Kefir temporary VPN lab CA',
        DeadPeerDetectionRate='Medium',DisableMOBIKE=0,DisableRedirect=1,EnableCertificateRevocationCheck=0,
        IKESecurityAssociationParameters=dict(EncryptionAlgorithm='AES-256',IntegrityAlgorithm='SHA2-256',DiffieHellmanGroup=14,LifetimeInMinutes=1440),
        ChildSecurityAssociationParameters=dict(EncryptionAlgorithm='AES-256',IntegrityAlgorithm='SHA2-256',DiffieHellmanGroup=14,LifetimeInMinutes=60)))
    outer=payload('Configuration','Kefir temporary IKEv2 lab','profile')
    outer.update(PayloadScope='User',PayloadRemovalDisallowed=False,PayloadDescription='Temporary VPN test profile: installs a 7-day lab CA and client identity. Remove this profile after testing.',PayloadContent=[ca,identity,vpn])
    (profiles/'kefir-ikev2.mobileconfig').write_bytes(plistlib.dumps(outer))
    # Only this disposable host: dedicated forwarding/NAT table, no input rules
    # or edits to other machines. The cloud firewall restricts public listeners.
    interface=json.loads(run('ip','-j','route','show','default'))[0]['dev']
    if not interface.replace('-','').isalnum():
        raise ValueError('Unexpected egress interface')
    write('/etc/sysctl.d/90-kefir-lab.conf','net.ipv4.ip_forward=1\n')
    run('sysctl','--system')
    rules=f'''table ip kefir_lab {{
 chain forward {{
  type filter hook forward priority 0; policy drop;
  ip saddr {{ 10.78.0.0/24, 10.79.0.0/24, 10.80.0.0/24 }} tcp flags & (syn | rst) == syn tcp option maxseg size > 1200 tcp option maxseg size set 1200
  ip daddr {{ 10.78.0.0/24, 10.79.0.0/24, 10.80.0.0/24 }} tcp flags & (syn | rst) == syn tcp option maxseg size > 1200 tcp option maxseg size set 1200
  ct state established,related accept
  ip saddr {{ 10.78.0.0/24, 10.79.0.0/24, 10.80.0.0/24 }} oifname "{interface}" accept
 }}
 chain postrouting {{
  type nat hook postrouting priority srcnat; policy accept;
  ip saddr {{ 10.78.0.0/24, 10.79.0.0/24, 10.80.0.0/24 }} oifname "{interface}" masquerade
 }}
}}
'''
    write('/etc/kefir-lab.nft',rules)
    run('nft','-c','-f','/etc/kefir-lab.nft')
    run('nft','-f','/etc/kefir-lab.nft')
    write('/etc/systemd/system/kefir-lab-firewall.service','''[Unit]
Description=Kefir disposable VPN lab forwarding
Before=wg-quick@wg0.service openvpn-server@kefir.service strongswan.service
After=network-pre.target
[Service]
Type=oneshot
ExecStart=/usr/sbin/nft -f /etc/kefir-lab.nft
RemainAfterExit=yes
[Install]
WantedBy=multi-user.target
''')
    run('systemctl','daemon-reload')
    run('systemctl','enable','kefir-lab-firewall.service')
    for unit in ['wg-quick@wg0','openvpn-server@kefir','strongswan']:
        run('systemctl','enable','--now',unit)
        run('systemctl','restart',unit)
    run('swanctl','--load-all')
    versions={name:run('dpkg-query','-W','-f=${Version}',name).decode() for name in ('wireguard-tools','openvpn','strongswan-swanctl')}
    write(BASE/'ready.json',json.dumps(dict(public_ip=address,versions=versions,profiles=[p.name for p in profiles.iterdir()]),indent=2))
    print('VPN lab provisioned; three credential-bearing profiles stored privately. No client compatibility claim yet.')


if __name__=='__main__':
    main(sys.argv[1])
