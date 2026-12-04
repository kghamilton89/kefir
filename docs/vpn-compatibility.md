# VPN compatibility and generalization

Kefir is a split-routing companion for an existing VPN connection. It does not
implement the VPN protocol or require an Amnezia-branded client. Compatibility
claims must identify the OS, client/version, connection integration, Kefir backend,
and test evidence. A protocol name or tunnel-interface name alone is insufficient.

## Initial three-family target

This is a practical coverage target, not a measured market-share ranking:

| Family | First macOS client target | Current Kefir evidence |
| --- | --- | --- |
| WireGuard, plus the AmneziaWG variant | Official WireGuard app; existing AmneziaWG app | AmneziaWG 3.1.4 on the development Mac: real device-routing, background lifecycle and browser tests. Official WireGuard 1.0.16: service discovery, VPN exit, browser routing and the protected device lifecycle (including SIGKILL recovery, restart and uninstall) passed. Linux standalone WireGuard and AmneziaWG have separate lab coverage. |
| OpenVPN | OpenVPN Connect using Network Extension | Connect 3.9.1: service discovery, browser routing and protected device lifecycle (including SIGKILL recovery, restart and uninstall) passed. |
| IKEv2/IPsec | macOS built-in VPN client | Native IPsec discovery, real Chrome routing and protected device lifecycle (including SIGKILL recovery, restart and uninstall) passed. |

