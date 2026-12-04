# Experimental privileged device service

Implementation checkpoint, not a release-ready installer. The live system-daemon
check passed installation, ordinary-user list updates, routing, crash recovery,
launchd restart and stop. Final uninstall exposed an ownership-lock exit race;
a bounded retry is now implemented and regression-tested, with live confirmation
still pending. See the evidence section in runtime-packaging.md. A pinned private-runtime packaging path is now implemented; see
[runtime packaging and bounded validation](runtime-packaging.md). Live system-daemon
validation and the remaining release acceptance sweep still require completion.

## Boundary

The Python CLI remains unprivileged for `add`, `remove`, `list`, and `status`.
The system LaunchDaemon runs a root-owned snapshot of the routing worker, with a
root-owned Python 3.11+ interpreter, isolated imports (`-I -S`), a fixed working
directory and fixed helper entry points. Installation checks ownership and write
permissions of the interpreter, import locations and their contents. This is a
filesystem trust check, not a malware scan or proof about the runtime's native
library dependency chain; that dependency chain must be reviewed in packaging.

A normal user-writable Homebrew interpreter or checkout is refused for persistent
privileged execution. Do not fix this by recursively changing ownership of the
Homebrew prefix. The current machine's Apple developer-tools Python is too old.
The recommended installer path now uses a pinned standalone runtime archive,
verified and extracted into the protected helper directory. The advanced external
`--python` option remains available with filesystem ownership checks.

The installer pins the authorized user's UID, absolute policy path and VPN service
identity. The worker only accepts a bounded regular JSON file owned by that user,
with no group/other write permission; symlinks and special files are refused.
The same user can edit domain/IPv4 exceptions using normal CLI commands. Invalid
policy pauses exceptions and removes owned routes. A changed backend or VPN
identity requires reinstalling the helper. No policy field supplies shell commands,
code locations or privileged output paths.

The supported policy remains explicit public IPv4 destinations, at most 64
entries/resolved addresses, direct exceptions, no kill switch and no subdomain
expansion. No new IPv6, DNS interception or app-wide domain coverage is implied.

## Lifecycle with the protected runtime

Use the explicit user configuration path with sudo. Example placeholders below
are not a currently published installer or a request to run them on a live Mac:

```sh
sudo /absolute/path/to/kefir --config /Users/USER/.config/kefir/config.json device-service install --runtime-archive /absolute/path/to/verified-python.tar.gz
kefir start
kefir add example.com
kefir status --json
kefir remove example.com
kefir stop
sudo /absolute/path/to/kefir --config /Users/USER/.config/kefir/config.json device-service uninstall
```

Install creates the protected snapshot and boot registration, but does not start
routing immediately. Start/stop/restart invoke fixed launchctl operations and may
request administrator authentication. Daily list edits do not need sudo. The
browser-specific `startup` commands do not control this system daemon. Stopping
unloads it for this boot; uninstall removes future boot registration. Configuration
and VPN settings are preserved. Upgrade currently requires stop/uninstall/install;
transactional in-place updates remain packaging work.

launchd supervises the worker with a 60-second retry throttle. An independent
45-second watchdog retains the ownership lock and removes owned routes after a
worker crash. A restarted worker cannot acquire the lock until cleanup releases
it; it recovers the prior journal before applying new exceptions. Disconnects
pause exceptions, and reconnection follows only the installed VPN service identity.
The daemon is configured to leave the independent watchdog alive when its main
process group is terminated. This launchd behavior still needs live acceptance.

Stop waits for reported route cleanup, rather than equating job removal with
cleanup. Uninstall also acquires the recovery lock and refuses to remove the
helper while recovery is active or incomplete. A root-owned readable status
projection exposes phase/heartbeat/policy hash and whether routes remain, without
publishing hostname/address lists. The private journal remains authoritative.

## Validation still required

Unit tests cover bounded policy input, ownership, permissions, symlinks, special
files, identity pinning, limits, fixed daemon arguments and status redaction.
Before release: test the packaged runtime and native dependencies; install and
boot without an active VPN; real root scutil visibility; add/remove; SIGTERM and
SIGKILL; restart/recovery ordering; logout/login, sleep and network changes;
stop/uninstall failures; upgrade and protocol compatibility. Security scan reports
come before Homebrew tap configuration, as specified in the roadmap.
