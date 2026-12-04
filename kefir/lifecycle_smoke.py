"""Guided installed-service acceptance with a protected reboot checkpoint.

No VPN switching, sleep, network changes or reboot are automated. This harness
observes recovery; only start installs/starts the daemon. Step/resume never do.
"""
import argparse
import fcntl
import json
import os
from pathlib import Path
import select
import stat
import subprocess
import sys
import time

from . import device_service as service, macos
from .connection import PinnedVPN
from .device_smoke import prepare, user_cli, wait_state
from .macos_trial import route, resolve, source_ip, DESTINATION, CONTROL

ROOT = Path('/var/db/kefir-lifecycle-test')
CHECKPOINT = ROOT/'checkpoint.json'
TRIAL_SECONDS = 7200
RECOVERY_SECONDS = 90


def boot_id():
    return subprocess.check_output(['/usr/sbin/sysctl', '-n', 'kern.bootsessionuuid'], text=True, timeout=5).strip()


def save(record):
    temporary = ROOT/'checkpoint.tmp'
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump(record, stream, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, CHECKPOINT)


def load():
    service.protected(CHECKPOINT)
    record = json.loads(CHECKPOINT.read_text())
    if record['uid'] != int(os.environ.get('SUDO_UID', '-1')):
        raise ValueError('Resume or clean up from the user account that started this test')
    return record


def journal(record):
    state = json.loads((macos.RUNTIME/'state.json').read_text())
    if state.get('config_path') != record['config']:
        raise ValueError('Worker journal belongs to a different configuration')
    return state


def check_registration(record):
    registered = service.registration()
    if any(registered.get(k) != record[k] for k in ('config', 'uid', 'vpn_service', 'expires_at')):
        raise ValueError('Installed service no longer matches this acceptance run')


def evidence(record):
    if time.time() >= record['expires_at']:
        raise ValueError('Trial expired; cleanup required')
    check_registration(record)
    links = PinnedVPN(record['vpn_service'])()
    state = journal(record)
    if state.get('phase') != 'running' or record['target'] not in state.get('routes', {}):
        raise ValueError('Waiting for the daemon to restore its exception')
    direct_route, control_route = route(record['target']), route(record['control'])
    if direct_route.get('interface') != links['direct'][0] or control_route.get('interface') != links['vpn'][0]:
        raise ValueError('Actual routes do not match the selected physical/VPN interfaces')
    direct = source_ip(DESTINATION, record['target'])
    vpn = source_ip(CONTROL, record['control'])
    if direct == vpn or vpn != record['vpn_exit']:
        raise ValueError('HTTPS exits do not match the baseline VPN and a distinct direct path')
    return dict(at=time.time(), direct_exit=direct, vpn_exit=vpn, pid=state['pid'],
                tunnel=links['vpn'][0], physical=links['direct'][0], gateway=direct_route.get('gateway'))


def preflight(record):
    """Retry transient probe errors before asking for disruption; retain evidence."""
    observation = dict(at=time.time(), attempts=[], status='checking')
    record.setdefault('preflights', []).append(observation)
    save(record)
    for attempt in range(3):
        try:
            result = evidence(record)
            observation.update(status='passed', evidence=result)
            save(record)
            return result
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            observation['attempts'].append(dict(at=time.time(), error=str(exc)))
            save(record)
            if attempt < 2:
                print('Preflight probe failed; retrying in 2 seconds. Keep the selected VPN connected.', flush=True)
                time.sleep(2)
        except ValueError as exc:
            observation.update(status='failed', error=str(exc))
            save(record)
            raise
    observation['status'] = 'failed'
    save(record)
    raise RuntimeError('Preflight failed after 3 attempts; no manual event was tested. '
                       'The helper remains installed. Retry the step or run cleanup.')


def recover(record):
    started = time.monotonic()
    samples = []
    while time.monotonic()-started < RECOVERY_SECONDS:
        try:
            result = evidence(record)
            result['seconds_after_confirmation'] = round(time.monotonic()-started, 2)
            result['attempts'] = samples
            return result
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            samples.append(dict(at=time.time(), error=str(exc)))
            time.sleep(2)
    raise RuntimeError('Automatic recovery was not verified within 90 seconds: '+samples[-1]['error'])


def prompt(message, timeout=300):
    print(message+' Press Enter when done (5-minute limit).', flush=True)
    if not select.select([sys.stdin], [], [], timeout)[0] or not sys.stdin.readline():
        raise RuntimeError('Manual action timed out or terminal input closed')


