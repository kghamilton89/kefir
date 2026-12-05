"""Unified setup, status and policy explanations across optional backends."""
import ipaddress
import json
import os
import platform
from pathlib import Path
import socket
import time

from . import config, presets, session
from .ipv6 import coverage


def setup_mac(path, env, country=None, dual_stack=False):
    from .cli import yes, show_preset
    if os.geteuid() == 0:
        raise ValueError('Run kefir setup without sudo; device installation requests administrator authentication when needed')
    apps = ', '.join(f"{x['name']} {x.get('version','')}" for x in env.get('apple_apps', []))
    print('Detected macOS' + (f' with {apps}' if apps else ''))
    previous = config.read(path) if path.exists() else None
    if previous and not yes('Update setup while keeping your site list?', False):
        return
    tunnel = env.get('default_tunnel')
    physical = env.get('physical_interface')
    if not tunnel or not physical:
        raise ValueError('Connect your VPN first. Kefir could not identify one VPN default and one physical default route; no configuration changed.')
    if not yes(f'Use the current VPN connection ({tunnel}) over {physical}?'):
        return
    print('Browser mode covers domains/subdomains in a separate Chrome profile, including Secure DNS configurations.\nDevice mode defaults to IPv4 exceptions across apps with no kill switch. Experimental IPv6 requires --dual-stack.')
    browser = yes('Manage browser traffic with hostname/subdomain rules?')
    if browser and not env.get('chrome_available', False):
        raise ValueError('Browser mode currently requires Google Chrome in /Applications; no configuration changed')
    if not env.get('vpn_service'):
        raise ValueError('Cannot verify the current VPN service identity. Run setup from your normal terminal with the VPN connected; no configuration changed.')
    if not browser and not yes('Use experimental device exceptions with no kill switch?', False):
        return
    data = dict(previous or {}, schema=1, mode='device', interface=tunnel,
                physical_interface=physical, backend='mac-browser' if browser else 'mac-routes',
                routing='listed-direct', subdomains=browser, on_disconnect='block' if browser else 'direct',
                autostart=False, sites=previous['sites'] if previous else [])
    if env.get('vpn_service'):
        data['vpn_service'] = env['vpn_service']
    if browser:
        print('Default: VPN for unlisted sites; sites you add connect directly.')
        if not yes('Use the list for direct-connection exceptions?'):
            data['routing'] = 'listed-vpn'
    if country:
        show_preset(country)
        data = presets.attach(data, country)
    if dual_stack:
        data['dual_stack'] = True
        print('Experimental dual-stack mode: device exceptions require a working IPv6 VPN default and physical IPv6 gateway; otherwise exceptions pause.')
    data = config.validate(data)
    from .onboarding import check_change
    check_change(path, data)
    print('Setup saves your choices without activating networking. Browser mode supports background start and optional login startup.')
    print(f"Mode: {data['backend']}; policy: {data['routing']}; saved entries: {len(presets.effective_sites(data))}")
    if yes('Save this setup?'):
        config.write(path, data)
        print('Saved. Use kefir add/remove/list, kefir status, and kefir explain HOST.')
        if browser:
            print('Browser mode: kefir start; kefir open. Optional login startup: kefir startup enable.')
        else:
            from .onboarding import device_setup
            device_setup(path, yes)


