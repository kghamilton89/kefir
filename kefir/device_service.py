"""Protected macOS device-service installation and lifecycle.

The persistent daemon never imports from a checkout or Homebrew's writable prefix.
Installation requires a separately provisioned, root-owned Python >=3.11 runtime.
"""
import argparse
import errno
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import shutil
import signal
import stat
import subprocess
import sys
import time

from . import config

ROOT = Path('/Library/Application Support/Kefir/device')
PLIST = Path('/Library/LaunchDaemons/org.kefir.device.plist')
LABEL = 'org.kefir.device'
LIMIT = 65536
MODULES = ('__init__', 'config', 'session', 'connection', 'macos_trial', 'macos', 'device_service', 'device_upgrade')
ENTRY = '''import sys
from pathlib import Path
base = Path(__file__).resolve().parent
sys.path.insert(0, str(base / "code"))
if sys.argv[1:] == ["serve"]:
    from kefir.device_service import serve
    serve()
elif sys.argv[1:] == ["watchdog"]:
    from kefir import macos
    macos.PUBLIC_STATUS = base / "status.json"
    macos.watchdog()
else:
    raise SystemExit("Unsupported helper action")
'''



def protected(path):
    """Check every resolved ancestor, including the original symlink location."""
    path = Path(path).absolute()
    for candidate in (path, *path.parents):
        info = candidate.lstat()
        if info.st_uid != 0 or (not stat.S_ISLNK(info.st_mode) and info.st_mode & 0o022):
            raise ValueError(f'Root helper cannot trust a writable or non-root-owned path: {candidate}')
    resolved = path.resolve(strict=True)
    if resolved != path:
        protected(resolved)
    return resolved


def runtime_check(python):
    python = protected(python)
    result = subprocess.run([str(python), '-I', '-S', '-c',
        'import json,sys; print(json.dumps(dict(version=list(sys.version_info[:2]), paths=sys.path, prefix=sys.prefix)))'],
        capture_output=True, text=True, check=True, timeout=10)
    details = json.loads(result.stdout)
    if details['version'] < [3, 11]:
        raise ValueError('The protected helper runtime requires Python 3.11 or newer')
    # No writable stdlib, site-packages, zip imports, or interpreter prefix.
    for value in [details['prefix'], *details['paths']]:
        location = Path(value)
        if not location.exists():
            protected(location.parent)
            continue
        protected(location)
        if location.is_dir():
            for folder, directories, files in os.walk(location):
                for name in directories + files:
                    protected(Path(folder)/name)
    return python


