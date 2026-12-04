"""Per-user launchd lifecycle for the macOS browser backend."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import signal
import subprocess
import sys
import threading
import time

from . import config, session


def paths(path):
    path = Path(path).resolve()
    key = hashlib.sha256(str(path).encode()).hexdigest()[:16]
    label = 'org.kefir.browser.'+key
    folder = Path.home()/'.local/share/kefir/services'
    return dict(config=path, label=label, target=f'gui/{os.getuid()}/{label}', domain=f'gui/{os.getuid()}',
                transient=folder/(label+'.plist'), persistent=Path.home()/'Library/LaunchAgents'/(label+'.plist'),
                log=folder/(label+'.log'))


def call(args, check=True):
    result = subprocess.run(['/bin/launchctl',*args], capture_output=True, text=True, timeout=20)
    if check and result.returncode:
        raise RuntimeError('launchctl failed: '+(result.stderr.strip() or result.stdout.strip()))
    return result


def owned(path, spec):
    if path.is_symlink():
        return False
    try:
        data = plistlib.loads(path.read_bytes())
        return (data.get('Label') == spec['label'] and data.get('EnvironmentVariables',{}).get('KEFIR_CONFIG') == str(spec['config'])
                and data.get('EnvironmentVariables',{}).get('KEFIR_MANAGED') == '1')
    except (OSError, ValueError, plistlib.InvalidFileException):
        return False


def installed(path):
    spec = paths(path)
    return owned(spec['persistent'], spec)


def payload(spec):
    return dict(Label=spec['label'], ProgramArguments=[sys.executable,'-m','kefir.service','_serve','--config',str(spec['config'])],
                WorkingDirectory=str(Path(__file__).resolve().parents[1]), RunAtLoad=True, KeepAlive=True,
                ThrottleInterval=10, ExitTimeOut=15, ProcessType='Background',
                StandardOutPath=str(spec['log']), StandardErrorPath=str(spec['log']), Umask=0o077,
                EnvironmentVariables={'KEFIR_CONFIG':str(spec['config']), 'KEFIR_MANAGED':'1', 'PYTHONUNBUFFERED':'1'})


def environment():
    if platform.system() != 'Darwin' or os.geteuid() == 0:
        raise ValueError('Browser background services run as your logged-in macOS user, without sudo')


def check(path):
    environment()
    data = config.read(path)
    if data.get('backend') != 'mac-browser':
        raise ValueError('Background startup currently supports browser mode. Device routing still requires the foreground administrator-run companion.')
    from .browser import read_policy
    from .connection import PinnedVPN
    read_policy(path)
    PinnedVPN(data.get('vpn_service'))
    return data


def write_plist(destination, spec):
    if destination.exists() and not owned(destination, spec):
        raise ValueError('Refusing to replace a launchd file not owned by this configuration')
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    spec['log'].parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if spec['log'].exists() and spec['log'].stat().st_size > 1024*1024:
        spec['log'].replace(spec['log'].with_suffix('.previous.log'))
    temporary = destination.with_suffix('.tmp')
    with temporary.open('wb') as stream:
        os.chmod(temporary,0o600)
        plistlib.dump(payload(spec),stream)
    temporary.replace(destination)


def start(path):
    check(path)
    spec = paths(path)
    with config.edit_lock(path):
        if call(['print',spec['target']],check=False).returncode == 0:
            if not any(owned(spec[key],spec) for key in ('transient','persistent')):
                raise ValueError('Loaded job has no owned registration; refusing adoption')
            print('Kefir background service is already loaded. Use kefir status for readiness.')
            return 0
        location = spec['persistent'] if installed(path) else spec['transient']
        write_plist(location,spec)
        # Ignore any old stopped observation when checking this bootstrap.
        began = time.time()
        call(['bootstrap',spec['domain'],str(location)])
        until = time.monotonic()+12
        while time.monotonic()<until:
            observed = session.runtime_path(path)
            try:
                state = json.loads(observed.read_text())
                if observed.stat().st_mtime >= began and state.get('phase') in ('running','paused'):
                    print('Kefir is running in the background. Use kefir open for the dedicated browser; kefir status for connection state.')
                    return 0
            except (OSError,ValueError):
                pass
            time.sleep(.25)
        unloaded = call(['bootout',spec['target']],check=False).returncode == 0
    raise RuntimeError(f'Service did not report readiness; unload attempted (success={unloaded}). Inspect {spec["log"]}.')


def stop(path):
    environment()
    spec = paths(path)
    registration = any(owned(spec[key],spec) for key in ('transient','persistent'))
    if not registration and path.exists():
        try:
            backend = config.read(path).get('backend')
        except ValueError:
            backend = None
        if backend == 'mac-routes':
            raise ValueError('Device mode is still foreground: stop its administrator-run process with Ctrl-C. This command only manages the browser background service.')
    with config.edit_lock(path):
        loaded = call(['print',spec['target']],check=False)
        if loaded.returncode == 0:
            if not any(owned(spec[key],spec) for key in ('transient','persistent')):
                raise ValueError('No owned service registration found; refusing to stop an unidentified job')
            call(['bootout',spec['target']])
        if owned(spec['transient'],spec):
            spec['transient'].unlink()
    print('Kefir background service stopped. VPN untouched. Login startup remains enabled.' if installed(path)
          else 'Kefir background service stopped. VPN untouched.')
    return 0


def startup(path, enable):
    if enable:
        check(path)
    else:
        environment()
    spec = paths(path)
    with config.edit_lock(path):
        if enable:
            write_plist(spec['persistent'],spec)
        elif spec['persistent'].exists():
            if not owned(spec['persistent'],spec):
                raise ValueError('Startup file ownership mismatch')
            # Preserve an ownership record for a currently loaded job after
            # disabling login startup, even if its config was subsequently broken.
            if call(['print',spec['target']],check=False).returncode == 0:
                spec['transient'].parent.mkdir(parents=True,exist_ok=True,mode=0o700)
                if spec['transient'].exists() and not owned(spec['transient'],spec):
                    raise ValueError('Transient service file ownership mismatch')
                spec['transient'].write_bytes(spec['persistent'].read_bytes())
                spec['transient'].chmod(0o600)
            spec['persistent'].unlink()
    if enable:
        start(path)
        print('Login startup enabled for this user.')
    else:
        print('Login startup disabled. A running session stays active until kefir stop.')
    return 0


def open_browser(path):
    data = check(path)
    start(path)
    from .experience import status
    observed = status(path)
    if observed['state'] not in ('running','paused'):
        raise ValueError('Background proxy is not ready; inspect kefir status before opening the browser')
    from .browser_smoke import chrome_args, SECURE_DNS
    profile = Path.home()/'.local/share/kefir/chrome'
    profile.mkdir(parents=True, exist_ok=True, mode=0o700)
    state = profile/'Local State'
    if not state.exists():
        state.write_text(json.dumps({'dns_over_https':SECURE_DNS}))
    subprocess.Popen(chrome_args(profile,1088,'example.com',headless=False),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    print('Opened the dedicated Kefir browser profile. Normal browser windows are unchanged.')
    return 0


def serve(path):
    from .browser import Server
    from .connection import PinnedVPN
    data = check(path)
    provider = PinnedVPN(data['vpn_service'])
    stop_event = threading.Event()
    def stopping(signum, frame):
        stop_event.set()
    previous = {s:signal.signal(s,stopping) for s in (signal.SIGTERM,signal.SIGINT)}
    try:
        with Server(path,data['physical_interface'],data['interface'],1088,link_provider=provider) as server:
            thread = threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                stop_event.wait()
            finally:
                server.shutdown()
                thread.join(timeout=5)
    finally:
        for sig,handler in previous.items():
            signal.signal(sig,handler)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('_serve',))
    parser.add_argument('--config',type=Path,required=True)
    args=parser.parse_args()
    try:
        serve(args.config.resolve())
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as exc:
        raise SystemExit(f'Kefir service: {exc}')