def cleanup(record):
    if service.ROOT.exists() or service.PLIST.exists():
        if record['phase'] == 'installing' and 'expires_at' not in record:
            registered = service.registration()
            if any(registered.get(k) != record[k] for k in ('config', 'uid', 'vpn_service')):
                raise ValueError('Interrupted installation does not match this test')
            record['expires_at'] = registered['expires_at']
            save(record)
        check_registration(record)
        service.uninstall(Path(record['config']))
    if service.launch(['print', 'system/'+service.LABEL], check=False).returncode == 0:
        raise RuntimeError('Service remains loaded; cleanup is not verified')
    state_path = macos.RUNTIME/'state.json'
    if state_path.exists():
        state = json.loads(state_path.read_text())
        if state.get('routes') or state.get('phase') != 'stopped':
            raise RuntimeError('Owned-route cleanup is not verified')
    user_cli(record['uid'], Path(record['config']), 'remove', record['target'], '--json')
    traffic = {'status': 'not-tested', 'reason': 'Selected VPN unavailable during cleanup'}
    try:
        links = PinnedVPN(record['vpn_service'])()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        pass
    else:
        if route(record['target']).get('interface') != links['vpn'][0]:
            raise RuntimeError('Helper removed, but test destination did not return to the selected VPN')
        if source_ip(DESTINATION, record['target']) != source_ip(CONTROL, record['control']):
            raise RuntimeError('Helper removed, but cleanup HTTPS exits disagree')
        traffic = {'status': 'passed', 'tunnel': links['vpn'][0]}
    record['cleanup'] = dict(at=time.time(), status='passed', traffic=traffic)
    record['phase'] = 'finished'
    save(record)
    print('Cleanup verified: helper uninstalled, owned routes removed, test entry removed.', flush=True)


def start(path, archive):
    if CHECKPOINT.exists() and load().get('phase') != 'finished':
        raise ValueError('An unfinished test exists. Run report or cleanup first.')
    if service.ROOT.exists() or service.PLIST.exists():
        raise ValueError('An installed helper exists; this test will not replace it')
    uid = int(os.environ.get('SUDO_UID', '-1'))
    path = path.resolve()
    data = service.read_policy(path, uid, None)
    if data['sites']:
        raise ValueError('Prepare a fresh, empty disposable test policy')
    links = PinnedVPN(data['vpn_service'])()
    macos.runtime()
    fd = macos.lock_owner()
    os.close(fd)
    if (macos.RUNTIME/'state.json').exists():
        old = json.loads((macos.RUNTIME/'state.json').read_text())
        if old.get('routes') or old.get('phase') != 'stopped':
            raise ValueError('Previous routing work needs recovery')
    target, control = resolve(DESTINATION), resolve(CONTROL)
    if target == control or any(route(ip).get('interface') != links['vpn'][0] for ip in (target, control)):
        raise ValueError('Both distinct test destinations must initially use the selected VPN')
    baseline = source_ip(DESTINATION, target)
    if source_ip(CONTROL, control) != baseline:
        raise ValueError('Baseline HTTPS services disagree')
    record = dict(schema=1, uid=uid, config=str(path), vpn_service=data['vpn_service'],
                  target=target, control=control, vpn_exit=baseline, boot_id=boot_id(),
                  phase='installing', events=[], started_at=time.time())
    # Save intent before installing; interrupted installation is not silently forgotten.
    save(record)
    service.install(path, archive=archive, trial_seconds=TRIAL_SECONDS)
    record['expires_at'] = service.registration()['expires_at']
    save(record)
    try:
        service.control(path, 'start')
        wait_state(path, lambda s: s['phase']=='running' and not s['routes'])
        user_cli(uid, path, 'add', target, '--json')
        record['baseline'] = recover(record)
        record['phase'] = 'testing'
        save(record)
    except BaseException:
        cleanup(record)
        raise
    print('BASELINE PASSED. Helper stays installed for the guided steps and reboot.\n'
          'Exceptions expire after two hours; expiry does not uninstall the helper.\n'
          'Run cleanup at any time to stop and remove this test.', flush=True)


