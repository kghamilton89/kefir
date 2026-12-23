#!/usr/bin/env python3
"""Run the isolated Linux lab matrix on a dedicated Docker host."""
import argparse
from pathlib import Path
import signal
import subprocess
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]


def run(*args, timeout=600):
    return subprocess.run(args, cwd=ROOT, check=True, timeout=timeout)


def interrupted(signum, frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--skip-build', action='store_true', help='Reuse existing lab images for local iteration')
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, interrupted)
    if not args.skip_build:
        for suffix in ('', '.systemd', '.awg'):
            run('docker', 'build', '-f', f'lab/Dockerfile{suffix}', '-t',
                'kefir-lab' + suffix.replace('.', '-'), '.', timeout=1800)
    results = []
    for scenario, image, systemd, multi in (
        ('wireguard-single', 'kefir-lab', False, False),
        ('wireguard-multi-systemd', 'kefir-lab-systemd', True, True),
        ('amneziawg-multi', 'kefir-lab-awg', False, True),
    ):
        name = 'kefir-ci-' + uuid.uuid4().hex[:12]
        started = time.monotonic()
        command = ['docker', 'run', '--name', name, '--network', 'none', '--user', '0:0',
                   '--cap-add', 'NET_ADMIN', '--cap-add', 'SYS_ADMIN',
                   '--security-opt', 'apparmor=unconfined',
                   '--security-opt', 'systempaths=unconfined',
                   '-v', f'{ROOT}:/work:ro']
        if multi:
            command += ['-e', 'KEFIR_LAB_MULTI=1']
        if image.endswith('-awg'):
            command += ['--device', '/dev/net/tun']
        if systemd:
            command += ['-d', '--cgroupns', 'private', '--tmpfs', '/run', '--tmpfs', '/run/lock',
                        image, '/bin/sh', '-c', 'mount -o remount,rw /sys/fs/cgroup && exec /sbin/init']
        else:
            command += [image]
        print(f'Running {scenario}', flush=True)
        try:
            run(*command)
            if systemd:
                # Wait for actual systemd startup; no fixed sleep or external VPN needed.
                deadline = time.monotonic() + 60
                while True:
                    ready = subprocess.run(
                        ['docker', 'exec', '--user', '0:0', name, 'systemctl', 'is-system-running'],
                        check=False, capture_output=True, text=True, timeout=10)
                    if (ready.returncode, ready.stdout.strip()) in ((0, 'running'), (1, 'degraded')):
                        break
                    if time.monotonic() >= deadline:
                        raise RuntimeError(f'Systemd did not boot: {ready.stdout} {ready.stderr}')
                    time.sleep(0.5)
                # Minimal containers can lack optional host services; the actual
                # Kefir unit's health is checked by the systemd lab itself.
                run('docker', 'exec', '--user', '0:0', '-e', 'KEFIR_LAB_MULTI=1', name,
                    'python3', 'lab/integration.py')
        finally:
            run('docker', 'rm', '-f', name, timeout=30)
        results.append((scenario, time.monotonic() - started))
    for scenario, seconds in results:
        print(f'PASS: {scenario}: {seconds:.1f}s')


if __name__ == '__main__':
    main()
