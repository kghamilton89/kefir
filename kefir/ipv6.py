"""Explicit address-family coverage and opt-in, read-only IPv6 observation."""
import ipaddress
import subprocess


def coverage(backend, dual_stack=False):
    if dual_stack and backend in ('mac-routes', 'mac-browser'):
        return dict(ipv4='enabled', ipv6='experimental',
                    note='Dual-stack enabled. Device exceptions require verified VPN and physical IPv6 paths; browser sockets stay bound to their selected interface. No kill switch for other device traffic.')
    if backend == 'mac-routes':
        return dict(ipv4='direct exceptions', ipv6='unmanaged',
                    note='IPv6 follows macOS/VPN routing. A domain exception applies only to its resolved IPv4 addresses.')
    if backend == 'mac-browser':
        return dict(ipv4='proxied TCP connections', ipv6='unsupported in proxy',
                    note='Proxied hostnames use IPv4. IPv6 literal and IPv6-only destinations cannot connect through this proxy; other device traffic is unchanged.')
    return dict(ipv4='backend-dependent', ipv6='backend-dependent')


def native_ipv6(value, require_global=True):
    try:
        address = ipaddress.ip_address(value)
        return (address.version == 6 and address.ipv4_mapped is None
                and (address.is_global if require_global else not (address.is_unspecified or address.is_loopback or address.is_link_local or address.is_multicast)))
    except ValueError:
        return False


def classify(text):
    # The endpoint body is one IP; curl supplies the actual remote/local addresses.
    lines = text.strip().splitlines()
    if len(lines) != 3:
        raise ValueError('Unexpected IPv6 probe response')
    exit_ip, remote, local = (str(ipaddress.ip_address(x.strip())) for x in lines)
    verified = native_ipv6(exit_ip) and native_ipv6(remote) and native_ipv6(local, require_global=False)
    return dict(exit_ip=exit_ip, remote_ip=remote, local_ip=local,
                ipv6_connectivity_verified=verified,
                result='native_ipv6_observed' if verified else 'ipv6_not_established')


def probe(selected_tunnel=None):
    report = dict(endpoint='https://api64.ipify.org/', ipv6_connectivity_verified=False,
                  result='inconclusive', route_interface=None, path='unknown',
                  note='A sampled IPv6 observation, not a leak test or IPv6 routing support. IPv4-mapped addresses do not establish IPv6 connectivity.')
    args = ['/usr/bin/curl', '-q', '--ipv6', '--noproxy', '*', '--silent', '--show-error',
            '--fail', '--connect-timeout', '4', '--max-time', '8',
            '--write-out', '\n%{remote_ip}\n%{local_ip}\n', report['endpoint']]
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=10, check=True)
        report.update(classify(result.stdout))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        # Endpoint/DNS failures must not be reported as globally disabled IPv6.
        report['error'] = str(exc)
        return report
    if report['ipv6_connectivity_verified']:
        from .macos_trial import parse_route
        try:
            result = subprocess.run(['/sbin/route', '-n', 'get', '-inet6', report['remote_ip']],
                                    capture_output=True, text=True, timeout=5, check=True)
            interface = parse_route(result.stdout).get('interface')
            report['route_interface'] = interface
            if interface and selected_tunnel:
                report['path'] = 'selected_vpn_interface' if interface == selected_tunnel else 'outside_selected_vpn_interface'
        except (OSError, subprocess.SubprocessError) as exc:
            report['route_error'] = str(exc)
    return report