def read_policy(path, uid, pinned):
    """Bounded data-only input: no symlinks, special files, foreign owners or identity changes."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_mode & 0o022:
            raise ValueError('Device policy must be a regular file owned by its registered user, without group/other write access')
        if info.st_size > LIMIT:
            raise ValueError('Device policy exceeds 64 KiB')
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            contents = stream.read(LIMIT+1)
        if len(contents) > LIMIT:
            raise ValueError('Device policy exceeds 64 KiB')
        data = config.validate(json.loads(contents))
        from .macos import validate_policy
        validate_policy(data)
        if data.get('backend') != 'mac-routes' or (pinned is not None and data.get('vpn_service') != pinned):
            raise ValueError('Device backend or VPN identity changed; reinstall the service to authorize that change')
        return data
    finally:
        os.close(fd)


def registration():
    protected(ROOT/'registration.json')
    return json.loads((ROOT/'registration.json').read_text())


def matches(path):
    try:
        return registration()['config'] == str(Path(path).resolve())
    except (OSError, ValueError, KeyError):
        return False


def require_admin():
    if platform.system() != 'Darwin' or os.geteuid() != 0:
        raise ValueError('Service installation/removal requires administrator access on macOS')


def launch(args, check=True):
    return subprocess.run(['/bin/launchctl', *args], capture_output=True, text=True, check=check, timeout=70)


def specification(python):
    return dict(Label=LABEL, ProgramArguments=[str(python), '-I', '-S', str(ROOT/'entry.py'), 'serve'],
                WorkingDirectory=str(ROOT), RunAtLoad=True, KeepAlive=True,
                ThrottleInterval=60, ExitTimeOut=30, AbandonProcessGroup=True,
                StandardOutPath='/var/log/kefir-device.log', StandardErrorPath='/var/log/kefir-device.log',
                EnvironmentVariables={'PATH':'/usr/bin:/bin:/usr/sbin:/sbin'}, Umask=0o077)


def revision():
    """Content identity also detects development builds with identical version strings."""
    source = Path(__file__).parent
    digest = hashlib.sha256(ENTRY.encode())
    for filename in [*(name+'.py' for name in MODULES), 'runtime-manifest.json']:
        digest.update(filename.encode())
        digest.update((source/filename).read_bytes())
    return digest.hexdigest()


def write_snapshot(destination, record):
    package = destination/'code/kefir'
    package.mkdir(parents=True, mode=0o755)
    (destination/'code').chmod(0o755)
    source = Path(__file__).parent
    for filename in [*(name+'.py' for name in MODULES), 'runtime-manifest.json']:
        target = package/filename
        target.write_bytes((source/filename).read_bytes())
        target.chmod(0o644)
    (destination/'entry.py').write_text(ENTRY)
    (destination/'entry.py').chmod(0o644)
    record = dict(record, helper_revision=revision())
    (destination/'registration.json').write_text(json.dumps(record))
    (destination/'registration.json').chmod(0o644)


def install(path, python=None, archive=None, trial_seconds=None):
    require_admin()
    from .device_upgrade import ensure_idle
    ensure_idle()
    uid = int(os.environ.get('SUDO_UID', '-1'))
    if uid <= 0:
        raise ValueError('Install from the intended user account using sudo; SUDO_UID is required')
    if trial_seconds is not None and not 30 <= trial_seconds <= 7200:
        raise ValueError('A bounded service trial must last 30–7200 seconds')
    if ROOT.exists() or PLIST.exists() or PLIST.is_symlink():
        raise ValueError('An installation already exists; uninstall it before replacing helper code')
    path = path.resolve()
    initial = read_policy(path, uid, None)
    from .connection import PinnedVPN
    PinnedVPN(initial.get('vpn_service'))
    if (python is None) == (archive is None):
        raise ValueError('Supply exactly one of --runtime-archive or --python')
    if python is not None:
        python = runtime_check(python)
    # Parent creation is restricted to root-owned locations; never follow a user-owned tree.
    parent = ROOT.parent
    protected(parent.parent)
    parent.mkdir(mode=0o755, exist_ok=True)
    protected(parent)
    protected(PLIST.parent)
    from .device_upgrade import locked
    with locked():
        pass  # Provision the maintenance lock before exposing the installed helper.
    ROOT.mkdir(mode=0o755)
    ROOT.chmod(0o755)
    created_plist = False
    try:
        if archive is not None:
            from .runtime_bundle import stage, pin
            report = stage(archive, ROOT/'runtime')
            python = runtime_check(ROOT/'runtime/bin/python3')
            (ROOT/'runtime-audit.json').write_text(json.dumps(dict(archive=pin(), native=report), indent=2))
            (ROOT/'runtime-audit.json').chmod(0o644)
        record = dict(schema=1, uid=uid, config=str(path), vpn_service=initial['vpn_service'], python=str(python))
        if trial_seconds is not None:
            record['expires_at'] = time.time()+trial_seconds
        write_snapshot(ROOT, record)
        with PLIST.open('xb') as stream:
            created_plist = True
            plistlib.dump(specification(python), stream)
        PLIST.chmod(0o644)
    except BaseException:
        if created_plist:
            PLIST.unlink(missing_ok=True)
        shutil.rmtree(ROOT)
        raise
    print('Protected device service installed for future system boots, but not started now. Use kefir start.')
    return 0


def control(path, action, *, maintenance=False):
    if maintenance:
        return _control(path, action)
    from .device_upgrade import operation
    with operation():
        return _control(path, action)


def wait_unloaded(timeout=65):
    """Route cleanup alone does not prove launchd has removed the service."""
    deadline = time.monotonic()+timeout
    while launch(['print', 'system/'+LABEL], check=False).returncode == 0:
        if time.monotonic() >= deadline:
            raise RuntimeError('Stop requested, but launchd still lists the service. Helper preserved; retry stop before upgrading.')
        time.sleep(.25)


def _control(path, action):
    if not matches(path):
        raise ValueError('No protected device service is installed for this configuration. See kefir device-service --help.')
    protected(PLIST)
    with PLIST.open('rb') as stream:
        if plistlib.load(stream) != specification(registration()['python']):
            raise ValueError('Device service registration does not match the installed helper')
    loaded = launch(['print', 'system/'+LABEL], check=False).returncode == 0
    args = None
    if action == 'start' and not loaded:
        args = ['bootstrap', 'system', str(PLIST)]
    elif action == 'stop' and loaded:
        args = ['bootout', 'system/'+LABEL]
    if args:
        prefix = [] if os.geteuid() == 0 else ['/usr/bin/sudo']
        subprocess.run([*prefix, '/bin/launchctl', *args], check=True, timeout=70)
    if action == 'stop':
        # bootout alone is not proof of route cleanup: the independent watchdog
        # may still be recovering a forcibly killed worker.
        until = time.monotonic()+65
        while time.monotonic() < until:
            try:
                state = json.loads((ROOT/'status.json').read_text())
                if state.get('phase') == 'stopped' and not state.get('routes'):
                    wait_unloaded()
                    recover_after_stop(allow_missing=True)
                    print('Device service stopped; owned routes removed.')
                    return 0
            except (OSError, ValueError):
                pass
            if not loaded and not (ROOT/'status.json').exists():
                wait_unloaded()
                recover_after_stop(allow_missing=True)
                print('Device service was not started.')
                return 0
            time.sleep(.25)
        raise RuntimeError('Stop requested, but cleanup is not verified. Keep the helper installed and run recovery before uninstalling.')
    print('Device service start requested. Use kefir status to inspect readiness.')
    return 0


def recover_after_stop(timeout=65, *, allow_missing=False):
    """A stopped journal precedes process exit and release of the shared lock."""
    from . import macos
    deadline = time.monotonic()+timeout
    while True:
        try:
            if allow_missing and not (macos.RUNTIME/'state.json').exists():
                macos.runtime()
                fd = macos.lock_owner()
                os.close(fd)
            else:
                macos.recover()
            return
        except BlockingIOError as exc:
            if exc.errno not in (errno.EAGAIN, errno.EWOULDBLOCK):
                raise
            if time.monotonic() >= deadline:
                raise RuntimeError('Routes were reported stopped, but the worker/watchdog still holds the recovery lock. Helper preserved; retry uninstall after it exits.') from exc
            time.sleep(.25)


def uninstall(path):
    require_admin()
    from .device_upgrade import operation
    with operation():
        return _uninstall(path)


def _uninstall(path):
    control(path, 'stop')
    from . import macos
    if (macos.RUNTIME/'state.json').exists():
        recover_after_stop()  # Wait for process exit, then prove ownership is released.
    PLIST.unlink()
    shutil.rmtree(ROOT)
    print('Device service uninstalled. Your policy and VPN are unchanged.')
    return 0


def serve():
    require_admin()
    record = registration()
    path = Path(record['config'])
    def load():
        if time.time() >= record.get('expires_at', float('inf')):
            raise ValueError('Bounded service trial expired')
        return read_policy(path, record['uid'], record['vpn_service'])
    from . import macos
    macos.PUBLIC_STATUS = ROOT/'status.json'
    # Recover a previous interrupted run. A surviving watchdog retains the lock;
    # launchd retries after the watchdog's lease has expired.
    if (macos.RUNTIME/'state.json').exists():
        macos.recover()
    # Ensure all helper subprocess imports use the protected snapshot.
    macos.WATCHDOG_COMMAND = [sys.executable, '-I', '-S', str(ROOT/'entry.py'), 'watchdog']
    def stopping(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stopping)
    try:
        remaining = record.get('expires_at', float('inf')) - time.time()
        if remaining <= 0:
            return
        # Interfaces are validated again by PinnedVPN on every reconciliation.
        initial = load()
        macos.run(path, initial['physical_interface'], initial['interface'],
                  duration=remaining if 'expires_at' in record else None, policy_loader=load)
    except KeyboardInterrupt:
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('install','uninstall','upgrade','_serve'))
    parser.add_argument('--config', type=Path)
    parser.add_argument('--python', type=Path, help='Root-owned Python >=3.11 interpreter; user-writable Homebrew Python is refused')
    parser.add_argument('--runtime-archive', type=Path, help='Pinned standalone Python archive, downloaded as the normal user')
    args = parser.parse_args()
    if args.action == '_serve':
        serve()
    elif args.config is None:
        parser.error('--config is required')
    elif args.action == 'install':
        if (args.python is None) == (args.runtime_archive is None):
            parser.error('Supply exactly one of --python or --runtime-archive')
        install(args.config, args.python, args.runtime_archive)
    elif args.action == 'upgrade':
        from .device_upgrade import upgrade
        upgrade(args.config, args.runtime_archive)
    else:
        uninstall(args.config)


if __name__ == '__main__':
    main()
