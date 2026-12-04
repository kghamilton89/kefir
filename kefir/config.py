"""Validated, versioned policy storage. No VPN credentials are needed."""
import ipaddress
import json
import os
from pathlib import Path
import re
import tempfile
from contextlib import contextmanager

MODES = ("device", "gateway", "server")


def default_path():
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "kefir/config.json"


def target(value):
    value = value.strip().lower()
    try:
        network = ipaddress.ip_network(value, strict=False)
        if getattr(network.network_address, 'scope_id', None) is not None:
            raise ValueError('Scoped addresses are not supported in destination policies')
        return str(network)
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
    if type(data.get('dual_stack', False)) is not bool:
        raise ValueError('dual_stack must be a boolean')
    if data.get('dual_stack') and data.get('backend') not in ('mac-routes', 'mac-browser'):
        raise ValueError('dual_stack requires a configured macOS backend')
    if 'vpn_service' in data:
        import uuid
        identity = data['vpn_service']
        if not isinstance(identity, dict) or not all(isinstance(identity.get(k),str) and identity[k] for k in ('id','provider','name')):
            raise ValueError('Invalid VPN service identity')
        try:
            uuid.UUID(identity['id'])
        except ValueError as exc:
            raise ValueError('Invalid VPN service identifier') from exc
    data["sites"] = sorted(set(target(x) for x in sites))
    if 'backend' in data:
        if data['backend'] not in ('mac-browser', 'mac-routes'):
            raise ValueError('Unknown configured backend')
        if data['mode'] != 'device' or data['autostart']:
            raise ValueError('Configured Mac modes require device mode and no autostart')
        physical = data.get('physical_interface')
        if not re.fullmatch(r'(?:utun|ipsec)[0-9]+', interface) or not isinstance(physical, str) or not re.fullmatch(r'en[0-9]+', physical):
            raise ValueError('Configured Mac mode requires verified tunnel and physical interfaces')
        if data['backend'] == 'mac-browser' and data['on_disconnect'] != 'block':
            raise ValueError('Browser mode does not allow protected proxy sockets to fall back to direct')
        if data['backend'] == 'mac-routes':
            if data['routing'] != 'listed-direct' or data['subdomains'] or data['on_disconnect'] != 'direct':
                raise ValueError('Mac device mode requires direct exceptions, no subdomain expansion, and no kill switch')
            for item in data['sites']:
                if '/' in item:
                    network = ipaddress.ip_network(item)
                    if (network.version != 4 and not data.get('dual_stack')) or network.prefixlen != network.max_prefixlen or not network.network_address.is_global or getattr(network.network_address, 'ipv4_mapped', None) is not None:
                        raise ValueError('Mac device exceptions accept public host addresses in the configured address families or explicit hostnames')
    presets = data.get("presets", {})
    if not isinstance(presets, dict):
        raise ValueError("presets must be an object")
    normalized = {}
    for code, item in presets.items():
        if not re.fullmatch(r"[a-z]{2}", code) or not isinstance(item, dict):
            raise ValueError("Invalid country preset snapshot")
        if type(item.get("revision")) is not int or item["revision"] < 1:
            raise ValueError("Invalid preset revision")
        domains = item.get("domains")
        if not isinstance(domains, list) or not all(isinstance(x, str) for x in domains):
            raise ValueError("Invalid preset domains")
        sources = item.get("sources")
        if not isinstance(sources, list) or not all(isinstance(x, str) and x.startswith("https://") for x in sources):
            raise ValueError("Invalid preset sources")
        if not isinstance(item.get("reviewed"), str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", item["reviewed"]):
            raise ValueError("Invalid preset review date")
        normalized[code] = dict(item, domains=sorted(set(target(x) for x in domains)))
    exclusions = data.get("preset_exclusions", [])
    if not isinstance(exclusions, list) or not all(isinstance(x, str) for x in exclusions):
        raise ValueError("preset_exclusions must be a list")
    if presets and (data["mode"] == "server" or data["routing"] != "listed-vpn" or not data["subdomains"]):
        raise ValueError("Active country presets require device/gateway, listed-vpn, and subdomains. Remove presets before changing those choices.")
    if "presets" in data:
        data["presets"] = normalized
    if "preset_exclusions" in data:
        data["preset_exclusions"] = sorted(set(target(x) for x in exclusions))
    if 'tunnels' in data:
        if data.get('backend'):
            raise ValueError('Named tunnels are supported only by the Linux runner')
        from .tunnels import validate as validate_tunnels
        data = validate_tunnels(data)
    elif data.get('routes'):
        raise ValueError('Named destination routes require configured tunnels')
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


@contextmanager
def edit_lock(path):
    """Serialize CLI read-modify-write operations by agents and terminals."""
    import fcntl
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(str(path) + '.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)
