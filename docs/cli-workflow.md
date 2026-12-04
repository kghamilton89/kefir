# Unified CLI workflow

The Mac browser mode now has a per-user background service, optional login
startup, and pinned VPN-service identity. Device-wide IPv4 routing remains available through the
foreground administrator-run companion (`start --foreground`) until a protected
service is installed. The [device-service implementation](device-service.md) has passed live lifecycle
validation on the development Mac and now has guided installation. Release
packaging and broader compatibility checks remain pending. Linux backends remain explicitly opt-in foreground experiments.

## Browser workflow

```sh
kefir setup
kefir start
kefir open
kefir add example.com
kefir remove example.com
kefir status
kefir explain www.example.com
kefir startup enable
```

Setup detects the app, an unambiguous VPN/physical default route, and the selected
macOS VPN service. It asks you to confirm the connection and choose browser or
device mode, preserves existing lists, and refuses incompatible preset direction
changes. It saves one policy, normally `~/.config/kefir/config.json`. It does not
start or disconnect the VPN. Both Mac modes require a verified VPN service
identity; browser mode also requires Google Chrome; if service discovery fails, run setup in your normal terminal
while connected. Root or sandboxed contexts may not see the same VPN state.

For browser mode, `start` loads a user launchd job and returns to the terminal.
`open` starts it if necessary and opens a separate persistent Kefir Chrome profile.
Normal browser windows remain unchanged. `add/remove/list/explain` use the same
policy. Rules apply to new proxied connections, not existing pooled sockets.
`stop` unloads the background service; `restart` stops and starts it. Neither
command disconnects AmneziaWG. If a browser remains open while the proxy is stopped,
new proxied requests fail rather than bypassing it.

`startup enable` registers the browser service for the current user's future
logins and starts it now. `startup disable` removes that registration but leaves
an existing session running until `stop`. `stop` alone does not disable login
startup. `startup status` reports registration. This is user-login startup, not a
system boot daemon before login. No sudo is used for browser service operations.

For complete browser-service removal:

```sh
kefir startup disable
kefir stop
```

This removes owned launchd registration files. Configuration, browser profile,
and small diagnostic logs are preserved; deleting those is a separate user choice.
A Homebrew uninstall hook and packaged upgrade lifecycle remain release work.

## Guided device setup

Run `kefir setup` without sudo. Choose device-wide IPv4 exceptions, acknowledge
the coverage limits, and save. Setup then offers to download and install the
background helper. It validates the pinned runtime and native dependencies as
your user before invoking the administrator installer. No archive paths or Python
module commands need to be entered. The installer registers future system-boot
startup; a separate question asks whether to start routing now. Daily
`kefir add/remove/status` commands stay unprivileged.

Declining installation leaves only the saved policy. Rerunning setup resumes the
installation flow and preserves the site list. A matching installed helper is
reused. Changing its pinned VPN identity or backend is refused before saving;
uninstall the old helper before making that change. Download/install failures
retain the saved policy but do not automatically start the service.

Use `kefir stop` to stop the device service for this boot. Use `kefir uninstall`
to stop, verify cleanup and remove its boot registration and protected runtime;
macOS requests administrator authentication. Your list and VPN configuration
remain. For browser mode, `uninstall` disables login startup and stops the user
service, preserving its profile and list. Device installation currently requires
Apple developer tools for native dependency inspection; removing that prerequisite
is still release packaging work.

## Connection changes

Setup records the macOS network service UUID and provider identifier. The
background browser worker verifies that this exact service is connected, obtains
its current tunnel interface, and checks that it owns the VPN default route. It
also discovers an unambiguous physical default interface. New proxy connections
perform this check; the runtime observer repeats it periodically.

The same service may reconnect with a new utun name/index, which is adopted only
after these identity checks. Missing/ambiguous state, a disconnected service, or a
different VPN owning the default pauses browser requests. The process stays alive
and resumes when the selected service is available again. Existing TCP sessions
may fail during transitions and are not migrated. Deleting/recreating the VPN
profile changes its service UUID and requires setup again. Interface names alone
are not treated as stable connection identity.

The foreground device companion uses the same verification if its configuration
contains a service identity; legacy test profiles without one retain their pinned
interface behavior. The browser service is supervised by launchd and restarts
following a process crash. The device companion retains its independent route
cleanup watchdog. The experimental protected device service reuses it; see the
device-service document for packaging requirements and unverified lifecycle checks.

## Agent interface

```sh
kefir add example.com --json
kefir remove example.com --json
kefir list --json
kefir status --json
kefir explain www.example.com --json
kefir doctor --json
```

List/status/explain/mutation responses use `schema: 1`. Mutations are idempotent;
invalid batches do not write partially. Top-level add/remove serialize CLI
read-modify-write operations with an advisory lock and atomic replacement. Other
programs directly writing the file must coordinate separately. Errors are nonzero
with JSON on stderr when requested. Setup remains interactive: agents should not
invent user preferences. Put `--config /absolute/path.json` before the command to
manage a non-default configuration.

Status associates a private heartbeat journal with the selected file, distinguishes
running/paused/stopped/stale/unknown states, and compares policy fingerprints.
It reports login registration independently of legacy saved autostart intent.
It does not call a fresh process heartbeat proof of connectivity: the actual
public exit remains unverified until a network test is run. Browser fingerprints
reflect the last connection's policy, not all pooled connections. `explain` is a
policy explanation, not a packet-path measurement. `doctor` includes detection
and runtime observations.

Legacy `kefir browser` and `kefir mac` commands remain available and may use
separate files. Unified setup does not silently merge them. Use an explicit path
to reconfigure one, then keep that path consistent across management commands.
`start --foreground` retains the legacy foreground path. Device mode requires
administrator access and an absolute configuration path when using sudo.

## Current validation and limits

A temporary real launchd job was started on the development Mac, served a direct
HTTPS test, restarted after SIGKILL, registered/unregistered for login, and stopped
cleanly. Its test files were removed. Parser/unit tests cover changed tunnel
indices for the same service, another provider/default VPN, and ownership checks.
An actual logout/login and the broad sleep/reconnect matrix remain release tests;
registration tests alone do not prove those transitions.

Browser mode is IPv4 TCP, limited to ports 80/443, with the documented proxy and
service-domain limitations. Device mode has no kill switch or IPv6 management.
Privileged device lifecycle, Homebrew installation/upgrades/uninstall, and broader
VPN compatibility are still unfinished.
