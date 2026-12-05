"""Export a small public scan snapshot; omit local paths and raw findings."""
import argparse
from datetime import datetime
import html
import json
from pathlib import Path
import re


def summary(manifest):
    commit=manifest['source_commit']
    if not re.fullmatch(r'[0-9a-f]{40}',commit):raise ValueError('Expected a full scanned commit hash')
    checks=manifest['checks']
    passed=(manifest.get('automated_checks_passed') is True
            and all(checks.get(name,{}).get('passed') is True for name in ('bandit','pip_audit','clamav'))
            and checks['bandit'].get('blocking_findings')==0
            and not checks['bandit'].get('scan_errors')
            and checks['bandit'].get('exit_code') in (0,1)
            and all(checks[name].get('exit_code')==0 for name in ('pip_audit','clamav')))
    artifacts={}
    for path,digest in manifest['artifacts'].items():
        name=Path(path).name
        if not re.fullmatch(r'[A-Za-z0-9_.-]+',name) or not re.fullmatch(r'[0-9a-f]{64}',digest):
            raise ValueError('Invalid artifact identity')
        if name in artifacts:raise ValueError('Duplicate artifact basename')
        artifacts[name]=digest
    if not artifacts:raise ValueError('No scanned artifacts')
    return dict(scanned_commit=commit,scan_date=datetime.fromisoformat(manifest['finished_at']).date().isoformat(),
                automated_checks_passed=passed,tools=manifest['tools'],clamav_version=manifest['clamav_version'],
                bandit=dict(blocking_findings=checks['bandit']['blocking_findings'],total_findings=checks['bandit']['total_findings']),
                python_runtime_dependency_count=len(checks['pip_audit']['runtime_requirements']),
                artifact_sha256=artifacts,
                limits=['Snapshot of the listed commit/artifacts; not continuous CI.',
                        'Low-severity source findings require review; passed does not mean zero findings.',
                        'Python dependency audit excludes CPython and native libraries.',
                        'No security certification or release approval.'])


def render(report, directory):
    directory.mkdir(parents=True,exist_ok=True)
    (directory/'security-scan.json').write_text(json.dumps(report,indent=2)+'\n')
    short=report['scanned_commit'][:7]
    result='passed' if report['automated_checks_passed'] else 'failed'
    color='#287d3c' if result=='passed' else '#b42318'
    title=html.escape(f"Security scan {result}: {short}, {report['scan_date']}; snapshot only")
    (directory/'security-scan.svg').write_text(f'''<svg xmlns="http://www.w3.org/2000/svg" width="220" height="20" role="img" aria-label="{title}">
<title>{title}</title><rect width="150" height="20" fill="#555"/><rect x="150" width="70" height="20" fill="{color}"/>
<g fill="#fff" font-family="Verdana,DejaVu Sans,sans-serif" font-size="11" text-anchor="middle"><text x="75" y="14">security scan {short}</text><text x="185" y="14">{result}</text></g></svg>\n''')
    counts=report['bandit']
    lines=[f"# Security scan snapshot — {report['scan_date']}", '',
           f"**Automated checks: {result}.** Scanned commit: [{short}](https://github.com/kghamilton89/kefir/commit/{report['scanned_commit']}).",'',
           f"- Bandit: {counts['blocking_findings']} medium/high findings; {counts['total_findings']} total findings.",
           f"- Python runtime dependencies audited: {report['python_runtime_dependency_count']}.",
           '- ClamAV: '+report['clamav_version']+'.','',
           'See [tool versions and artifact SHA-256 hashes](security-scan.json). Detailed local findings are not published here.', '',
           'This badge is a dated snapshot, not a live CI status. Later commits and rebuilt artifacts need another scan. Low-severity subprocess flags remain visible in the scan results; a passing threshold does not mean zero findings. CPython/native-library advisory review and platform acceptance are separate. No security certification or release approval is implied.','']
    (directory/'security-scan.md').write_text('\n'.join(lines))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('manifest',type=Path)
    p.add_argument('--output',type=Path,default=Path('docs'))
    args=p.parse_args()
    render(summary(json.loads(args.manifest.read_text())),args.output)

if __name__=='__main__':main()
