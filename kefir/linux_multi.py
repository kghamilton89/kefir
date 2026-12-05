"""Linux destination routing over independently monitored outbound tunnels."""
import ipaddress
from . import linux
from .config import validate

MASK = linux.MARK | 0x00ff0000


class MultiEngine(linux.Engine):
    def __init__(self, policy, directory, options=None):
        policy = validate(policy)
        options = options or linux.Options()
        self.children = []
        for slot, (name, spec) in enumerate(sorted(policy['tunnels'].items())):
            child_policy = {k: v for k, v in policy.items() if k not in ('tunnels', 'routes')}
            child_policy.update(interface=spec['interface'], mode='gateway' if policy['mode']=='gateway' else 'device',
                                sites=[entry for entry, via in policy['routes'].items() if via == name],
                                on_disconnect=spec['on_disconnect'])
            child_options = linux.Options(dns_direct=options.dns_direct, dns_vpn=spec['dns'], probe=spec['probe'],
                                          probe6=spec.get('probe6'), interval=options.interval,
                                          lan=options.lan, bypass=options.bypass)
            child = linux.Engine(child_policy, directory, child_options)
            child.table, child.priority = linux.TABLE+slot, linux.PRIORITY+slot
            child.mark, child.mask = linux.MARK | (slot << 16), MASK
            child.name, child.slot = name, slot
            self.children.append(child)
        first = self.children[0]
        super().__init__(first.policy, directory, first.options)
        self.policy = policy

    @property
    def fail_closed(self):
        return any(child.fail_closed for child in self.children)

    def preflight(self):
        for child in self.children:
            child.preflight()
            if child.original_mark & MASK:
                raise ValueError('Tunnel mark overlaps reserved multi-tunnel bits')
        # Each tunnel's resolver must stay outside every preserved local network.
        locals4 = set(x for c in self.children for x in c.local4)
        locals6 = set(x for c in self.children for x in c.local6)
        for child in self.children:
            address = ipaddress.ip_address(child.options.dns_vpn)
            if any(address in ipaddress.ip_network(x) for x in (locals4 if address.version==4 else locals6)):
                raise ValueError('Tunnel DNS overlaps a local or management bypass network')
        self.local4, self.local6 = sorted(locals4), sorted(locals6)

    def resources(self):
        return dict(token=self.token, tunnels=[dict(interface=c.interface, wg=c.wg,
                    original_mark=c.original_mark) for c in self.children])

    def install_routes(self):
        for child in self.children:
            child.install_routes()

    def check_initial(self):
        # One unhealthy exit must not disable healthy exits. Failed families keep
        # their own block/direct policy; health is retried on the next cycle.
        self.reconcile()

    def route(self, family, connected):
        for child in self.children:
            child.route(family, connected)

    def reconcile(self):
        for child in self.children:
            child.dns = self.dns
            child.reconcile()

    def dns_config(self):
        from .linux_live import domain_set
        lines = [f'port={linux.DNS_PORT}', 'no-resolv', 'no-hosts', 'cache-size=0', 'bind-interfaces',
                 'user=nobody', 'interface=lo', 'pid-file=', f'server={self.options.dns_direct}']
        lines += [f'interface={x}' for x in self.options.lan]
        for child in self.children:
            for domain in child.selected()[0]:
                pattern = domain if self.policy['subdomains'] else '='+domain
                lines += [f'server=/{pattern}/{child.options.dns_vpn}',
                          f'nftset=/{pattern}/4#inet#kefir#t{child.slot}dns4,6#inet#kefir#t{child.slot}dns6,4#inet#kefir#{domain_set(domain,4)},6#inet#kefir#{domain_set(domain,6)}']
        return '\n'.join(lines)+'\n'

    def nft_config(self):
        from .linux_live import declarations
        sets, classify, guard, nat = [], [], [], []
        for child in self.children:
            for family, values in zip((4, 6), child.selected()[1:]):
                elements = 'elements = { '+', '.join(values)+' };' if values else ''
                sets += [f'set t{child.slot}static{family} {{ type ipv{family}_addr; flags interval; auto-merge; {elements} }}',
                         f'set t{child.slot}dns{family} {{ type ipv{family}_addr; }}']
        # Exempt outer WireGuard transport and explicitly marked health probes.
        classify += [f'meta mark & {linux.BYPASS} != 0 return', f'meta mark & {MASK} != 0 return']
        for selector, local in (('ip', self.local4), ('ip6', self.local6)):
            classify.append(f'{selector} daddr {{ {", ".join(local)} }} return')
        for address, mark in [(self.options.dns_direct, None), *[(c.options.dns_vpn, c.mark) for c in self.children]]:
            selector = 'ip6' if ipaddress.ip_address(address).version==6 else 'ip'
            classify.append(f'{selector} daddr {address} '+(f'meta mark set {mark} return' if mark else 'return'))
        # Dynamic DNS can reveal shared addresses even when the saved rules do
        # not overlap. Drop ambiguous traffic rather than pick the wrong exit.
        for index, child in enumerate(self.children):
            for other in self.children[index+1:]:
                for family, selector in ((4, 'ip'), (6, 'ip6')):
                    for first in ('static', 'dns'):
                        for second in ('static', 'dns'):
                            classify.append(f'{selector} daddr @t{child.slot}{first}{family} {selector} daddr @t{other.slot}{second}{family} drop')
        for child in self.children:
            for family, selector in ((4, 'ip'), (6, 'ip6')):
                for kind in ('static', 'dns'):
                    classify.append(f'{selector} daddr @t{child.slot}{kind}{family} meta mark set {child.mark} return')
            if child.fail_closed:
                guard.append(f'meta mark & {MASK} == {child.mark} oifname != "{child.interface}" drop')
            nat.append(f'meta mark & {MASK} == {child.mark} oifname "{child.interface}" masquerade')
        lan = ', '.join('"'+x+'"' for x in self.options.lan)
        sets_text = '\n '.join(sets)
        return f'''create table inet kefir
table inet kefir {{
 comment "{self.token}"
 chain owner_{self.token.removeprefix('kefir-')} {{}}
 {sets_text}
 {declarations(self)}
 chain classify {{ {'; '.join(classify)}; }}
 chain output_mark {{ type route hook output priority mangle; policy accept;
  meta skuid != {self.uid} meta l4proto {{ tcp, udp }} th dport 53 return
  jump classify
 }}
 chain input_mark {{ type filter hook prerouting priority mangle; policy accept;
  meta l4proto {{ tcp, udp }} th dport 53 return
  {f'iifname {{ {lan} }} jump classify;' if lan else ''}
 }}
 chain egress_guard {{ type filter hook postrouting priority 110; policy accept; {'; '.join(guard)}{';' if guard else ''} }}
 chain dns_output {{ type nat hook output priority -100; policy accept;
  meta skuid {self.uid} return
  meta l4proto {{ tcp, udp }} th dport 53 redirect to :{linux.DNS_PORT}
 }}
 chain dns_input {{ type nat hook prerouting priority dstnat; policy accept;
  {f'iifname {{ {lan} }} meta l4proto {{ tcp, udp }} th dport 53 redirect to :{linux.DNS_PORT};' if lan else ''}
 }}
 chain tunnel_nat {{ type nat hook postrouting priority srcnat; policy accept; {'; '.join(nat)}; }}
}}
'''


def cleanup_multi(state):
    from .tunnels import MAX_TUNNELS
    entries = state['tunnels']
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_TUNNELS:
        raise ValueError('Invalid multi-tunnel recovery journal')
    if len({entry['interface'] for entry in entries}) != len(entries):
        raise ValueError('Duplicate recovery interfaces')
    # Validate every entry before modifying any resources.
    for entry in entries:
        linux.validate_cleanup(dict(entry, token=state['token']))
    for slot, entry in enumerate(entries):
        linux.cleanup(dict(entry, token=state['token']), slot=slot)
