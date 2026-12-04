# Unified CLI workflow

The intended product is configure once, then maintain the destination list through
normal CLI commands or an agent. The unified configuration/status layer is now
implemented for the experimental Mac modes. Persistent background startup and
reliable adoption of a changed tunnel identity are **not yet implemented**.

```sh
kefir setup
kefir start
# In another terminal while the foreground mode runs:
kefir add example.com
kefir remove example.com
kefir list
kefir status
kefir explain www.example.com
kefir doctor
```

Setup detects macOS and installed Amnezia applications, finds an unambiguous VPN
IPv4 default and physical default interface, and asks the user to confirm the
current connection. It does not infer Amnezia ownership from an interface name.
Ambiguous/missing connections stop setup without overwriting the policy. Browser
mode requires the installed Google Chrome launcher. Existing lists are preserved;
incompatible presets cannot be silently inverted into direct exceptions.

Setup describes the choice between a dedicated hostname-aware browser and
system-wide explicit IPv4 exceptions. The selected backend, interfaces, and list
are stored in one file, normally `~/.config/kefir/config.json`. `kefir start` uses
that selection: browser mode launches its separate Chrome profile; device mode
runs the experimental companion and requires administrator access. It remains a
foreground command. Use an absolute `--config` path when invoking through sudo,
so root's home does not select a different policy. Background/startup support is
not implied by saving setup.

For custom configurations, put `--config /absolute/path.json` before the command.
Existing `kefir browser` and `kefir mac` commands remain available for compatibility
and testing. They may use separate legacy files. Unified setup does not silently
merge or migrate those files. To adopt an existing file, explicitly use its path
with setup, review the changes, then use that same path for start/add/status.

## Agent interface

```sh
kefir add example.com --json
kefir remove example.com --json
kefir list --json
kefir status --json
kefir explain www.example.com --json
kefir doctor --json
```

List/status/explain/mutation responses use a `schema: 1` JSON object. Mutations
are idempotent; invalid batches do not write partially. Top-level add/remove use
an advisory lock around read-modify-write to serialize agents/terminals, followed
by atomic replacement. Other programs directly writing the file must coordinate
separately. Failures return nonzero and JSON errors on stderr when `--json` was
requested. Setup remains interactive; agents should not invent user preferences.

`add/remove` acknowledge that the list was **saved**, not that packet routing was
verified. Browser rules affect new proxied connections; existing sockets retain
their path. A running Mac device companion normally reloads within five seconds.
Other modes may require explicit activation/restart. `explain` reports matching
rules and the configured direction without doing DNS lookups or claiming an
actual network measurement.

## Runtime observations

Browser sessions write a private per-configuration runtime journal beside the
policy, with a periodic heartbeat and the policy hash last read by a connection.
Only one browser proxy session may own a given configuration. Device mode includes
its configuration identity and policy hash in the existing root-private journal.
`status` associates these records with the selected file and checks process
existence and heartbeat freshness. Missing, unreadable, stale, stopped, paused,
and other-configuration states are distinguished. A stopped journal retaining
route records is reported as needing recovery.

A fresh heartbeat proves neither internet reachability nor the correct public
exit IP. `connectivity_verified` remains false. Saved-policy/runtime hashes can
expose pending changes; in browser mode the hash reflects the last connection's
policy, not all existing pooled connections. Root-private device status may
require administrator access; without it, state is unknown rather than stopped.
`doctor` includes detection and the selected configuration's runtime observation.

Current boundary: setup and everyday commands are unified, but the user still
starts the foreground process. Startup services, simple background stop/restart,
robust connection identity, upgrade/uninstall cleanup, and IPv6 policy remain
release work before the tool can honestly be called fire-and-forget.