def step(record, event):
    check_registration(record)
    if time.time() >= record['expires_at']:
        raise ValueError('Trial expired; clean up and begin a new run')
    before = preflight(record)
    result = dict(event=event, started_at=time.time(), before=before, action_evidence='user-reported')
    record['events'].append(result)
    save(record)
    try:
        if event in ('reconnect', 'other-vpn'):
            prompt('Disconnect the selected VPN'+(' and connect a DIFFERENT VPN' if event=='other-vpn' else '')+'. Leave it that way.')
            try:
                PinnedVPN(record['vpn_service'])()
            except ValueError:
                pass
            else:
                raise ValueError('Selected VPN still owns the default route; disruption not established')
            if event == 'other-vpn':
                from .connection import discover
                other = discover(route('default').get('interface', ''))
                if not other or other['id'] == record['vpn_service']['id']:
                    raise ValueError('A different connected VPN was not identified')
                result['other_vpn'] = other
            wait_state(Path(record['config']), lambda s: s['phase']=='paused' and not s['routes'], timeout=35)
            target_route = route(record['target'])
            if target_route.get('destination') == record['target'] and 'STATIC' in target_route.get('flags', ''):
                raise ValueError('A static exception route still exists while paused')
            result['pause_verified_at'] = time.time()
            save(record)
            prompt('Now reconnect the originally selected VPN. Do not restart Kefir.')
        elif event == 'sleep':
            prompt('Sleep this Mac, wake it, and wait for the selected VPN to reconnect. Do not restart Kefir.')
        elif event == 'network':
            prompt('Switch to another Wi-Fi network or hotspot, then reconnect the selected VPN. Do not restart Kefir.')
        result['after'] = recover(record)
        if event == 'network':
            fields = ('physical', 'gateway', 'direct_exit')
            if all(before.get(k) == result['after'].get(k) for k in fields):
                raise ValueError('No network change was measurable; this event is inconclusive')
            result['action_evidence'] = 'network path change observed; action user-reported'
        result['status'] = 'passed'
        save(record)
        print('PASS: '+event+' recovered without starting or restarting Kefir.', flush=True)
    except BaseException as exc:
        result.update(status='failed', error=str(exc) or type(exc).__name__)
        save(record)
        cleanup(record)
        raise


def arm_reboot(record):
    record['pre_reboot'] = preflight(record)
    record['reboot_from'] = boot_id()
    record['phase'] = 'awaiting-reboot'
    save(record)
    print('Reboot checkpoint saved. Reboot manually, reconnect the selected VPN, then run resume.\n'
          'Do not run kefir start. Complete within the two-hour trial deadline.', flush=True)


def resume(record):
    if record['phase'] != 'awaiting-reboot' or boot_id() == record['reboot_from']:
        raise ValueError('A new boot is required; no boot pass was recorded')
    result = dict(event='reboot', action_evidence='boot session UUID changed', started_at=time.time())
    record['events'].append(result)
    try:
        result['after'] = recover(record)
        result['status'] = 'passed'
        print('PASS: new boot and working split routes without a harness start/restart.', flush=True)
    except BaseException as exc:
        result.update(status='failed', error=str(exc) or type(exc).__name__)
        raise
    finally:
        save(record)
        cleanup(record)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('prepare', 'start', 'step', 'reboot', 'resume', 'report', 'cleanup'))
    parser.add_argument('--config', type=Path)
    parser.add_argument('--runtime-archive', type=Path)
    parser.add_argument('--event', choices=('reconnect', 'sleep', 'network', 'other-vpn'))
    args = parser.parse_args()
    if args.action in ('prepare', 'start') and (not args.config or not args.runtime_archive):
        parser.error('prepare/start require --config and --runtime-archive')
    if args.action == 'step' and not args.event:
        parser.error('step requires --event')
    if args.action == 'prepare':
        return prepare(args.config, args.runtime_archive)
    service.require_admin()
    if int(os.environ.get('SUDO_UID', '-1')) <= 0:
        raise ValueError('Run with sudo from your normal user account')
    service.protected(ROOT.parent)
    ROOT.mkdir(mode=0o700, exist_ok=True)
    if ROOT.is_symlink() or not stat.S_ISDIR(ROOT.lstat().st_mode):
        raise ValueError('Unsafe checkpoint directory')
    service.protected(ROOT)
    with (ROOT/'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == 'start':
            return start(args.config, args.runtime_archive)
        record = load()
        if args.action == 'report':
            print(json.dumps(record, indent=2))
            print('Only events explicitly marked passed are verified. Missing events are NOT tested.\n'
                  'Sleep is user-reported; traffic probes are sampled, not continuous leak monitoring.\n'
                  'IPv4 only. Device mode is not a kill switch. IPv6 is not covered.')
        elif args.action == 'cleanup':
            cleanup(record)
        elif args.action == 'resume':
            resume(record)
        elif args.action == 'reboot':
            arm_reboot(record)
        else:
            step(record, args.event)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        print(f'Lifecycle check stopped: {exc}\nUse report to inspect evidence; cleanup removes a remaining test installation.', file=sys.stderr)
        raise SystemExit(1)
