"""Private per-configuration runtime observations; never connectivity guarantees."""
import hashlib
import json
import os
from pathlib import Path
import tempfile


def fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def runtime_path(path):
    path = Path(path).resolve()
    key = hashlib.sha256(str(path).encode()).hexdigest()[:16]
    return path.parent / ('.kefir-runtime-' + key + '.json')


def write(path, data):
    fd, tmp = tempfile.mkstemp(prefix='.kefir-runtime-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(data, stream)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
