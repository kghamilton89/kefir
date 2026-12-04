"""Live, bounded Mac companion smoke test. Requires sudo; no server changes."""
import json
import argparse
import os
from pathlib import Path
import platform
import signal
import select
import subprocess
import sys
import tempfile
import time

from . import config
from .macos import RUNTIME
from .macos_trial import resolve, source_ip, route, DESTINATION, CONTROL


def wait_state(child, predicate, timeout=25):
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        if child.poll() is not None:
            raise RuntimeError('Companion exited before the expected state')
        try:
            state = json.loads((RUNTIME/'state.json').read_text())
            if state['pid'] == child.pid and predicate(state):
                return state
        except FileNotFoundError:
            pass
        time.sleep(.25)
    raise RuntimeError('Companion did not reach the expected state before timeout')


def wait_recovery(pid, timeout=65):
    """Observe watchdog recovery without helping it remove any routes."""
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        state = json.loads((RUNTIME/'state.json').read_text())
        if state['pid'] != pid:
            raise RuntimeError('Recovery journal belongs to another run')
        if state['phase'] == 'recovery_failed':
            raise RuntimeError('Watchdog cleanup failed: ' + state['message'])
        if state['phase'] == 'stopped':
            if state['routes'] or state.get('recovery_actor') != 'watchdog':
                raise RuntimeError('Journal does not establish complete watchdog recovery')
            return
        time.sleep(.5)
    raise RuntimeError('Watchdog recovery timed out. Inspect mac status and watchdog.log; do not assume the exception was removed')


def check_hostname(state, baseline, control):
    addresses = state['mapping'].get(DESTINATION, [])
    if not addresses or not set(addresses) <= set(state['routes']):
        raise RuntimeError('Hostname snapshot is missing installed routes')
    exits = {source_ip(DESTINATION, address) for address in addresses}
    if len(exits) != 1 or baseline in exits:
        raise RuntimeError('Not every resolved IPv4 address exits directly')
    direct = exits.pop()
    if source_ip(DESTINATION) != direct:
        raise RuntimeError('An ordinary system-resolved HTTPS request did not use the direct path')
    if source_ip(CONTROL, control) != baseline:
        raise RuntimeError('Control destination no longer uses the VPN')
    print(f'PASS: all {len(addresses)} resolved IPv4 addresses and an ordinary hostname request go direct; control stays on VPN', flush=True)
    return addresses[0], direct


