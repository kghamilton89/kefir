"""Bounded protected-daemon validation. Prepare as user; run with sudo."""
import argparse
import json
import os
from pathlib import Path
import pwd
import signal
import subprocess
import sys
import time

from . import config, device_service as service, macos
from .macos_trial import resolve, source_ip, route, DESTINATION, CONTROL


def prepare(path, archive):
    if os.geteuid() == 0:
        raise ValueError('Prepare this test as your normal user')
    if path.exists():
        raise ValueError('Choose a new test configuration path')
    from .runtime_bundle import pin, verify
    verify(archive, pin())
    from .detect import inspect
    env = inspect()
    if not all(env.get(key) for key in ('vpn_service','default_tunnel','physical_interface')):
        raise ValueError('Connect the VPN and prepare from a normal macOS terminal; service identity is required')
    data = dict(schema=1, backend='mac-routes', mode='device', interface=env['default_tunnel'],
                physical_interface=env['physical_interface'], vpn_service=env['vpn_service'],
                routing='listed-direct', on_disconnect='direct', subdomains=False, autostart=False, sites=[])
    config.write(path, data)
    print(f'Prepared empty test policy: {path.resolve()}. No routing changes.')


def user_cli(uid, path, *arguments):
    account = pwd.getpwuid(uid)
    def drop():
        os.setgroups([])
        os.setgid(account.pw_gid)
        os.setuid(uid)
    # Only the test harness imports the checkout, after dropping all privileges.
    code = 'import sys; sys.path.insert(0, sys.argv.pop(1)); from kefir.cli import main; raise SystemExit(main())'
    result = subprocess.run([sys.executable, '-I', '-c', code, str(Path(__file__).resolve().parents[1]),
                             '--config', str(path), *arguments], preexec_fn=drop,
                            capture_output=True, text=True, timeout=20,
                            env={'HOME':account.pw_dir,'PATH':'/usr/bin:/bin:/usr/sbin:/sbin'})
    if result.returncode:
        raise RuntimeError('Unprivileged CLI failed: '+result.stderr.strip())
    return result.stdout


def wait_state(path, predicate, timeout=35):
    until = time.monotonic()+timeout
    last = None
    while time.monotonic() < until:
        try:
            last = json.loads((macos.RUNTIME/'state.json').read_text())
            if last.get('config_path') == str(path) and predicate(last):
                return last
        except (OSError, ValueError):
            pass
        time.sleep(.25)
    message = last.get('message','No worker journal') if isinstance(last,dict) else 'No worker journal'
    raise RuntimeError('Device service did not reach expected state: '+message)


