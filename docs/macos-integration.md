# macOS integration investigation

Status: experimental device and browser backends are implemented. This document
retains the initial investigation and subsequent test stages. See
[the unified CLI workflow](cli-workflow.md) for current startup and service-identity
handling. Device background installation remains unfinished.

The inspected application is the native AmneziaWG app, version 3.1.4, bundle
`org.amnezia.awg`, with an Apple packet-tunnel extension. It is distinct from
AmneziaVPN. `kefir doctor` now identifies the two apps separately and lists utun
interfaces as candidates, without assuming which application owns them.

Upstream source inspected at commit
`3bca528aca844bbe6b665d8ab5c6724cd261fd54`:

- `Sources/WireGuardKit/PacketTunnelSettingsGenerator.swift`: peer AllowedIPs
  become included routes; endpoint addresses become excluded routes. There is
  also an excludeIPs field, but its presence alone does not establish a supported
  profile-import syntax or external control interface.
- `Sources/WireGuardNetworkExtension/PacketTunnelProvider.swift`: the inspected
  app-message handler supports runtime configuration reads, not route updates.

This source is evidence for an integration design, not proof of identical behavior
in the installed binary. Do not assume another app's split-tunneling UI or bugs
apply to this native app.

## Candidate first implementation

Start with explicit IP routing in a separate test profile. Generate a reviewed
AllowedIPs change for the native app to import. Preserve management access and
the VPN endpoint. Keep credentials local and never print or commit a profile.
Activating the test profile may require switching away from the existing profile;
do not activate both profiles with the same peer credentials simultaneously.

Profile import is a possible first integration, not the promised final experience.
Without a verified live control interface, list updates may require reimport and
reconnect. Domain resolution into a one-time IP list is insufficient for reliable
domain routing: browser DNS, caches, CDNs, IPv6, shared addresses, and changing
records all need explicit handling. A privileged companion service is another
candidate, contingent on proving coexistence with the app's route lifecycle.

## Proposed setup experience (not implemented)

1. Detect macOS, application/version, active route and tunnel candidates. Ask the
   user to confirm the connection rather than treating utun numbers as identity.
2. Ask whether most traffic should use the VPN with direct exceptions, or only
   listed destinations should use the VPN. Offer optional country starter lists.
3. Explain and ask for the disconnect policy: block protected destinations or
   permit direct fallback. Offer only behavior the adapter has actually verified.
4. Preview the change, any reconnect, and the recovery method. Request macOS
   administrator authorization only if the chosen integration needs it.
5. Run a bounded trial with independent timed rollback before saving persistent
   behavior. Preserve the working original profile.
6. Report measured paths and unresolved DNS/IPv6 limitations. Normal use should
   expose list editing, status, explanation of a site's path, and undo.

## Evidence required before claiming Mac support

- Two controlled HTTPS destinations record actual source IPs: the VPN-selected
  destination sees the VPN exit; the direct destination sees the local ISP exit.
  A route-table lookup alone is not sufficient evidence.
- Capture only test traffic as needed to corroborate the interface used. Do not
  collect unrelated browsing traffic.
- Test both policy directions; then repeat with hostnames and fresh/cached DNS.
  Cover multiple A/AAAA records, changed answers, shared IPs and browser DoH.
  Unsupported cases must be clearly reported rather than silently marked passing.
- Verify IPv6 either follows the selected path or is blocked as explicitly chosen.
- Confirm SSH to the VPN server, local LAN, and VPN transport continue working.
- Test VPN reconnect, sleep/wake, and Wi-Fi changes; interface numbers may change.
- Exercise disconnect behavior, helper crash if applicable, timed rollback, and
  uninstall. Verify the original routes/DNS are restored without removing rules
  owned by another application.

A successful one-address trial proves only that route mechanism on that app/OS
combination. It does not prove the domain-list product, persistence, or a kill switch.

## Implemented bounded route trial

`python -m kefir.macos_trial` performs a read-only preview and baseline HTTPS
source-IP checks against api.ipify.org and checkip.amazonaws.com. It pins one
resolved IPv4 address per service and validates TLS; it changes no DNS settings.
Both services must initially report the same VPN exit and use the same utun.

`sudo /absolute/path/to/python /absolute/path/to/kefir/macos_trial.py --run`
temporarily adds one IPv4 host route via the physical interface's gateway
(`--interface en0` by default). It refuses an existing static host route and
never replaces a route. This address may be shared by other services: all traffic
to that IP takes the temporary direct path during the trial.

Before adding the route, it starts an independent process with a 90-second
deadline. Normal completion removes the route immediately. The watchdog removes
it if the parent crashes, checking the exact destination, gateway, interface and
static host flags before deletion. Concurrent trials are locked out. Root-private
journals and watchdog diagnostics remain in the printed `/var/run/kefir-macos-trial-*`
directory. The trial does not install a persistent service or modify the VPN app,
profile, firewall, DNS, default route, or VPN server.

A passing report requires a different exit for the test address, an unchanged VPN
exit for the control, and the original VPN route and exit restored afterward.
This is an IPv4 route coexistence experiment, not domain routing or a kill switch.

## Foreground companion (experimental)

The local `kefir mac` commands now implement a foreground IPv4 direct-exception
manager. This is not yet a production macOS release. It does not install launchd
jobs or manage DNS/IPv6/firewall policy. There is no kill switch. Only device mode,
listed-direct policy, `on_disconnect=direct`, `subdomains=false`, and
`autostart=false` are accepted. The initial limit is 64 entries/resolved addresses;
IP entries must be public IPv4 /32 hosts. Broad CIDRs are refused.

Example after installing Kefir into a virtual environment:

```sh
kefir mac --config "$HOME/.config/kefir/mac.json" setup
kefir --config "$HOME/.config/kefir/mac.json" add example.com
kefir mac --config "$HOME/.config/kefir/mac.json" plan
sudo /absolute/path/to/venv/bin/kefir mac \
  --config /absolute/path/to/mac.json run --tunnel utun10 --interface en0
```

Use the actual verified VPN interface; `utun10` is an example. In a second terminal,
normal `add`/`remove` commands edit that same configuration. Changes are read every
five seconds. The system resolver refreshes exact hostnames' IPv4 addresses every
60 seconds, with a 15-second total resolver timeout. Changed DNS records remove
old exception routes; existing direct connections may be interrupted. This is
best-effort hostname resolution, **not interception of applications' DNS**. It
cannot enumerate subdomains or guarantee CDN/browser-DoH address coverage. A
shared IP exception also bypasses the VPN for other services at that address.

The companion detects physical gateway changes and recreates owned routes. If the
VPN default route disappears or changes its utun identity, exceptions are removed
and the companion pauses. It resumes automatically if the same interface returns;
otherwise verify the new tunnel and restart. Interface names alone do not prove
application ownership. Cross-interface automatic adoption remains unimplemented.
DNS/configuration failures also pause exceptions. With no kill switch, unrelated
traffic can go direct when the VPN disconnects, according to the VPN app's behavior.

Root-private route journals live under `/var/run/kefir-macos`. A separate watchdog
holds the ownership lock and attempts cleanup after a stale 45-second heartbeat.
Cleanup serializes with in-flight route operations and deletes only matching
owned static host routes. Timing is subject to process scheduling and command
completion, particularly during sleep. Stop the foreground process with Ctrl-C
for normal cleanup. `sudo .../kefir mac status` reads the journal; its phase is a
last recorded observation, not an independent connectivity check. After both the
companion and watchdog have exited, `sudo .../kefir mac recover` retries journaled
cleanup. If route ownership changed, it refuses to delete that route.
Cleanup still attempts other owned routes when one conflicts. Watchdog errors
leave a `recovery_failed` journal with unresolved routes and an error message.

For a bounded live check, run:

```sh
sudo /absolute/path/to/venv/bin/python -m kefir.macos_smoke
```

The smoke test uses a separate temporary policy, a pinned public IP-check address,
and a companion with a 120-second runtime limit. It verifies actual direct and VPN
source addresses, live removal/re-addition of the exception, and restoration on
stop. It does not exercise hostname refresh, watchdog crash recovery, sleep/wake,
Wi-Fi changes, or IPv6. Those remain separate acceptance tests. Unit tests exercise
route reconciliation, conflicting ownership, and watchdog expiry with simulated
route operations; they do not replace these Mac acceptance tests.

### Live crash-recovery acceptance test

```sh
sudo /absolute/path/to/venv/bin/python -m kefir.macos_smoke --crash
```

This repeats the live exception tests, then sends SIGKILL to **only the companion
process started by the test**. It does not terminate AmneziaWG or disconnect the
VPN. The test waits up to 65 seconds for the independent watchdog's heartbeat
timeout and does not remove routes on its behalf. It requires a journal for the
same process indicating watchdog cleanup with zero remaining routes, then checks
that the real route and HTTPS source IP returned to the original VPN path and
that the control destination still exits through the VPN.

Normal shutdown, a journal from another run, leftover routes, cleanup errors, or
a timeout cannot count as a pass. The exception stays direct during the watchdog
waiting period. A failed test must not be interpreted as completed restoration:
inspect `kefir mac status` and `/var/run/kefir-macos/watchdog.log`, and use
`kefir mac recover` once the companion and watchdog have exited. This test still
does not establish hostname coverage, sleep/wake behavior, or IPv6 support.

### Hostname/DNS acceptance test

```sh
sudo /absolute/path/to/venv/bin/python -m kefir.macos_smoke --dns
```

This uses the real `api.ipify.org` hostname in the temporary policy, checks each
resolved IPv4 address and an ordinary curl request using the system resolver,
checks a separate VPN control, tests live removal/re-addition, and waits for the
normal 60-second refresh (recorded as `dns_generation` in the journal). It then
adds an unresolvable `.invalid` hostname: the companion must pause and remove all
exceptions. Fixing the list must restore direct routing; stopping must restore
VPN routing. The temporary companion has a 300-second runtime limit. Expect a
couple of minutes; it does not modify DNS settings or the VPN server.

Changed DNS answers and shared-address deduplication have deterministic unit-test
coverage. A successful live refresh does not mean the public hostname actually
changed its answers during the test. This does not verify browser DoH, every CDN,
subdomain enumeration, or IPv6. The companion remains a periodic IPv4 resolver
snapshot, not a DNS-intercepting service.

### Guided sleep/reconnect check

```sh
sudo /absolute/path/to/venv/bin/python -m kefir.macos_smoke --resume
```

This starts with the proven pinned-address test, then prompts you to perform one
manual action: sleep/wake the Mac OR reconnect AmneziaWG. Once the VPN is connected
again, press Enter within 120 seconds. It never triggers the action itself. Run it
separately for each scenario you want to check. The companion is bounded to 300
seconds and cleanup runs when the test finishes or fails.

If the same utun returns, it verifies direct and protected HTTPS paths. If the
utun identity changes, it requires a paused companion with zero exception routes
and VPN routing restored; it reports that automatic adoption was not performed.
If watchdog expiry stopped the companion during the interruption, the test fails
rather than claiming seamless recovery. The manual action is user-reported; the
script verifies the resulting behavior, not proof that a sleep or reconnect event
actually occurred. IPv6 and arbitrary network changes remain separate work.
