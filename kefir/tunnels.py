"""Named outbound tunnel policy. No credentials or tunnel creation."""
import ipaddress
import re
from .config import target

MAX_TUNNELS = 8


def validate(data):
    tunnels = data.get('tunnels')
    if not isinstance(tunnels, dict) or not 1 <= len(tunnels) <= MAX_TUNNELS:
        raise ValueError('Configure between one and eight named tunnels')
    if data.get('backend') or data['routing'] != 'listed-vpn' or data['sites'] or data.get('presets') or data['autostart']:
        raise ValueError('Named tunnels require Linux listed-vpn mode, no legacy sites/presets, and foreground operation')
    normalized = {}
    interfaces, resolvers = set(), set()
    for name, spec in tunnels.items():
        if not isinstance(name, str) or not re.fullmatch(r'[a-z][a-z0-9-]{0,23}', name) or not isinstance(spec, dict):
            raise ValueError('Tunnel names must start with a lowercase letter and contain at most 24 letters, digits or hyphens')
        interface = spec.get('interface')
        if not isinstance(interface, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,14}', interface):
            raise ValueError('Each tunnel needs a valid interface')
        if interface in interfaces:
            raise ValueError('Each named tunnel must use a different interface')
        interfaces.add(interface)
        result = dict(interface=interface, on_disconnect=spec.get('on_disconnect', 'block'))
        if result['on_disconnect'] not in ('block', 'direct'):
            raise ValueError('Tunnel disconnect policy must be block or direct')
        for key, family in (('dns', None), ('probe', 4), ('probe6', 6)):
            value = spec.get(key)
            if key == 'probe6' and value is None:
                continue
            try:
                address = ipaddress.ip_address(value)
            except ValueError as exc:
                raise ValueError(f'Tunnel {name} needs a valid {key} address') from exc
            if getattr(address, 'scope_id', None) or (family and address.version != family):
                raise ValueError(f'Invalid {key} address family or scope')
            result[key] = str(address)
        if result['dns'] in resolvers:
            raise ValueError('Each tunnel needs a different DNS upstream address to keep DNS paths unambiguous')
        resolvers.add(result['dns'])
        normalized[name] = result
    routes = data.get('routes', {})
    if not isinstance(routes, dict) or len(routes) > 1024:
        raise ValueError('routes must map at most 1024 destinations to tunnel names')
    mapped = {}
    for entry, name in routes.items():
        if not isinstance(entry, str) or not isinstance(name, str) or name not in normalized:
            raise ValueError(f'Unknown destination tunnel: {name}')
        entry = target(entry)
        if entry in mapped and mapped[entry] != name:
            raise ValueError('A destination cannot select two tunnels')
        mapped[entry] = name
    entries = list(mapped)
    for i, entry in enumerate(entries):
        for other in entries[i+1:]:
            if mapped[entry] == mapped[other]:
                continue
            if '/' in entry and '/' in other:
                a, b = ipaddress.ip_network(entry), ipaddress.ip_network(other)
                conflict = a.version == b.version and a.overlaps(b)
            else:
                conflict = data['subdomains'] and (entry.endswith('.'+other) or other.endswith('.'+entry))
            if conflict:
                raise ValueError(f'Overlapping destinations select different tunnels: {entry}, {other}')
    return dict(data, tunnels=normalized, routes=dict(sorted(mapped.items())))


def initial():
    return dict(schema=1, mode='device', interface='', routing='listed-vpn', subdomains=True,
                on_disconnect='block', autostart=False, sites=[], routes={})