def hostname_ready(state):
    return state['phase'] == 'running' and bool(state.get('mapping', {}).get(DESTINATION))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--crash', action='store_true', help='Kill only the test companion with SIGKILL and verify independent watchdog recovery')
    mode.add_argument('--dns', action='store_true', help='Test real hostname resolution, periodic refresh, failed lookup and restoration')
    mode.add_argument('--resume', action='store_true', help='Guided test: user performs sleep/wake or VPN reconnect when prompted')
    args = parser.parse_args(argv)
    if platform.system() != 'Darwin' or os.geteuid() != 0:
        print('Run this smoke test with sudo on macOS.', file=sys.stderr)
        return 1
    target, control = resolve(DESTINATION), resolve(CONTROL)
    original = route(target).get('interface', '')
    if not original.startswith('utun') or route(control).get('interface') != original:
        raise ValueError('Both destinations must initially use the same VPN')
    baseline = source_ip(DESTINATION, target)
    if source_ip(CONTROL, control) != baseline:
        raise ValueError('Baseline services disagree; no change made')
    print(f'Baseline VPN exit: {baseline}', flush=True)
    # Use the pinned address for deterministic traffic verification. Hostname
    # resolution is separately checked by mac plan; DNS variability must not
    # accidentally turn a transport test into a false negative.
    with tempfile.TemporaryDirectory(prefix='kefir-mac-smoke-') as tmp:
        directory = Path(tmp)
        path = directory/'policy.json'
        data = dict(schema=1, mode='device', interface='', routing='listed-direct',
                    on_disconnect='direct', subdomains=False, autostart=False, sites=[DESTINATION if args.dns else target])
        config.write(path, data)
        with (directory/'companion.log').open('w+') as log:
            child = subprocess.Popen([sys.executable, '-m', 'kefir.macos', '--config', str(path),
                                      'run', '--tunnel', original, '--duration', '300' if args.dns or args.resume else '120'],
                                     stdout=log, stderr=log, stdin=subprocess.DEVNULL)
            killed = False
            try:
                state = wait_state(child, hostname_ready if args.dns else lambda s: target in s['routes'] and s['phase']=='running')
                if args.dns:
                    target, _ = check_hostname(state, baseline, control)
                direct = source_ip(DESTINATION, target)
                protected = source_ip(CONTROL, control)
                if direct == baseline or protected != baseline:
                    raise RuntimeError('Actual exit IPs did not match the split policy')
                print(f'PASS: exception exits as {direct}; control stays at {protected}', flush=True)
                config.write(path, dict(data, sites=[]))
                wait_state(child, lambda s: not s['routes'] and s['phase']=='running')
                if source_ip(DESTINATION, target) != baseline:
                    raise RuntimeError('Live list removal did not restore VPN exit')
                print('PASS: removing the entry while running restores VPN routing', flush=True)
                config.write(path, data)
                state = wait_state(child, hostname_ready if args.dns else lambda s: target in s['routes'] and s['phase']=='running')
                if args.dns:
                    target, direct = check_hostname(state, baseline, control)
                if source_ip(DESTINATION, target) != direct:
                    raise RuntimeError('Live list addition did not restore direct routing')
                print('PASS: adding the entry while running restores direct routing', flush=True)
                if args.dns:
                    generation = state['dns_generation']
                    print('Waiting for the normal 60-second DNS refresh...', flush=True)
                    state = wait_state(child, lambda s: hostname_ready(s) and s['dns_generation'] > generation, timeout=85)
                    target, direct = check_hostname(state, baseline, control)
                    print('PASS: periodic resolver refresh completed while routing remained usable', flush=True)
                    config.write(path, dict(data, sites=[DESTINATION, 'kefir-nonexistent.invalid']))
                    wait_state(child, lambda s: s['phase']=='paused' and not s['routes'])
                    if source_ip(DESTINATION, target) != baseline:
                        raise RuntimeError('DNS failure did not restore VPN routing')
                    print('PASS: unresolved hostname pauses exceptions and restores VPN routing', flush=True)
                    config.write(path, data)
                    state = wait_state(child, hostname_ready)
                    target, direct = check_hostname(state, baseline, control)
                    print('PASS: fixing the list resumes hostname routing', flush=True)
                if args.resume:
                    print('MANUAL CHECK: now sleep/wake this Mac OR reconnect AmneziaWG. Once the VPN is connected again, press Enter within 120 seconds. No disconnect is automated.', flush=True)
                    if not select.select([sys.stdin], [], [], 120)[0]:
                        raise RuntimeError('Manual check timed out; stopping the test')
                    if not sys.stdin.readline():
                        raise RuntimeError('Manual check requires an interactive terminal')
                    current = route('default').get('interface', '')
                    if not current.startswith('utun'):
                        raise RuntimeError('VPN default route has not returned')
                    if current == original:
                        wait_state(child, lambda s: s['phase']=='running' and target in s['routes'])
                        if source_ip(DESTINATION, target) == baseline or source_ip(CONTROL, control) != baseline:
                            raise RuntimeError('Traffic paths did not recover after the manual action')
                        print('PASS: after your reported action, direct and VPN paths work on the original tunnel interface', flush=True)
                    else:
                        wait_state(child, lambda s: s['phase']=='paused' and not s['routes'])
                        if source_ip(DESTINATION, target) != baseline:
                            raise RuntimeError('Pause on tunnel identity change did not restore VPN routing')
                        original = current
                        print('PASS: changed tunnel identity caused a safe pause with exceptions removed. Automatic adoption was not tested or performed.', flush=True)
                if args.crash:
                    child.kill()
                    child.wait(timeout=5)
                    killed = True
                    if child.returncode != -signal.SIGKILL:
                        raise RuntimeError('Companion did not exit from the intended SIGKILL')
                    print('Killed the test companion. Waiting up to 65 seconds for its independent watchdog; no manual cleanup...', flush=True)
                    wait_recovery(child.pid)
                    if source_ip(CONTROL, control) != baseline:
                        raise RuntimeError('Control exit changed during crash recovery')
                    print('PASS: independent watchdog reports all owned routes removed', flush=True)
            finally:
                if child.poll() is None:
                    child.terminate()
                try:
                    child.wait(timeout=25)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
                    print('Companion did not stop promptly. Watchdog recovery pending; inspect mac status.', flush=True)
                    raise
                if child.returncode and not killed:
                    log.seek(0)
                    print(log.read(), file=sys.stderr)
            if child.returncode and not killed:
                raise RuntimeError('Companion exited with an error; inspect recovery state')
    if route(target).get('interface') != original or source_ip(DESTINATION, target) != baseline:
        raise RuntimeError('Final VPN restoration check failed')
    if args.dns:
        print('HOSTNAME TEST PASSED, including cleanup. This covers system-resolved IPv4 for the test hostname, not browser DoH, all CDNs, subdomains or IPv6.', flush=True)
    elif args.resume:
        print('GUIDED CHECK PASSED, including cleanup. The manual action is user-reported; this does not establish every sleep/network-change scenario.', flush=True)
    elif args.crash:
        print('PASS: actual route and HTTPS exit returned to the VPN after SIGKILL.\nCRASH RECOVERY TEST PASSED. DNS coverage, sleep/wake and IPv6 remain unverified.', flush=True)
    else:
        print('PASS: stop removed owned routes and restored the VPN exit.\nSMOKE TEST PASSED. DNS coverage, crash recovery, sleep/wake and IPv6 are not verified by this test.', flush=True)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f'Mac smoke test stopped: {exc}', file=sys.stderr)
        raise SystemExit(1)
