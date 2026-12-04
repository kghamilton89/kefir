"""Linux executable selection independent of the invoking user's PATH."""
import os
from pathlib import Path
import stat

DIRECTORIES = ('/usr/sbin', '/usr/bin', '/sbin', '/bin', '/usr/local/sbin', '/usr/local/bin')
ALLOWED = frozenset(('ip', 'nft', 'dnsmasq', 'awg', 'wg', 'ss', 'ping', 'systemctl'))


def trusted(path):
    """Require root ownership and no group/other write on both symlink paths."""
    path = Path(path)
    for candidate in (path, *path.parents):
        info = candidate.lstat()
        if info.st_uid != 0 or (not stat.S_ISLNK(info.st_mode) and info.st_mode & 0o022):
            raise ValueError('Untrusted system executable path: '+str(candidate))
    resolved = path.resolve(strict=True)
    if resolved != path:
        trusted(resolved)
    if not resolved.is_file() or not os.access(resolved, os.X_OK):
        raise ValueError('System executable must be an executable regular file')
    return str(resolved)


def executable(name):
    if name not in ALLOWED:
        raise ValueError('Unsupported system command')
    for directory in DIRECTORIES:
        candidate = Path(directory)/name
        if candidate.exists() or candidate.is_symlink():
            # Refuse a poisoned earlier candidate rather than silently skipping it.
            return trusted(candidate)
    raise FileNotFoundError('Required system command is unavailable: '+name)


def available(name):
    try:
        executable(name)
        return True
    except FileNotFoundError:
        return False


def environment():
    # No inherited dynamic-loader variables or command-search overrides.
    return {'PATH': ':'.join(DIRECTORIES), 'LANG': 'C', 'LC_ALL': 'C'}
