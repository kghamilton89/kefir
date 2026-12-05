#!/usr/bin/env python3
"""Build from sdist, verify wheel contents, test installed CLI, gate Bandit."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def main():
    with tempfile.TemporaryDirectory(prefix='kefir-package-') as directory:
        work = Path(directory)
        # build's default builds the wheel FROM the sdist, testing both artifacts.
        run(sys.executable, '-m', 'build', '--outdir', str(work / 'artifacts'), str(ROOT))
        wheel, = (work / 'artifacts').glob('*.whl')
        source = {str(p.relative_to(ROOT)): p.read_bytes() for p in (ROOT / 'kefir').rglob('*')
                  if p.is_file() and p.suffix in ('.py', '.json')}
        with zipfile.ZipFile(wheel) as archive:
            packaged = {name: archive.read(name) for name in archive.namelist()
                        if name.startswith('kefir/') and not name.endswith('/')}
        if packaged != source:
            raise RuntimeError('Wheel contents differ from source package (including runtime manifest)')
        run(sys.executable, '-m', 'venv', str(work / 'installed'))
        python = work / 'installed/bin/python'
        run(str(python), '-m', 'pip', 'install', '--no-deps', str(wheel), cwd=work)
        run(str(work / 'installed/bin/kefir'), '--help', cwd=work)
        run(str(python), '-I', '-c',
            'import importlib.resources,json; '
            'json.loads(importlib.resources.files("kefir").joinpath("runtime-manifest.json").read_text())',
            cwd=work)
        report = work / 'bandit.json'
        result = subprocess.run([sys.executable, '-m', 'bandit', '-r', str(ROOT / 'kefir'),
                                 '-f', 'json', '-o', str(report)], check=False)
        data = json.loads(report.read_text())
        blocking = [finding for finding in data['results'] if finding['issue_severity'] in ('MEDIUM', 'HIGH')]
        for finding in data['results']:
            print(f"{finding['issue_severity']} {finding['test_id']} "
                  f"{Path(finding['filename']).relative_to(ROOT)}:{finding['line_number']}: "
                  f"{finding['issue_text']}")
        if result.returncode not in (0, 1) or data.get('errors') or blocking:
            raise RuntimeError(f"Bandit failed: exit={result.returncode}, errors={data.get('errors')}, blocking={len(blocking)}")
        print('PASS: sdist, wheel contents, installed CLI, runtime manifest and source scan')


if __name__ == '__main__':
    main()
