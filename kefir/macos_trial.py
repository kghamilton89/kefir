"""Bounded one-address routing experiment; not a macOS routing backend.

Default mode only inspects routes and makes HTTPS source-IP checks. --run adds
one IPv4 host route with an independent cleanup process, then removes it.
No VPN profiles, DNS settings, firewall rules, or server settings are edited.
"""
import argparse
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time

ROUTE = "/sbin/route"
DESTINATION = "api.ipify.org"
CONTROL = "checkip.amazonaws.com"


def command(args, timeout=10):
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"{args[0]} failed: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout


def parse_route(output):
    return {k.strip(): v.strip() for line in output.splitlines()
            if ":" in line for k, v in [line.split(":", 1)]}


def route(address, interface=None, family=None):
    args = [ROUTE, "-n", "get"]
    if family == 6 or ':' in address:
        args += ['-inet6']
    if interface:
        args += ["-ifscope", interface]
    return parse_route(command(args + [address]))


def resolve(host):
    addresses = sorted({x[4][0] for x in socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)})
    for address in addresses:
        if ipaddress.ip_address(address).is_global:
            return address
    raise ValueError("IP-check service has no public IPv4 address")


def source_ip(host, address=None):
    # Pin destination without editing DNS; validate TLS against the real hostname.
    # Ignore curl configuration/proxies so the measured path belongs to this Mac.
    args = ["/usr/bin/curl", "-q", "--silent", "--show-error", "--fail",
                     "--noproxy", "*", "--ipv4", "--connect-timeout", "4", "--max-time", "8",
                     ]
    if address is not None:
        args += ["--resolve", f"{host}:443:{address}"]
    value = command(args + [f"https://{host}/"], timeout=10).strip()
    address = ipaddress.ip_address(value)
    if address.version != 4 or not address.is_global:
        raise ValueError("Unexpected IP-check response")
    return str(address)


def same_address(left, right):
    try:
        return ipaddress.ip_address(left) == ipaddress.ip_address(right)
    except (ValueError, TypeError):
        return left == right


def owned_route(current, state):
    flags = set(current.get("flags", "").strip("<>").split(","))
    return (same_address(current.get("destination"), state["target_ip"])
            and same_address(current.get("gateway"), state["gateway"])
            and current.get("interface") == state["interface"]
            and {"HOST", "STATIC", "GATEWAY"} <= flags)


def cleanup(directory):
    # Parent and watchdog can both reach cleanup. Serialize the inspection/delete.
    with (directory / "cleanup.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (directory / "cleaned").exists():
            return
        state = json.loads((directory / "state.json").read_text())
        current = route(state["target_ip"])
        if owned_route(current, state):
            command([ROUTE, "-n", "delete", "-host", state["target_ip"], state["gateway"]])
        elif same_address(current.get("gateway"), state["gateway"]):
            raise RuntimeError("Test route ownership is unclear; refusing to delete a changed route")
        (directory / "cleaned").touch(mode=0o600)


def watchdog(directory):
    directory = Path(directory)
    state = json.loads((directory / "state.json").read_text())
    (directory / "ready").touch(mode=0o600)
    while time.monotonic() < state["deadline"]:
        if (directory / "cleaned").exists():
            return
        time.sleep(0.2)
    cleanup(directory)


def trial(interface, execute):
    if platform.system() != "Darwin":
        raise ValueError("This experiment requires macOS")
    if not re.fullmatch(r"en[0-9]+", interface):
        raise ValueError("Choose a physical en interface, such as en0")
    if execute and os.geteuid() != 0:
        raise ValueError("--run requires administrator access; preview needs no sudo")
    target, control = resolve(DESTINATION), resolve(CONTROL)
    if target == control:
        raise ValueError("Test and control must have different addresses")
    original = route(target)
    protected = route(control)
    if not original.get("interface", "").startswith("utun") or protected.get("interface") != original["interface"]:
        raise ValueError("Both test destinations must initially use the same VPN interface")
    flags = original.get("flags", "")
    if original.get("destination") == target and "STATIC" in flags:
        raise ValueError("Destination already has an explicit host route; refusing to replace it")
    gateway = route("default", interface).get("gateway", "")
    ipaddress.IPv4Address(gateway)
    before = source_ip(DESTINATION, target)
    control_before = source_ip(CONTROL, control)
    if before != control_before:
        raise ValueError("Baseline IP-check services disagree; no change made")
    report = {"mode": "trial" if execute else "preview", "target_ip": target,
              "control_ip": control, "interface": interface, "gateway": gateway,
              "vpn_interface": original["interface"], "vpn_exit": before,
              "rollback_seconds": 90, "network_changed": False}
    if not execute:
        return report
    # A second trial must not overlap the first, even if its parent crashes.
    fd = os.open("/var/run/kefir-macos-trial.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    if os.fstat(fd).st_uid != 0:
        os.close(fd)
        raise ValueError("Trial lock must be owned by root")
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    directory = Path(tempfile.mkdtemp(prefix="kefir-macos-trial-", dir="/var/run"))
    state = dict(report, deadline=time.monotonic() + 90)
    (directory / "state.json").write_text(json.dumps(state))
    report["recovery_directory"] = str(directory)
    print(f"Trial recovery journal: {directory}", flush=True)
    log = (directory / "watchdog.log").open("a")
    child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--watchdog", str(directory)],
                             stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                             start_new_session=True, pass_fds=(fd,))
    try:
        deadline = time.monotonic() + 5
        while not (directory / "ready").exists():
            if child.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError("Cleanup watchdog did not start; no route added")
            time.sleep(0.05)
        if time.monotonic() > state["deadline"] - 30:
            raise RuntimeError("Trial deadline too close; no route added")
        # Recheck after the baseline network requests; never replace an existing route.
        current = route(target)
        if current.get("interface") != original["interface"] or "STATIC" in current.get("flags", ""):
            raise RuntimeError("Route changed during preparation; no route added")
        command([ROUTE, "-n", "add", "-host", target, gateway])
        report["network_changed"] = True
        if not owned_route(route(target), state):
            raise RuntimeError("Added route did not match expected gateway/interface")
        report["direct_exit"] = source_ip(DESTINATION, target)
        report["control_exit_during_trial"] = source_ip(CONTROL, control)
        report["split_verified"] = (report["direct_exit"] != before
                                    and report["control_exit_during_trial"] == before)
    finally:
        try:
            cleanup(directory)
        finally:
            os.close(fd)
            log.close()
    child.wait(timeout=5)
    report["route_restored"] = route(target).get("interface") == original["interface"]
    report["restored_exit"] = source_ip(DESTINATION, target)
    report["passed"] = (report["split_verified"] and report["route_restored"]
                        and report["restored_exit"] == before)
    (directory / "report.json").write_text(json.dumps(report, indent=2))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="Run a temporary 90-second-bounded routing trial")
    parser.add_argument("--interface", default="en0")
    parser.add_argument("--watchdog", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        if args.watchdog:
            watchdog(args.watchdog)
            return 0
        def interrupted(signum, frame):
            raise KeyboardInterrupt
        signal.signal(signal.SIGTERM, interrupted)
        report = trial(args.interface, args.run)
        print(json.dumps(report, indent=2))
        return 0 if not args.run or report["passed"] else 1
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        print(f"Trial stopped: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
