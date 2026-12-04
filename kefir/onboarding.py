"""Guided installation of the protected macOS device service."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from . import device_service as service, runtime_bundle


def check_change(path, data):
    """Do not invalidate a protected helper's pinned policy during setup."""
    if not service.ROOT.exists() and not service.PLIST.exists():
        return None
    record = service.registration()
    if record['config'] != str(path.resolve()):
        raise ValueError('A device service is installed for another configuration. Uninstall that service before setting up a different policy.')
    if data.get('backend') != 'mac-routes' or data.get('vpn_service') != record['vpn_service']:
        raise ValueError('The installed device service pins this VPN and mode. Uninstall it before changing either; your configuration was not changed.')
    return record


def archive():
    expected = runtime_bundle.pin()
    folder = Path.home()/'Library/Caches/Kefir/runtime'
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder/(expected['sha256']+'.tar.gz')
    try:
        runtime_bundle.verify(path, expected)
    except (OSError, ValueError):
        print('Downloading the pinned helper runtime...', flush=True)
        runtime_bundle.download(path)
    print('Checking the runtime archive and native dependencies before administrator installation...', flush=True)
    with tempfile.TemporaryDirectory(prefix='verify-', dir=folder) as temporary:
        runtime_bundle.stage(path, Path(temporary)/'python')
    return path


def readiness(path, timeout=20):
    from .experience import status
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        report = status(path)
        if report['state'] in ('running','paused'):
            print('Device routing is running. Use kefir add/remove/status.' if report['state']=='running'
                  else 'Service started; exceptions are paused. Use kefir status and check the selected VPN.')
            return
        time.sleep(.25)
    raise RuntimeError('Service start was requested, but readiness is not confirmed. Use kefir status; the installation was retained for diagnosis.')


def device_setup(path, yes):
    if os.geteuid() == 0:
        raise ValueError('Run kefir setup as your normal user; it requests administrator authentication only for installation')
    if not service.matches(path):
        print('Device background mode installs a protected helper and enables it for future system boots.\n'
              'It manages only Kefir IPv4 exceptions; it does not install or reconfigure your VPN.\n'
              'Administrator authentication is required for installation and service start/stop. Daily add/remove commands run as your user.')
        if not yes('Download and install the background helper now?'):
            print('Policy saved. Run kefir setup again to install later; start --foreground remains available with administrator access.')
            return
        # Do all preparation before opening sudo's administrator prompt.
        runtime = archive()
        print('Runtime verified. macOS will now request administrator authentication.', flush=True)
        subprocess.run(['/usr/bin/sudo', sys.executable, '-I', '-m', 'kefir.device_service',
                        'install', '--config', str(path.resolve()), '--runtime-archive', str(runtime)], check=True)
        if not service.matches(path):
            raise RuntimeError('Installer returned without a matching protected registration; service was not started')
    else:
        print('The protected helper is already installed for this configuration.')
    if yes('Start device routing now?'):
        service.control(path, 'start')
        readiness(path)
    else:
        print('Service installed for future boots. Use kefir start when ready; kefir uninstall removes boot startup and the helper.')


def uninstall(path):
    if service.matches(path):
        if os.geteuid() == 0:
            return service.uninstall(path)
        subprocess.run(['/usr/bin/sudo', sys.executable, '-I', '-m', 'kefir.device_service',
                        'uninstall', '--config', str(path.resolve())], check=True)
        return 0
    from . import config, service as browser
    if config.read(path).get('backend') == 'mac-browser':
        browser.startup(path, False)
        return browser.stop(path)
    print('No device helper is installed for this configuration. Your saved policy is unchanged.')
    return 0


def upgrade(path):
    from .device_upgrade import transaction
    if os.geteuid() == 0:
        raise ValueError('Run kefir upgrade as your normal user; administrator authentication is requested after preparation')
    pending = transaction().exists()
    if not pending:
        if not service.matches(path):
            raise ValueError('No protected device helper is installed for this configuration. Use kefir setup first.')
        if service.registration().get('helper_revision') == service.revision():
            print('The protected helper is already up to date.')
            return 0
    # Recovery must work without downloading anything, including offline.
    runtime = None if pending else archive()
    command = ['/usr/bin/sudo', sys.executable, '-I', '-m', 'kefir.device_service',
               'upgrade', '--config', str(path.resolve())]
    if runtime is not None:
        command += ['--runtime-archive', str(runtime)]
    print('Updating the protected helper requires administrator authentication.', flush=True)
    subprocess.run(command, check=True)
    return 0
