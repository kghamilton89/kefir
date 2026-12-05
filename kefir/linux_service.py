"""Protected systemd service for Linux routing and live destination edits."""
import argparse
from dataclasses import asdict
import json
import hashlib
import os
from pathlib import Path
import platform
import shutil
import signal
import stat
import subprocess
import sys
import time

from . import config, linux, linux_live
from .system_tools import executable, environment, trusted

ROOT=Path('/opt/kefir-service')
UNIT=Path('/etc/systemd/system/kefir.service')
RUNTIME=Path('/run/kefir-service')
LABEL='kefir.service'
PYTHON=Path('/usr/bin/python3')
ENTRY='''import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent / "code"))
from kefir.linux_service import main
main()
'''


def admin():
    if platform.system()!='Linux' or os.geteuid()!=0:
        raise ValueError('Service installation requires root on Linux')


def protected(path):
    path=Path(path).absolute()
    for item in (path,*path.parents):
        info=item.lstat()
        if info.st_uid!=0 or (not stat.S_ISLNK(info.st_mode) and info.st_mode & 0o022):
            raise ValueError('Untrusted helper path: '+str(item))
    resolved=path.resolve(strict=True)
    if resolved!=path:
        protected(resolved)
    return resolved


def read_policy(path,uid,pinned=None):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    try:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=uid or info.st_mode & 0o022 or info.st_size>524288:
            raise ValueError('Policy must be an owner-controlled regular file of at most 512 KiB')
        with os.fdopen(fd,'rb',closefd=False) as stream:
            data=stream.read(524289)
        if len(data)>524288:
            raise ValueError('Policy is too large')
        data=config.validate(json.loads(data))
        if data.get('backend') or (data['mode']=='server' and 'tunnels' not in data):
            raise ValueError('Choose a supported Linux routing policy')
        if pinned is not None and linux_live.topology(data)!=pinned:
            raise ValueError('Tunnel/setup changed. Stop and reinstall the Linux service to authorize it; previous rules remain active.')
        return data
    finally:
        os.close(fd)


def record():
    protected(ROOT/'registration.json')
    return json.loads((ROOT/'registration.json').read_text())


def matches(path):
    try:
        return record()['config']==str(path.resolve())
    except (OSError,ValueError,KeyError):
        return False


def unit_text():
    return f'''[Unit]
Description=Kefir destination routing
Wants=network-online.target
After=network-online.target
StartLimitIntervalSec=0

[Service]
Type=simple
ExecStart={PYTHON} -I -S {ROOT}/entry.py serve
Restart=on-failure
RestartSec=10
KillMode=control-group
TimeoutStopSec=45
UMask=0077
Environment=PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/sbin:/usr/local/bin
Environment=LANG=C LC_ALL=C

[Install]
WantedBy=multi-user.target
'''


def systemctl(*args):
    prefix=[] if os.geteuid()==0 else ['/usr/bin/sudo']
    return subprocess.run([*prefix,executable('systemctl'),*args],capture_output=True,text=True,
                          check=True,timeout=90,env=environment())


def install(path,options):
    admin()
    if ROOT.exists() or ROOT.is_symlink() or UNIT.exists() or UNIT.is_symlink():
        raise ValueError('A Linux service installation exists. Uninstall it before replacing the protected helper.')
    protected(ROOT.parent)
    protected(UNIT.parent)
    trusted(PYTHON)
    # Verify isolated system Python before installing or enabling a service.
    subprocess.run([str(PYTHON),'-I','-S','-c','import sys; assert sys.version_info >= (3,11)'],
                   check=True,capture_output=True,timeout=10,env=environment())
    uid=int(os.environ.get('SUDO_UID',os.geteuid()))
    path=path.resolve()
    data=read_policy(path,uid)
    options.validate()
    initial=linux_live.create(data,RUNTIME,options)
    initial.preflight()  # Refuse missing tools/tunnels and conflicting routing before enabling boot startup.
    ROOT.mkdir(mode=0o755)
    ROOT.chmod(0o755)
    unit_created=False
    try:
        package=ROOT/'code/kefir'
        package.mkdir(parents=True,mode=0o755)
        (ROOT/'code').chmod(0o755)
        for source in Path(__file__).parent.iterdir():
            if source.suffix in ('.py','.json'):
                (package/source.name).write_bytes(source.read_bytes())
                (package/source.name).chmod(0o644)
        (ROOT/'entry.py').write_text(ENTRY)
        (ROOT/'entry.py').chmod(0o644)
        registration=dict(schema=1,uid=uid,config=str(path),topology=linux_live.topology(data),options=asdict(options),
                          unit_sha256=hashlib.sha256(unit_text().encode()).hexdigest())
        (ROOT/'registration.json').write_text(json.dumps(registration))
        (ROOT/'registration.json').chmod(0o644)
        with UNIT.open('x') as stream:
            unit_created=True
            stream.write(unit_text())
        UNIT.chmod(0o644)
        systemctl('daemon-reload')
        systemctl('enable',LABEL)
    except BaseException:
        if unit_created:
            # Do not hide an enable operation that succeeded before a later failure.
            try:
                systemctl('disable',LABEL)
            except subprocess.SubprocessError:
                raise RuntimeError('Installation failed; retained helper files because disabling startup failed')
            UNIT.unlink(missing_ok=True)
            systemctl('daemon-reload')
        shutil.rmtree(ROOT)
        raise
    print('Linux helper installed and enabled for boot. Run kefir start. Your VPN tunnels are unchanged.')
    return 0


