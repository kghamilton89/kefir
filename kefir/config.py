"""Validated, versioned policy storage. No VPN credentials are needed."""
import ipaddress
import json
import os
from pathlib import Path
import re
import tempfile

MODES = ("device", "gateway", "server")


def default_path():
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "kefir/config.json"


def target(value):
    value = value.strip().lower()
    try:
        return str(ipaddress.ip_network(value, strict=False))
    except ValueError:
        pass
    value = value.removesuffix(".")
    try:
        value = value.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ValueError("Invalid domain name") from exc
    labels = value.split(".")
    if (len(value) > 253 or len(labels) < 2 or labels[-1].isdigit()
            or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", x) for x in labels)):
        raise ValueError("Enter a domain or IP/CIDR, without a URL, path, port, or wildcard")
    return value


def validate(data):
    if not isinstance(data, dict) or data.get("schema") != 1:
        raise ValueError("Unsupported configuration schema")
    if data.get("mode") not in MODES:
        raise ValueError("Invalid operating mode")
    if data.get("routing") not in ("listed-vpn", "listed-direct"):
        raise ValueError("Invalid routing policy")
    if data.get("on_disconnect") not in ("block", "direct"):
        raise ValueError("Invalid disconnect policy")
    for key in ("subdomains", "autostart"):
        if type(data.get(key)) is not bool:
            raise ValueError(f"{key} must be true or false")
    interface = data.get("interface")
    if not isinstance(interface, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{0,15}", interface):
        raise ValueError("Invalid tunnel interface name")
    sites = data.get("sites")
    if not isinstance(sites, list) or not all(isinstance(x, str) for x in sites):
        raise ValueError("sites must be a list of domains or IP/CIDRs")
    data = dict(data)
    data["sites"] = sorted(set(target(x) for x in sites))
    return data


def read(path):
    try:
        return validate(json.loads(path.read_text()))
    except FileNotFoundError as exc:
        raise ValueError("No configuration yet. Run kefir setup first.") from exc


def write(path, data):
    data = validate(data)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(prefix=".kefir-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(data, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
