"""Read-only macOS VPN service identity and active interface discovery."""
import re
import socket
import subprocess


def output(args):
    return subprocess.run(args, capture_output=True, text=True, check=True, timeout=5).stdout


def services(text):
    found = []
    pattern = r'^\*?\s*\(([^)]+)\)\s+([A-Fa-f0-9-]{36})\s+VPN\s+\(([^)]+)\)\s+"([^"]*)"'
    for line in text.splitlines():
        match = re.match(pattern, line)
        if match:
            state, identifier, provider, name = match.groups()
            found.append(dict(id=identifier.upper(), provider=provider, name=name, connected=state=='Connected'))
    return found


def tunnel_interface(text):
    if not text.startswith('Connected\n'):
        raise ValueError('Selected VPN is disconnected')
    # Excluded routes contain more deeply indented physical InterfaceName fields.
    matches = re.findall(r'^    InterfaceName : (utun[0-9]+)\s*$', text, re.MULTILINE)
    if len(set(matches)) != 1:
        raise ValueError('Selected VPN does not expose an unambiguous tunnel interface')
    return matches[0]


def defaults(text):
    tunnels, physical = set(), set()
    for line in text.splitlines():
        fields = line.split()
        if len(fields) >= 4 and fields[0] == 'default':
            if re.fullmatch(r'utun[0-9]+', fields[3]) and 'I' not in fields[2]:
                tunnels.add(fields[3])
            elif re.fullmatch(r'en[0-9]+', fields[3]):
                physical.add(fields[3])
    if len(tunnels) != 1 or len(physical) != 1:
        raise ValueError('Default network routes are missing or ambiguous')
    return next(iter(tunnels)), next(iter(physical))


def discover(tunnel):
    candidates = [x for x in services(output(['/usr/sbin/scutil','--nc','list'])) if x['connected']]
    matching = []
    for candidate in candidates:
        try:
            if tunnel_interface(output(['/usr/sbin/scutil','--nc','status',candidate['id']])) == tunnel:
                matching.append({key:candidate[key] for key in ('id','provider','name')})
        except ValueError:
            continue
    return matching[0] if len(matching) == 1 else None


class PinnedVPN:
    def __init__(self, identity):
        if not isinstance(identity, dict) or not re.fullmatch(r'[A-Fa-f0-9-]{36}', identity.get('id','')):
            raise ValueError('Run kefir setup while the VPN is connected to record its service identity')
        self.identity = dict(identity)

    def __call__(self):
        expected = self.identity
        matches = [x for x in services(output(['/usr/sbin/scutil','--nc','list']))
                   if x['id'] == expected['id'].upper() and x['provider'] == expected['provider']]
        if len(matches) != 1 or not matches[0]['connected']:
            raise ValueError('Waiting for the selected VPN connection')
        tunnel = tunnel_interface(output(['/usr/sbin/scutil','--nc','status',expected['id']]))
        current, physical = defaults(output(['/usr/sbin/netstat','-rn','-f','inet']))
        if current != tunnel:
            raise ValueError('A different VPN owns the default route; requests are paused')
        return {key:(name,socket.if_nametoindex(name)) for key,name in (('vpn',tunnel),('direct',physical))}