The [official WireGuard installation page](https://www.wireguard.com/install/)
provides its macOS app. OpenVPN documents [Network Extension integration beginning
with Connect 3.9.0](https://openvpn.net/connect-docs/macos-network-extension/).
Apple documents [IKEv2 configuration](https://support.apple.com/guide/deployment/ikev2-vpn-declarative-configuration-depdeca2fabe/web).
These establish candidate integrations, not a passing Kefir test.

## Remote endpoint readiness

A disposable DigitalOcean lab now has working WireGuard, OpenVPN and IKEv2
servers. Isolated Linux containers completed authenticated connections and
hostname HTTPS exit checks for all three on 2026-12-05. See
[remote lab evidence](../lab/remote-vpn-lab.md). This validates the endpoint and
transport; Mac client evidence is recorded separately in the matrix above.

## Engineering order after guided setup

1. Capture sanitized discovery/route fixtures for each client. Establish whether
   it exposes a stable service identifier, connected-state signal and current
   tunnel interface. Never export VPN credentials to infer protocol support.
2. Separate OS connection discovery from routing policy. Keep the existing macOS
   service adapter where it works; add a narrowly scoped adapter where required.
   Reject missing/ambiguous identity instead of trusting whichever utun is present.
3. Test adapters offline against reconnect, interface renumbering, disconnected
   state and competing VPN fixtures. Keep backend capabilities explicit, including
   IPv4 limits, DNS behavior and client kill-switch interaction.
4. During the release sweep, run the same bounded traffic/lifecycle acceptance
   checks on controlled endpoints for all three families. Record client/OS
   versions and both destination exits. Add disconnect/reconnect, boot/sleep,
   crash cleanup and uninstall checks. Do not switch the user's live VPN or
   repurpose its server merely to fill in the matrix.
5. Publish only combinations supported by the evidence. Other clients remain
   unverified even when they use a tested protocol.

The Linux backend currently owns standalone WireGuard/AmneziaWG tunnel setup and
policy routing; macOS adapter generalization does not automatically add Linux
OpenVPN or IKEv2 support. Those need their own integration and tests.

## WireGuard macOS checkpoint (2026-12-05)

With the official WireGuard app 1.0.16 (`com.wireguard.macos`) connected to the
lab endpoint, Kefir discovered the service identity and verified its current
utun interface. Both baseline HTTPS services exited through the droplet. The
real Chrome browser test passed direct parent-domain/subdomain selection,
unlisted VPN traffic, live removal/restoration, and no direct fallback after
proxy shutdown. Secure DNS was configured, but SOCKS5 destination resolution
was performed by Kefir; this does not prove browser DoH requests were used.
The browser test made no changes to system routes, system proxy or the normal
Chrome profile.

The user subsequently ran the protected device-service test with `--crash` while
connected through official WireGuard. Installation/start, ordinary-user
add/status/remove, actual direct/VPN paths, independent SIGKILL watchdog cleanup,
launchd restart, stop and uninstall all passed. The test ended with
`DEVICE SERVICE TEST PASSED`. The helper directory and LaunchDaemon plist were
independently checked and absent afterward. The measured VPN exit was
188.166.33.175; the direct exception exit was 213.232.244.32. These observations
apply to this tested client/OS setup, not every WireGuard client. Boot, sleep/wake,
IPv6 coverage and the other Mac protocol clients remain unverified.

## OpenVPN macOS checkpoint (2026-12-05)

OpenVPN Connect 3.9.1 (`org.openvpn.client.app`) exposed a stable macOS VPN
service identity and a global utun default route. The existing connection adapter
identified and verified it without code changes. Two baseline HTTPS services
reported the lab droplet exit (188.166.33.175). The real Chrome test passed direct
parent-domain/subdomain selection (213.232.244.32), unlisted VPN traffic, live rule
removal/restoration and blocked new proxied requests after proxy shutdown.
These observations cover the temporary proxy test, not browser DoH interception
or background reconnect behavior. No system routes, system proxy, normal browser
profile or VPN configuration were changed by the test. A separate empty device
policy was prepared. The user then ran the privileged device test with `--crash`:
protected installation/start, ordinary-user add/status/remove, actual direct/VPN
paths, independent watchdog recovery after SIGKILL, launchd restart, stop and
uninstall all passed. Output ended with `DEVICE SERVICE TEST PASSED`. The helper
directory and LaunchDaemon plist were independently verified absent afterward.
This establishes the tested lifecycle on OpenVPN Connect 3.9.1, not every OpenVPN
client. Boot, sleep/wake and IPv6 remain pending; native macOS IKEv2 evidence follows below.

## Native IKEv2 macOS checkpoint (2026-12-05)

The installed lab profile connected through System Settings. `scutil --nc`
did not list the native connection; its `No service` response was not a failed
VPN connection. The active tunnel was `ipsec0`, with the lab exit 188.166.33.175.
The new adapter reads SystemConfiguration dynamic-store VPN and IPv4 state,
pins the service UUID, requires the observed connected status (7), and checks
that its current IPsec interface owns the global IPv4 default route. Missing,
ambiguous, disconnected or competing-default states are rejected. It does not
read credentials or depend on a display name. Native services currently display
a generic name including their UUID. UUID persistence across a real reconnect
and reboot still needs acceptance testing; interface renumbering is tested offline.

The real Chrome check passed parent-domain/subdomain direct routing
(213.232.244.32), unlisted VPN routing, live rule removal/restoration, and blocked
new proxy requests after shutdown. Secure DNS was configured; destination DNS
resolution occurred in Kefir's SOCKS5 proxy. This does not establish DoH
interception. No system routes, system proxy or normal Chrome profile changed.
Live service pinning resolved the correct IPsec and physical interfaces.
The user subsequently ran the protected device-service test with `--crash`.
Protected installation/start, ordinary-user add/status/remove, direct exception
traffic (213.232.244.32) with control traffic remaining on VPN (188.166.33.175),
independent watchdog cleanup after SIGKILL, launchd restart, stop and uninstall
all passed. Output ended with `DEVICE SERVICE TEST PASSED`. The helper directory
and LaunchDaemon plist were independently verified absent afterward. This
establishes the tested native IKEv2 lifecycle, not every IPsec configuration.
Real reconnect identity persistence, boot, sleep/wake and IPv6 remain unverified.
