"""No-sudo live Chrome hostname proxy test, using disposable browser profiles."""
import argparse
import ipaddress
import json
from pathlib import Path
import re
import subprocess
import tempfile
import threading

from . import config
from .browser import Server
from .macos_trial import source_ip, resolve, route, CONTROL

CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
SECURE_DNS = {'mode':'secure', 'templates':'https://cloudflare-dns.com/dns-query'}


def chrome_args(profile, port, host, headless=True):
    args = [CHROME, f'--user-data-dir={profile}', '--no-first-run', '--no-default-browser-check',
            '--disable-background-networking', '--disable-quic',
            '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
            f'--proxy-server=socks5://127.0.0.1:{port}', '--proxy-bypass-list=<-loopback>']
    if headless:
        args += ['--headless=new', '--disable-gpu', '--dump-dom']
    return args + [f'https://{host}/']


def browser_document(root, port, host, expect_proxy_failure=False):
    with tempfile.TemporaryDirectory(prefix='chrome-', dir=root) as tmp:
        profile = Path(tmp)
        (profile/'Local State').write_text(json.dumps({'dns_over_https':SECURE_DNS}))
        args = chrome_args(profile, port, host)
        if expect_proxy_failure:
            args.insert(1, f'--log-net-log={profile / "network.json"}')
        result = subprocess.run(args, capture_output=True, text=True, timeout=40)
        if result.returncode:
            raise RuntimeError(f'Isolated Chrome failed (exit {result.returncode}); no normal profile was used')
        saved = json.loads((profile/'Local State').read_text())
        if saved.get('dns_over_https') != SECURE_DNS:
            # Other keys may be added; check the two actual settings below.
            settings = saved.get('dns_over_https', {})
            if any(settings.get(k) != v for k,v in SECURE_DNS.items()):
                raise RuntimeError('Secure DNS configuration did not remain enabled in the isolated profile')
        if expect_proxy_failure:
            evidence = json.loads((profile/'network.json').read_text())
            code = evidence.get('constants', {}).get('netError', {}).get('ERR_PROXY_CONNECTION_FAILED')
            if code is None or not any(event.get('params', {}).get('net_error') == code for event in evidence.get('events', [])):
                raise RuntimeError('Chrome network log did not establish ERR_PROXY_CONNECTION_FAILED')
            if re.search(r'<body[^>]*>\s*(?:<pre[^>]*>)?\s*\d+\.\d+\.\d+\.\d+', result.stdout):
                raise RuntimeError('IP-check content unexpectedly loaded with the proxy stopped')
        return result.stdout


def browser_ip(root, port, host):
    document = browser_document(root, port, host)
    # Accept an IP-check response, never arbitrary IP strings from an error page.
    match = re.search(r'<body[^>]*>\s*(?:<pre[^>]*>)?\s*(\d+\.\d+\.\d+\.\d+)\s*(?:</pre>)?\s*</body>', document)
    if not match:
        raise RuntimeError('Chrome did not return the expected IP-check document')
    return str(ipaddress.IPv4Address(match.group(1)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tunnel', help='Verified AmneziaWG interface (default: current IPv4 default route)')
    parser.add_argument('--interface', default='en0')
    args = parser.parse_args()
    tunnel = args.tunnel or route('default').get('interface','')
    baseline = source_ip(CONTROL, resolve(CONTROL))
    with tempfile.TemporaryDirectory(prefix='kefir-browser-test-') as tmp:
        root = Path(tmp)
        path = root/'policy.json'
        data = dict(schema=1, mode='device', interface='', routing='listed-direct',
                    on_disconnect='block', subdomains=True, autostart=False, sites=['ipify.org'])
        config.write(path, data)
        with Server(path, args.interface, tunnel, 0) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            port = server.server_address[1]
            try:
                direct = browser_ip(root, port, 'api.ipify.org')
                if direct == baseline:
                    raise RuntimeError('Subdomain exception still exits through VPN')
                print(f'PASS: Chrome with Secure DNS configured routes api.ipify.org via parent rule ipify.org: {direct}', flush=True)
                protected = browser_ip(root, port, CONTROL)
                if protected != baseline:
                    raise RuntimeError('Protected Chrome destination did not use the VPN')
                print(f'PASS: unlisted Chrome destination exits through VPN: {protected}', flush=True)
                config.write(path, dict(data, sites=[]))
                if browser_ip(root, port, 'api.ipify.org') != baseline:
                    raise RuntimeError('Live rule removal did not change new browser connections')
                print('PASS: live rule removal sends new browser connections through VPN', flush=True)
                config.write(path, data)
                if browser_ip(root, port, 'api.ipify.org') != direct:
                    raise RuntimeError('Live rule restoration did not restore direct browser connections')
                print('PASS: live parent-domain rule restoration sends subdomain requests direct', flush=True)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        browser_document(root, port, CONTROL, expect_proxy_failure=True)
        print('PASS: stopping the proxy blocks new proxied requests rather than falling back', flush=True)
    print('BROWSER TEST PASSED. SOCKS5 resolves proxied destinations in Kefir; this does not prove browser DoH queries were used. Normal profile, system proxy, routes and VPN configuration were not changed.', flush=True)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        raise SystemExit(f'Browser test stopped: {exc}')
