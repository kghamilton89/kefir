# Implementation roadmap

## Current checkpoint (0.1.0a3.dev0)

Experimental foreground Linux routing, macOS IPv4 direct exceptions, and a
hostname-aware macOS browser proxy are implemented. The unified Mac setup,
configuration editing, runtime observations, and agent JSON commands are available.
See the backend documents for exact limits and test evidence. The milestones below
remain the broader roadmap, not a claim that every item has been completed.

Browser mode now has a user launchd service, optional login startup, and VPN
service-identity tracking. The protected device service and pinned runtime have
passed live install/start, ordinary-user policy updates/status, routing, stop and
uninstall on the development Mac. An earlier run established watchdog crash
recovery and launchd restart; see device-service.md for the evidence and limits.
Guided setup now prepares and installs the protected device helper, with a
normal-user uninstall command. Next: generalize connection adapters toward the
WireGuard/AmneziaWG, OpenVPN and IKEv2 client matrix (vpn-compatibility.md), finish
upgrade behavior, versioned release artifacts, and remaining IPv6 work. Security checks precede Homebrew tap work.
Real logout/login and broad reconnect testing remain release acceptance work.

### Release order (agreed)

1. Finish the end-to-end lifecycle, including privileged device operation and
   clean stop/uninstall. Keep protocol compatibility testing for the release sweep.
2. Run platform, reconnect, recovery, and differential VPN protocol acceptance tests.
3. Before configuring/publishing the Homebrew tap, add release-only security
   tooling: Bandit for Python source, pip-audit for packaged Python dependencies,
   and ClamAV for the actual release artifacts. Review findings and retain reports
   with tool/database versions, scan dates, commit IDs and artifact SHA-256 hashes.
   Scanners are development/release tools, not runtime dependencies. A passing
   scan is not certification that software is secure or malware-free.
4. Prepare and validate the Homebrew tap against the reviewed release artifacts;
   repeat artifact scans if packaging changes those artifacts, then publish.

## Milestone 1: configuration prototype (implemented)

- Guided role selection and yes/no policy questions.
- Domain, IPv4, and IPv6 list editing with validation and atomic persistence.
- Read-only environment discovery and explicit capability reporting.
- A JSON policy plan with blockers and required preflight checks.
- A menu and CLI usable without root or a VPN connection.
- Sixteen sourced country profiles, with preview, opt-in snapshots, and personal
  list exclusions; fifteen installable starter lists and one connectivity advisory.

## Milestone 2: Linux device networking

Start with Debian/Ubuntu and a pre-existing standalone AmneziaWG tunnel whose
routes are explicitly managed by Kefir. Separately investigate the AmneziaVPN
desktop application's supported integration mechanisms. Do not modify undocumented
application databases or let two independent managers compete over default routes.

1. Inspect actual routes/rules, tunnel endpoints, resolver ownership, firewall
   managers, IPv6 connectivity, and existing kill switches.
2. Allocate isolated nftables tables, routing tables, priorities, and mark bits.
   Never flush unrelated rules. Preserve endpoint and local-network access.
3. Integrate DNS-driven destination sets. Define cache lifetime and refresh
   semantics. Account for cached addresses, shared IPs, subdomains, DNS over HTTPS,
   and service dependencies. Do not promise perfect domain isolation from IP sets.
4. Implement both routing policies and explicit fail-open/fail-closed behavior.
   Address IPv6 before claiming leak prevention.
5. Implement persistent rollback and a recovery watchdog before live apply.
   Installation/reconfiguration must survive failure and preserve management access.
6. Exercise actual packet paths in Linux network namespaces. Verify reconnects,
   DNS changes, tunnel disappearance, reboot, rollback, and uninstall. Then test
   with a real AmneziaWG server and the supported desktop client version.

## Milestone 3: gateways and firmware

Add LAN selection, forwarding policies, and NAT only where the topology requires
it. Verify traffic from a separate LAN namespace, preservation of DHCP/local DNS,
and router management access. OpenWrt must integrate with its firewall/resolver
lifecycle; Keenetic needs its own integration and packaging. Python may be too
heavy or unavailable on some routers; revisit language/packaging before promising
low-memory hardware support.

## Milestone 4: server operations and other desktops

Define server-specific tasks before implementing its wizard: inspect Amnezia
containers, forwarding/NAT, and management access. Server mode cannot decide
which traffic bypasses the tunnel at a remote client. Windows and macOS need
separate networking adapters. Investigate mobile platform permissions first.

## Publication

Publish this milestone as a prototype, without an install-and-forget claim.
Create a public `kefir` repository on the chosen Codeberg account, then push the
local `main` branch. Codeberg disables push-to-create; the repository must exist.
Do not advertise an untested curl-to-root installer. Add release artifacts and
Codeberg CI once supported platforms and runner access are established.
