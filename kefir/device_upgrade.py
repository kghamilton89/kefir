"""Recoverable replacement of a protected device helper; never edits user policy."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import plistlib
import shutil
import stat
import time

from . import device_service as service


def transaction():
    return service.ROOT.parent/'device-upgrade'


def ensure_idle():
    if transaction().exists():
        raise ValueError('A helper upgrade is in progress or needs recovery. Run kefir upgrade before changing the service.')


@contextmanager
def operation():
    """Hold a shared maintenance lock throughout normal service mutations."""
    path = service.ROOT.parent/'device-upgrade.lock'
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        # Legacy installations predate this lock; their first upgrade creates it.
        ensure_idle()
        yield
        return
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError('Untrusted helper upgrade lock')
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError('A helper upgrade is running; retry after it finishes') from exc
        ensure_idle()
        yield
    finally:
        os.close(fd)


@contextmanager
def locked():
    """Do not allow two privileged upgrade/recovery processes to interleave."""
    service.protected(service.ROOT.parent)
    path = service.ROOT.parent/'device-upgrade.lock'
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError('Untrusted helper upgrade lock')
        os.fchmod(fd, 0o644)  # Normal-user start/stop must be able to take a shared lock.
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError('Another helper upgrade is running; try again after it finishes') from exc
        yield
    finally:
        os.close(fd)


def save(folder, record):
    temporary = folder/'journal.tmp'
    with temporary.open('w') as stream:
        json.dump(record, stream)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.chmod(0o644)
    temporary.replace(folder/'journal.json')


def discard(folder):
    # Keep the journal until backup removal completes, so interrupted cleanup is retryable.
    for item in folder.iterdir():
        if item.name == 'journal.json':
            continue
        if item.is_dir() and not item.is_symlink():
            shutil.rmtree(item)
        else:
            item.unlink()
    (folder/'journal.json').unlink(missing_ok=True)
    folder.rmdir()


def replace_plist(contents):
    temporary = transaction()/'replacement.plist'
    with temporary.open('wb') as stream:
        stream.write(contents)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.chmod(0o644)
    temporary.replace(service.PLIST)


def loaded():
    return service.launch(['print', 'system/'+service.LABEL], check=False).returncode == 0


def quiesce():
    """Unload even if an interrupted swap left mismatched registration/plist files."""
    if loaded():
        service.launch(['bootout', 'system/'+service.LABEL])
    service.wait_unloaded()
    service.recover_after_stop(allow_missing=True)


def ready(path, timeout=30):
    from .experience import status
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        report = status(path)
        if report['state'] in ('running', 'paused') and report.get('heartbeat_fresh') and report.get('process_alive'):
            return
        time.sleep(.25)
    raise RuntimeError('Replacement helper did not report a fresh heartbeat')


def restore(folder, record):
    """Idempotent rollback, including interruption between either directory rename."""
    quiesce()
    backup = folder/'previous'
    if backup.exists():
        if service.ROOT.exists():
            shutil.rmtree(service.ROOT)
        backup.rename(service.ROOT)
    if not service.ROOT.exists():
        raise RuntimeError('Previous helper is missing; upgrade recovery retained for inspection')
    previous_plist = folder/'previous.plist'
    if previous_plist.exists():
        replace_plist(previous_plist.read_bytes())
    if record['was_loaded']:
        # Clear stopped/stale status so readiness cannot accept the previous worker.
        (service.ROOT/'status.json').unlink(missing_ok=True)
        service.control(Path(record['config']), 'start', maintenance=True)
        ready(Path(record['config']))
    discard(folder)


def prepare(folder, record, archive):
    from .runtime_bundle import stage, pin
    destination = folder/'next'
    destination.mkdir(mode=0o755)
    report = stage(archive, destination/'runtime')
    python = service.runtime_check(destination/'runtime/bin/python3')
    new_record = dict(record, python=str(service.ROOT/'runtime/bin/python3'))
    service.write_snapshot(destination, new_record)
    (destination/'runtime-audit.json').write_text(json.dumps(dict(archive=pin(), native=report), indent=2))
    (destination/'runtime-audit.json').chmod(0o644)
    # Compile/import the staged protected code before touching the live helper.
    service.subprocess.run([str(python), '-I', '-S', '-c',
        'import sys; sys.path.insert(0, sys.argv[1]); from kefir import device_service, macos',
        str(destination/'code')], check=True, capture_output=True, text=True, timeout=20)
    return destination, new_record


def upgrade(path, archive=None):
    service.require_admin()
    path = path.resolve()
    uid = int(os.environ.get('SUDO_UID', '-1'))
    if uid <= 0:
        raise ValueError('Run kefir upgrade from the registered user account; SUDO_UID is required')
    with locked():
        folder = transaction()
        if folder.exists():
            service.protected(folder)
            journal = folder/'journal.json'
            if not journal.exists():
                # Only the mkdir/journal-write window may lack a journal.
                if (folder/'previous').exists():
                    raise RuntimeError('Upgrade backup has no journal; retained for inspection')
                discard(folder)
            else:
                service.protected(journal)
                pending = json.loads(journal.read_text())
                if pending['config'] != str(path) or pending['uid'] != uid:
                    raise ValueError('Pending upgrade belongs to another configuration or user')
                if pending['phase'] == 'committed':
                    discard(folder)
                    print('Completed cleanup of the previous helper upgrade.')
                    return 0
                if pending['phase'] == 'preparing':
                    discard(folder)  # No live state was changed yet.
                else:
                    restore(folder, pending)
                print('Recovered the interrupted upgrade. Previous helper retained; run kefir upgrade again to update.')
                return 0
        record = service.registration()
        if record['config'] != str(path) or record['uid'] != uid:
            raise ValueError('Upgrade must use the installed helper’s configuration and registered user')
        service.read_policy(path, uid, record['vpn_service'])
        if time.time() >= record.get('expires_at', float('inf')):
            raise ValueError('The bounded smoke test has expired; clean up its helper')
        service.protected(service.PLIST)
        previous_plist = service.PLIST.read_bytes()
        if plistlib.loads(previous_plist) != service.specification(record['python']):
            raise ValueError('Installed launch configuration does not match its registration')
        if record.get('helper_revision') == service.revision():
            print('The protected helper is already up to date.')
            return 0
        if archive is None:
            raise ValueError('Upgrade requires a verified --runtime-archive')
        pending = dict(schema=1, config=str(path), uid=uid, was_loaded=loaded(), phase='preparing')
        folder.mkdir(mode=0o755)
        save(folder, pending)
        try:
            (folder/'previous.plist').write_bytes(previous_plist)
            destination, new_record = prepare(folder, record, archive)
            # Verify policy again after potentially lengthy preparation; never repin a changed VPN.
            service.read_policy(path, uid, record['vpn_service'])
            pending['phase'] = 'switching'
            save(folder, pending)
            quiesce()
            service.ROOT.rename(folder/'previous')
            destination.rename(service.ROOT)
            service.runtime_check(Path(new_record['python']))
            replace_plist(plistlib.dumps(service.specification(new_record['python'])))
            if pending['was_loaded']:
                service.control(path, 'start', maintenance=True)
                ready(path)
            pending['phase'] = 'committed'
            save(folder, pending)
        except BaseException as exc:
            try:
                if pending['phase'] == 'preparing':
                    discard(folder)
                else:
                    restore(folder, pending)
            except BaseException as recovery:
                raise RuntimeError('Upgrade failed and recovery is incomplete. Helper backups were retained; run kefir upgrade again.') from recovery
            raise RuntimeError('Upgrade failed; the previous helper was retained and its service state restored.') from exc
        discard(folder)
        print('Protected helper upgraded. Your policy and VPN are unchanged. ' +
              ('Service restarted.' if pending['was_loaded'] else 'Service remains stopped.'))
        return 0
