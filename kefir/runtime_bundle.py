"""Pinned, relocatable helper runtime. Downloads never require administrator access."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
from urllib.parse import urlsplit

MANIFEST = Path(__file__).with_name('runtime-manifest.json')
MAGIC = {bytes.fromhex(x) for x in ('feedface','cefaedfe','feedfacf','cffaedfe','cafebabe','bebafeca','cafebabf','bfbafeca')}
MAX_EXPANDED = 512 * 1024 * 1024


def pin(architecture=None):
    data = json.loads(MANIFEST.read_text())
    architecture = architecture or platform.machine()
    if architecture not in data['assets']:
        raise ValueError('The helper runtime supports macOS arm64 and x86_64 only')
    return data['assets'][architecture]


def checksum(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def verify(archive, expected):
    if Path(archive).stat().st_size != expected['size'] or checksum(archive) != expected['sha256']:
        raise ValueError('Runtime archive does not match the pinned size and SHA-256')


def require_https(url):
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise ValueError('Runtime downloads and redirects require HTTPS without URL credentials')
    return url


class HTTPSRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, newurl):
        require_https(newurl)
        return super().redirect_request(request, response, code, message, headers, newurl)


def download(destination, architecture=None):
    if os.geteuid() == 0:
        raise ValueError('Download runtime artifacts as your normal user, not root')
    expected = pin(architecture)
    require_https(expected['url'])
    opener = urllib.request.build_opener(HTTPSRedirectHandler())
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=destination.parent, prefix='.download-')
    try:
        with os.fdopen(fd, 'wb') as stream, opener.open(expected['url'], timeout=60) as response:
            count = 0
            while chunk := response.read(1024*1024):
                count += len(chunk)
                if count > expected['size']:
                    raise ValueError('Download exceeds pinned archive size')
                stream.write(chunk)
        verify(name, expected)
        os.replace(name, destination)
    finally:
        Path(name).unlink(missing_ok=True)
    return destination


def extract(archive, destination):
    """Extract only a bounded tree of ordinary files and internal relative links."""
    destination = Path(destination)
    if destination.exists():
        raise ValueError('Extraction requires a new directory')
    with tarfile.open(archive, 'r:gz') as source:
        members, expanded_size = [], 0
        for member in source:
            expanded_size += member.size
            if len(members) >= 20000 or expanded_size > MAX_EXPANDED:
                raise ValueError('Runtime archive exceeds extraction limits')
            members.append(member)
        names, links = set(), set()
        for member in members:
            parts = PurePosixPath(member.name).parts
            if not parts or parts[0] != 'python' or '..' in parts or member.name.startswith('/'):
                raise ValueError('Runtime archive path escapes python/')
            name = str(PurePosixPath(member.name))
            if name in names:
                raise ValueError('Duplicate runtime archive path')
            names.add(name)
            if not (member.isdir() or member.isfile() or member.issym()):
                raise ValueError('Special files and hard links are not permitted in the runtime archive')
            if member.issym():
                links.add(name)
                target = PurePosixPath(member.linkname)
                # Resolve lexical .. before any filesystem mutation.
                normalized = os.path.normpath(str(PurePosixPath(name).parent / target))
                if target.is_absolute() or not (normalized == 'python' or normalized.startswith('python/')):
                    raise ValueError('Runtime archive link escapes python/')
        for name in names:
            if any(str(parent) in links for parent in PurePosixPath(name).parents):
                raise ValueError('Archive writes through a symlink')
        destination.mkdir(mode=0o755)
        try:
            for member in members:
                target = destination/member.name
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
                if member.isdir():
                    target.mkdir(exist_ok=True, mode=0o755)
                elif member.isfile():
                    with source.extractfile(member) as incoming, target.open('xb') as output:
                        shutil.copyfileobj(incoming, output)
                    target.chmod(0o755 if member.mode & 0o111 else 0o644)
            for member in members:
                if member.issym():
                    (destination/member.name).symlink_to(member.linkname)
            root = (destination/'python').resolve()
            for item in root.rglob('*'):
                if item.is_symlink() and not item.resolve(strict=True).is_relative_to(root):
                    raise ValueError('Runtime symlink chain escapes the bundle')
        except BaseException:
            shutil.rmtree(destination)
            raise
    return destination/'python'


def load_commands(text):
    """Extract Mach-O dependency and search-path commands from otool -l."""
    libraries, rpaths = [], []
    command = None
    for line in text.splitlines():
        value = line.strip()
        if value.startswith('cmd '):
            command = value[4:]
        elif value.startswith('name ') and command in ('LC_LOAD_DYLIB','LC_LOAD_WEAK_DYLIB','LC_REEXPORT_DYLIB','LC_LOAD_UPWARD_DYLIB','LC_LAZY_LOAD_DYLIB'):
            libraries.append(value[5:].rsplit(' (offset ', 1)[0])
        elif value.startswith('path ') and command == 'LC_RPATH':
            rpaths.append(value[5:].rsplit(' (offset ', 1)[0])
        elif command == 'LC_DYLD_ENVIRONMENT':
            raise ValueError('Runtime binary embeds a dynamic-loader environment override')
    return libraries, rpaths


def system_library(value):
    normalized = os.path.normpath(value)
    return normalized.startswith('/usr/lib/') or normalized.startswith('/System/Library/')


def resolve_reference(value, binary, executable, root, rpaths=()):
    def expanded(text):
        return text.replace('@loader_path', str(binary.parent)).replace('@executable_path', str(executable.parent))
    if system_library(value):
        # System libraries may live only in the dyld shared cache.
        return value
    choices = ([expanded(base) + value[len('@rpath'):] for base in rpaths]
               if value.startswith('@rpath/') else [expanded(value)])
    for choice in choices:
        if system_library(choice):
            return choice
        path = Path(choice)
        if path.is_absolute() and path.exists() and path.resolve().is_relative_to(root.resolve()):
            return str(path.resolve())
    raise ValueError(f'Unresolved or external native dependency: {value} in {binary.name}')


def audit(root):
    root = Path(root).resolve()
    executable = (root/'bin/python3').resolve(strict=True)
    binaries = {}
    for item in root.rglob('*'):
        if item.is_file() and not item.is_symlink():
            with item.open('rb') as stream:
                magic = stream.read(4)
            if magic in MAGIC:
                output = subprocess.run(['/usr/bin/otool','-l',str(item)], capture_output=True,
                                        text=True, check=True, timeout=15).stdout
                binaries[item] = load_commands(output)
    if executable not in binaries:
        raise ValueError('Bundle has no recognized native Python executable')
    executable_paths = binaries[executable][1]
    report = []
    for binary, (libraries, rpaths) in binaries.items():
        # Validate even unused search paths: none may reference writable prefixes.
        for rpath in rpaths:
            resolve_reference(rpath, binary, executable, root)
        resolved = [resolve_reference(value, binary, executable, root, [*rpaths, *executable_paths]) for value in libraries]
        report.append(dict(file=str(binary.relative_to(root)), dependencies=resolved))
    return dict(schema=1, native_files=len(report), binaries=report)


def stage(archive, destination):
    # A root-owned immutable copy closes the verify/extract TOCTOU window during
    # installation; the same procedure is usable for unprivileged preparation.
    destination = Path(destination)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix='.runtime-') as temporary:
        snapshot = Path(temporary)/'runtime.tar.gz'
        with Path(archive).open('rb') as source, snapshot.open('xb') as output:
            remaining = pin()['size']+1
            while remaining and (chunk := source.read(min(1024*1024, remaining))):
                output.write(chunk)
                remaining -= len(chunk)
        verify(snapshot, pin())
        root = extract(snapshot, Path(temporary)/'expanded')
        report = audit(root)
        if destination.exists():
            raise ValueError('Runtime destination already exists')
        root.rename(destination)
    # Re-audit after relocation, including all native reference resolution.
    return audit(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('download','prepare','audit'))
    parser.add_argument('path', type=Path)
    parser.add_argument('--destination', type=Path)
    args = parser.parse_args()
    if args.action == 'download':
        print(download(args.path))
    elif args.action == 'prepare':
        if args.destination is None:
            parser.error('--destination is required')
        print(json.dumps(stage(args.path, args.destination), indent=2))
    else:
        print(json.dumps(audit(args.path), indent=2))


if __name__ == '__main__':
    main()
