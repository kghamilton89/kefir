"""Scan built release inputs; keep raw reports under ignored build/security/.

Run with the isolated security-tools Python. Requires ClamAV and a fresh database.
No scan deletes/quarantines files, uploads artifacts, or changes network settings.
"""
import argparse
from datetime import datetime, timezone
import email
import hashlib
import importlib.metadata
import json
from pathlib import Path
import subprocess
import sys
import zipfile


def run(args, log):
    result = subprocess.run(args, capture_output=True, text=True, timeout=600)
    log.write_text(result.stdout+result.stderr)
    return result.returncode


def sha256(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--artifacts',type=Path,required=True)
    p.add_argument('--runtime',type=Path,required=True,help='Pinned runtime archive shipped with device mode')
    p.add_argument('--clam-db',type=Path,required=True)
    p.add_argument('--clamscan',default='/opt/homebrew/bin/clamscan')
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    if args.output.exists():raise ValueError('Choose a new output directory; previous evidence is not overwritten')
    files=sorted(args.artifacts.glob('*.whl'))+sorted(args.artifacts.glob('*.tar.gz'))
    wheels=[f for f in files if f.suffix=='.whl']
    if len(wheels)!=1 or not files or not args.runtime.is_file():raise ValueError('Supply one built wheel, release artifacts and the pinned runtime')
    from_root=Path(__file__).resolve().parents[1]
    # A clean tracked tree binds the source scan to an actual commit.
    dirty=subprocess.check_output(['git','status','--porcelain'],cwd=from_root,text=True).strip()
    if dirty:raise ValueError('Commit the reviewed source before producing release scan evidence')
    # Bind shipped Python/data files to the scanned source, not only to a filename.
    with zipfile.ZipFile(wheels[0]) as archive:
        for name in archive.namelist():
            if name.startswith('kefir/') and not name.endswith('/'):
                source=from_root/name
                if '..' in Path(name).parts or not source.is_file() or source.read_bytes()!=archive.read(name):
                    raise ValueError('Wheel content differs from scanned source: '+name)
    runtime_hash=sha256(args.runtime)
    pins=json.loads((from_root/'kefir/runtime-manifest.json').read_text())['assets'].values()
    if not any(x['sha256']==runtime_hash and x['size']==args.runtime.stat().st_size for x in pins):
        raise ValueError('Runtime archive is not one of the pinned release inputs')
    args.output.mkdir(parents=True,mode=0o700)
    manifest=dict(started_at=datetime.now(timezone.utc).isoformat(),
                  source_commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=from_root,text=True).strip(),
                  artifacts={str(f):sha256(f) for f in [*files,args.runtime]}, checks={})
    manifest['tools']={name:importlib.metadata.version(name) for name in ('bandit','pip-audit','build')}
    manifest['scanner_environment']={d.metadata['Name']:d.version for d in importlib.metadata.distributions()}
    manifest['clamav_version']=subprocess.check_output([args.clamscan,'--database='+str(args.clam_db),'--version'],text=True).strip()
    manifest['signature_files']={f.name:sha256(f) for f in args.clam_db.iterdir() if f.suffix in ('.cvd','.cld')}
    if not manifest['signature_files']:raise ValueError('ClamAV signature databases are required')
    def checkpoint():
        (args.output/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    checkpoint()
    # Retain every severity. Medium/high findings block; low findings remain visible for review.
    bandit_json=args.output/'bandit.json'
    rc=run([sys.executable,'-m','bandit','-r',str(from_root/'kefir'),'-f','json','-o',str(bandit_json)],args.output/'bandit.log')
    report=json.loads(bandit_json.read_text())
    blocking=[x for x in report['results'] if x['issue_severity'] in ('MEDIUM','HIGH')]
    manifest['checks']['bandit']=dict(exit_code=rc,blocking_findings=len(blocking),total_findings=len(report['results']),scan_errors=report.get('errors',[]),passed=rc in (0,1) and not blocking and not report.get('errors'))
    checkpoint()
    with zipfile.ZipFile(wheels[0]) as archive:
        metadata=[n for n in archive.namelist() if n.endswith('.dist-info/METADATA')]
        if len(metadata)!=1:raise ValueError('Ambiguous wheel metadata')
        requirements=email.message_from_bytes(archive.read(metadata[0])).get_all('Requires-Dist',[])
    # No package-index lookup of the unpublished local project. Audit actual dependencies.
    requirement_file=args.output/'runtime-requirements.txt'
    requirement_file.write_text('\n'.join(requirements)+'\n')
    rc=run([sys.executable,'-m','pip_audit','-r',str(requirement_file),'-f','json','-o',str(args.output/'pip-audit.json')],args.output/'pip-audit.log')
    manifest['checks']['pip_audit']=dict(exit_code=rc,passed=rc==0,runtime_requirements=requirements,
                                        scope='Python package dependencies only; excludes CPython and native libraries')
    checkpoint()
    rc=run([args.clamscan,'--database='+str(args.clam_db),'--infected','--alert-exceeds-max=yes',
            '--max-filesize=512M','--max-scansize=1024M',*[str(f) for f in files],str(args.runtime)],args.output/'clamav.log')
    manifest['checks']['clamav']=dict(exit_code=rc,passed=rc==0)
    manifest['finished_at']=datetime.now(timezone.utc).isoformat()
    manifest['automated_checks_passed']=all(x['passed'] for x in manifest['checks'].values())
    manifest['release_approved']=False
    manifest['note']='Human review of remaining findings, native runtime vulnerabilities and final artifact provenance is required. These scans are not security certification.'
    checkpoint()
    print(json.dumps(manifest['checks'],indent=2))
    return 0 if manifest['automated_checks_passed'] else 1


if __name__=='__main__':raise SystemExit(main())