def status(path):
    if platform.system() == 'Linux':
        from . import linux_service
        if linux_service.matches(path):
            return linux_service.status(path)
    data = config.read(path)
    if 'tunnels' in data:
        return dict(schema=1, backend='linux-multi', state='configuration_only', configured=True,
                    config_path=str(path.resolve()), routing='listed-vpn', destination_count=len(data['routes']),
                    autostart_installed=False, connectivity_verified=False, tunnels=data['tunnels'],
                    message='Saved multi-tunnel policy; runtime health is not measured by this command.')
    backend = data.get('backend', 'unselected')
    report = dict(schema=1, backend=backend, config_path=str(path.resolve()),
                  configured=True, state='not_running', routing=data['routing'],
                  destination_count=len(presets.effective_sites(data)), autostart_installed=False,
                  connectivity_verified=False, runtime=None, address_families=coverage(backend, data.get('dual_stack', False)))
    if backend == 'mac-browser':
        from .service import installed
        report['autostart_installed'] = installed(path)
    if backend == 'mac-routes':
        from . import device_service
        report['boot_service_installed'] = device_service.matches(path)
        if report['boot_service_installed']:
            report['helper_update_available'] = device_service.registration().get('helper_revision') != device_service.revision()
        from .device_upgrade import transaction
        report['helper_upgrade_pending'] = transaction().exists()
    if backend == 'unselected':
        report.update(state='configuration_only', message='Configuration view only; choose a supported backend with kefir setup.')
        return report
    if backend == 'mac-browser':
        location = session.runtime_path(path)
    elif backend == 'mac-routes':
        from . import device_service
        location = (device_service.ROOT/'status.json' if device_service.matches(path)
                    else Path('/var/run/kefir-macos/state.json'))
    else:
        report.update(state='unknown', message='Runtime inspection for this backend is not implemented')
        return report
    try:
        state = json.loads(location.read_text())
    except FileNotFoundError:
        report['message'] = 'No runtime session found. Use kefir start.'
        return report
    except (PermissionError, ValueError):
        report.update(state='unknown', message='Cannot read runtime state; for device mode run status with administrator access and the same --config path.')
        return report
    if not isinstance(state, dict):
        report.update(state='unknown', message='Runtime journal has an invalid format')
        return report
    if state.get('config_path') != str(path.resolve()):
        report.update(state='other_configuration', message='A runtime record exists for a different configuration')
        return report
    report['runtime'] = state
    phase = state.get('phase','unknown')
    if phase == 'stopped':
        if state.get('routes'):
            report.update(state='recovery_needed', message='Journal still contains route records; do not assume cleanup completed')
            return report
        report.update(state='stopped', message='Last session stopped; no connectivity claim')
        return report
    if type(state.get('pid')) is not int or state['pid'] <= 0 or not isinstance(state.get('lease'), (int,float)):
        report.update(state='unknown', message='Runtime process metadata is invalid')
        return report
    try:
        os.kill(state['pid'], 0)
        alive = True
    except ProcessLookupError:
        alive = False
    except PermissionError:
        # kill(pid, 0) returning EPERM establishes existence, not signal access.
        alive = True
    except (KeyError, TypeError):
        report.update(state='unknown', message='Cannot establish runtime process state')
        return report
    fresh = time.monotonic() < state.get('lease', 0)
    report['process_alive'] = alive
    report['heartbeat_fresh'] = fresh
    report['saved_policy_matches_runtime'] = state.get('policy_hash') == session.fingerprint(data)
    if not alive or not fresh:
        report.update(state='stale', message='Runtime is stale; inspect recovery before assuming networking was restored')
    else:
        report.update(state=phase, message=state.get('message','Process heartbeat is fresh; internet path has not been tested'))
    return report


def explain(path, value):
    data = config.read(path)
    normalized = config.target(value)
    host = normalized
    try:
        network = ipaddress.ip_network(normalized)
        if network.prefixlen != network.max_prefixlen:
            raise ValueError('Explain a single hostname or IP, not an entire network')
        host = str(network.network_address)
    except ValueError:
        if '/' in normalized:
            raise
    if 'tunnels' in data:
        selected = []
        for entry, via in data['routes'].items():
            if '/' in entry:
                try:
                    matched = ipaddress.ip_address(host) in ipaddress.ip_network(entry)
                except ValueError:
                    matched = False
            else:
                matched = host == entry or (data['subdomains'] and host.endswith('.'+entry))
            if matched:
                selected.append(entry)
        via = data['routes'][selected[0]] if selected else None
        return dict(schema=1, target=host, configured_path=via or 'direct', matched_rules=selected,
                    backend='linux-multi', runtime=status(path)['state'], actual_path_verified=False,
                    note='Saved destination rule only; local/management bypasses and shared-address conflicts are evaluated by the Linux runner.')
    entries = presets.effective_sites(data)
    selected = []
    for entry in entries:
        if '/' in entry:
            try:
                if ipaddress.ip_address(host) in ipaddress.ip_network(entry):
                    selected.append(entry)
            except ValueError:
                pass
        elif host == entry or (data['subdomains'] and host.endswith('.'+entry)):
            selected.append(entry)
    destination = 'vpn' if bool(selected) == (data['routing']=='listed-vpn') else 'direct'
    try:
        ipv6_literal = ipaddress.ip_address(host).version == 6
    except ValueError:
        ipv6_literal = False
    if ipv6_literal and not data.get('dual_stack') and data.get('backend') in ('mac-browser', 'mac-routes'):
        destination = 'unsupported' if data['backend'] == 'mac-browser' else 'unmanaged'
    return dict(schema=1, target=host, configured_path=destination, matched_rules=selected,
                backend=data.get('backend','unselected'), runtime=status(path)['state'],
                actual_path_verified=False,
                address_families=coverage(data.get('backend','unselected'), data.get('dual_stack', False)),
                note='Policy explanation, not a packet-path measurement. Browser changes affect new proxied connections; device domains depend on the resolver snapshot.')


def start(path, foreground=False):
    if platform.system() == 'Linux' and not foreground:
        from .linux_service import control
        return control(path, 'start')
    data = config.read(path)
    backend = data.get('backend')
    if backend == 'mac-browser':
        if not foreground:
            from .service import start as background_start
            return background_start(path)
        from .browser import main
        return main(['--config', str(path.resolve()), 'launch', '--tunnel', data['interface'],
                     '--interface', data.get('physical_interface','en0')])
    if backend == 'mac-routes':
        if not foreground:
            from .device_service import control
            return control(path, 'start')
        from .macos import main
        return main(['--config', str(path.resolve()), 'run', '--tunnel', data['interface'],
                     '--interface', data.get('physical_interface','en0')])
    raise ValueError('Select a supported mode with kefir setup first. Legacy Linux run remains explicitly opt-in.')