def validate(path, archive, crash=False, upgrade=False):
    service.require_admin()
    uid = int(os.environ.get('SUDO_UID','-1'))
    if uid <= 0:
        raise ValueError('Use sudo from the account that prepared the test')
    if service.ROOT.exists() or service.PLIST.exists():
        raise ValueError('An installed device service already exists; this test will not replace it')
    path = path.resolve()
    data = service.read_policy(path, uid, None)
    if data['sites']:
        raise ValueError('Test policy must start with an empty site list')
    # Refuse while any foreground experiment or watchdog owns the shared lock.
    macos.runtime()
    fd = macos.lock_owner()
    os.close(fd)
    if (macos.RUNTIME/'state.json').exists():
        old = json.loads((macos.RUNTIME/'state.json').read_text())
        if old.get('routes') or old.get('phase') != 'stopped':
            raise ValueError('Previous routing work needs recovery before this test')
    target, control = resolve(DESTINATION), resolve(CONTROL)
    original = route(target).get('interface')
    if not original or not original.startswith(('utun', 'ipsec')) or route(control).get('interface') != original:
        raise ValueError('Test destinations must initially use the same VPN')
    baseline = source_ip(DESTINATION, target)
    if source_ip(CONTROL, control) != baseline:
        raise ValueError('Baseline exit services disagree; no installation made')
    print(f'Baseline VPN exit: {baseline}', flush=True)
    installed = False
    try:
        service.install(path, archive=archive, trial_seconds=480)
        installed = True
        service.control(path, 'start')
        wait_state(path, lambda s: s['phase']=='running' and not s['routes'])
        print('PASS: protected daemon started with an empty policy', flush=True)
        user_cli(uid,path,'add',target,'--json')
        state = wait_state(path, lambda s: s['phase']=='running' and target in s['routes'])
        direct = source_ip(DESTINATION,target)
        if direct == baseline or source_ip(CONTROL,control) != baseline:
            raise RuntimeError('Exception/control exit verification failed')
        status = json.loads(user_cli(uid,path,'status','--json'))
        if status['state'] != 'running' or not status.get('saved_policy_matches_runtime'):
            raise RuntimeError('Unprivileged status does not match active policy')
        print(f'PASS: ordinary-user add/status; exception exits as {direct}, control stays on VPN', flush=True)
        user_cli(uid,path,'remove',target,'--json')
        wait_state(path, lambda s: s['phase']=='running' and not s['routes'])
        if source_ip(DESTINATION,target) != baseline:
            raise RuntimeError('List removal did not restore VPN routing')
        print('PASS: ordinary-user removal restored the VPN path', flush=True)
        user_cli(uid,path,'add',target,'--json')
        state = wait_state(path, lambda s: s['phase']=='running' and target in s['routes'])
        if upgrade:
            from .device_upgrade import upgrade as replace_helper
            before = path.read_bytes()
            record = service.registration()
            # Exercise the legacy-registration upgrade path with this test-owned helper.
            # This replaces the same code; it is not cross-release compatibility proof.
            record.pop('helper_revision', None)
            (service.ROOT/'registration.json').write_text(json.dumps(record))
            old_pid = state['pid']
            replace_helper(path, archive)
            state = wait_state(path, lambda s: s['phase']=='running' and target in s['routes'] and s['pid']!=old_pid)
            if path.read_bytes() != before or service.registration().get('expires_at') != record['expires_at']:
                raise RuntimeError('Upgrade changed the policy or extended the bounded trial')
            if source_ip(DESTINATION,target) != direct or source_ip(CONTROL,control) != baseline:
                raise RuntimeError('Upgraded worker did not restore the selected paths')
            print('PASS: helper replaced, new worker restored split routes, policy and expiry preserved', flush=True)
        if crash:
            pid = state['pid']
            # The PID comes from this test's root-owned journal, not name matching.
            os.kill(pid,signal.SIGKILL)
            # Keep the replacement worker idle while measuring the recovered
            # path, so launchd timing cannot race the HTTPS restoration check.
            user_cli(uid,path,'remove',target,'--json')
            print('Killed only the test worker; waiting for independent cleanup and launchd restart...', flush=True)
            wait_state(path, lambda s: s.get('pid')==pid and s['phase']=='stopped' and not s['routes']
                       and s.get('recovery_actor')=='watchdog', timeout=65)
            if route(target).get('interface') != original or source_ip(DESTINATION,target) != baseline:
                raise RuntimeError('Independent cleanup did not restore the VPN path')
            print('PASS: watchdog restored routes after SIGKILL', flush=True)
            wait_state(path, lambda s: s.get('pid')!=pid and s['phase']=='running' and not s['routes'], timeout=150)
            user_cli(uid,path,'add',target,'--json')
            wait_state(path, lambda s: s['phase']=='running' and target in s['routes'])
            if source_ip(DESTINATION,target) != direct or source_ip(CONTROL,control) != baseline:
                raise RuntimeError('Relaunched worker did not restore the selected paths')
            print('PASS: launchd restarted the protected worker after cleanup', flush=True)
        service.control(path,'stop')
        if route(target).get('interface') != original or source_ip(DESTINATION,target) != baseline:
            raise RuntimeError('Stop did not restore the VPN path')
        print('PASS: daemon stop restored the VPN path', flush=True)
        if upgrade:
            if service.launch(['print','system/'+service.LABEL],check=False).returncode == 0:
                raise RuntimeError('Stop returned while launchd still listed the helper; stopped-upgrade test refused')
            record = service.registration()
            record.pop('helper_revision', None)
            (service.ROOT/'registration.json').write_text(json.dumps(record))
            replace_helper(path, archive)
            if service.launch(['print','system/'+service.LABEL],check=False).returncode == 0:
                raise RuntimeError('Upgrading a stopped helper started it')
            if source_ip(DESTINATION,target) != baseline:
                raise RuntimeError('Stopped upgrade changed the VPN path')
            print('PASS: upgrading a stopped helper kept it stopped', flush=True)
    finally:
        if installed:
            # If cleanup cannot be established, uninstall refuses and preserves
            # the protected helper and recovery evidence instead of hiding it.
            service.uninstall(path)
            user_cli(uid,path,'remove',target,'--json')
    if service.ROOT.exists() or service.PLIST.exists():
        raise RuntimeError('Uninstall left service files behind')
    if service.launch(['print','system/'+service.LABEL],check=False).returncode == 0:
        raise RuntimeError('Uninstall left a loaded service')
    print('DEVICE SERVICE TEST PASSED: installed runtime, policy updates, traffic checks, stop and uninstall.'
          ' Boot, sleep/wake and other VPN protocols are not covered.', flush=True)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('prepare','run'))
    parser.add_argument('--config',type=Path,required=True)
    parser.add_argument('--runtime-archive',type=Path,required=True)
    parser.add_argument('--crash',action='store_true')
    parser.add_argument('--upgrade',action='store_true',help='Replace the test helper while running and stopped; preserves trial expiry')
    args = parser.parse_args()
    if args.action == 'prepare':
        prepare(args.config,args.runtime_archive)
    else:
        return validate(args.config,args.runtime_archive,args.crash,args.upgrade)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as exc:
        print(f'Device service test stopped: {exc}',file=sys.stderr)
        raise SystemExit(1)