def control(path,action):
    if not matches(path):
        raise ValueError('No Linux service is installed for this configuration')
    protected(UNIT)
    if hashlib.sha256(UNIT.read_bytes()).hexdigest()!=record().get('unit_sha256'):
        raise ValueError('Installed service unit differs from the expected protected helper')
    if action=='stop':
        # A crashed daemon intentionally leaves protection installed. Explicit
        # stop authorizes cleanup after systemd has killed the whole service group.
        prefix=[] if os.geteuid()==0 else ['/usr/bin/sudo']
        subprocess.run([*prefix,str(PYTHON),'-I','-S',str(ROOT/'entry.py'),'stop'],
                       check=True,timeout=120,env=environment())
    elif action=='restart':
        control(path,'stop')
        systemctl('start',LABEL)
    elif action=='start':
        systemctl('start',LABEL)
    else:
        raise ValueError('Unsupported service action')
    print(f'Linux service {action} completed. Use kefir status to inspect readiness.')
    return 0


def stop():
    admin()
    systemctl('stop',LABEL)
    if (RUNTIME/'journal.json').exists():
        linux.recover(RUNTIME)
    publish('stopped')


def uninstall(path):
    admin()
    if not matches(path):
        raise ValueError('No matching Linux service registration')
    stop()
    systemctl('disable',LABEL)
    UNIT.unlink()
    systemctl('daemon-reload')
    shutil.rmtree(ROOT)
    print('Linux service removed. Your policy and VPN tunnels are unchanged.')
    return 0


def remove(path):
    if not matches(path):
        raise ValueError('No Linux service is installed for this configuration')
    if os.geteuid()==0:
        return uninstall(path)
    subprocess.run(['/usr/bin/sudo',str(PYTHON),'-I','-S',str(ROOT/'entry.py'),'uninstall'],
                   check=True,timeout=120,env=environment())
    return 0


def publish(state,policy=None,message=None):
    data=dict(schema=1,state=state,pid=os.getpid(),updated=time.time(),
              process_start=Path(f'/proc/{os.getpid()}/stat').read_text().split()[21],
              boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
              policy_hash=linux_live.fingerprint(policy) if policy else None,message=message)
    temporary=ROOT/'status.tmp'
    temporary.write_text(json.dumps(data))
    temporary.chmod(0o644)
    temporary.replace(ROOT/'status.json')


def status(path):
    data=config.read(path)
    result=dict(schema=1,backend='linux-service',configured=True,state='not_running',
                config_path=str(path.resolve()),routing=data['routing'],
                destination_count=len(data.get('routes',data['sites'])),autostart_installed=True,boot_service_installed=True,
                connectivity_verified=False,message='Installed Linux background service')
    try:
        state=json.loads((ROOT/'status.json').read_text())
        result.update(state=state['state'],message=state.get('message') or result['message'])
        if state['state']!='stopped':
            try:
                os.kill(state['pid'],0)
            except PermissionError:
                pass
            except ProcessLookupError:
                result['state']='recovering'
            try:
                if (Path('/proc/sys/kernel/random/boot_id').read_text().strip()!=state.get('boot_id') or
                        Path(f"/proc/{state['pid']}/stat").read_text().split()[21]!=state.get('process_start')):
                    result['state']='recovering'
            except FileNotFoundError:
                result['state']='recovering'
            if time.time()-state['updated']>max(60,record()['options']['interval']+60):
                result['state']='stale'
        result['saved_policy_matches_runtime']=state['policy_hash']==linux_live.fingerprint(data)
    except FileNotFoundError:
        pass
    return result


def serve():
    admin()
    registration=record()
    path=Path(registration['config'])
    options=linux.Options(**registration['options'])
    engine=None
    stopping=False
    def stopped(signum,frame):
        nonlocal stopping
        stopping=True
    old={s:signal.signal(s,stopped) for s in (signal.SIGTERM,signal.SIGINT)}
    failed=False
    try:
        publish('starting')
        if (RUNTIME/'journal.json').exists():
            engine=linux_live.resume(RUNTIME,registration['topology'])
        else:
            policy=read_policy(path,registration['uid'],registration['topology'])
            engine=linux_live.create(policy,RUNTIME,options)
            engine.start()
        while not stopping:
            warning=None
            try:
                current=read_policy(path,registration['uid'],registration['topology'])
            except (ValueError,OSError) as exc:
                warning=str(exc)  # Retain the last valid policy on malformed/unavailable input.
            else:
                engine=linux_live.reload_policy(engine,current)
            engine.reconcile()
            publish('running',engine.policy,warning)
            deadline=time.monotonic()+options.interval
            while not stopping and time.monotonic()<deadline:
                time.sleep(.1)
    except BaseException:
        failed=True
        if engine and engine.active:
            for family in (4,6):
                engine.route(family,False)
        publish('recovering',engine.policy if engine else None,'Worker failed; protection retained for restart')
        raise
    finally:
        if engine:
            if not failed and engine.active:
                engine.stop()
                publish('stopped')
            elif failed:
                linux_live.stop_dns(engine)
                if engine.lock is not None:
                    os.close(engine.lock)
        for sig,handler in old.items():
            signal.signal(sig,handler)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('serve','stop','uninstall'))
    args=parser.parse_args()
    if args.action=='serve':
        serve()
    elif args.action=='stop':
        stop()
    else:
        uninstall(Path(record()['config']))
