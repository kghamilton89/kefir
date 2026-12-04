# Kefir

[![Security scan snapshot](docs/security-scan.svg)](docs/security-scan.md)

Scan snapshot for the linked commit and artifacts; not continuous CI.

Guided split routing for existing VPN connections. Answer plain-language questions,
then manage your destination list with `kefir add` and `kefir remove`.

**Status: experimental development build.** The wizard, lists, presets, and policy
preview work. Opt-in foreground backends are under development for
[standalone Linux tunnels](docs/linux-backend.md) and
[macOS IPv4 direct exceptions](docs/macos-integration.md). An optional
[hostname-aware browser mode](docs/browser-mode.md) uses a separate Chrome profile
for subdomain rules without system route changes. Normal `kefir apply`
still refuses; configuration commands alone do not change networking.
Browser mode has a per-user background service and optional login startup.
Device setup now offers a verified runtime download, administrator-authorized
background-helper installation, and startup. The protected device lifecycle has
passed live checks on the development Mac; distribution remains experimental. Mac
system-wide kill-switch and IPv6 management are not implemented. Read the backend limits before running one.

See the [unified setup and agent CLI](docs/cli-workflow.md) for the current Mac
workflow. Run `kefir setup` as your ordinary user; use `kefir uninstall` to remove
the selected background service while preserving your policy and VPN.

## VPN compatibility

Compatibility is backend- and client-specific. The next three-family target is
WireGuard/AmneziaWG, OpenVPN and IKEv2; see the
[compatibility matrix and generalization plan](docs/vpn-compatibility.md).
This target is not a claim that all three already work:


- Linux: experimental standalone WireGuard and AmneziaWG interfaces; both have
  isolated packet-path tests. Automatic coexistence with desktop VPN managers is
  not supported.
- macOS: the routing and browser adapters use operating-system interfaces rather
  than the Amnezia protocol. Live checks have used AmneziaWG 3.1.4. Other VPN apps
  are unverified and may conflict through their routes or kill switches.
- The native AmneziaWG app and the separate AmneziaVPN app are different targets.
  Testing one does not establish support for the other, or for arbitrary VPNs.

## Try it

Requires Python 3.11 or later. From this repository, no installation or root is needed:

```sh
python3 -m kefir setup
python3 -m kefir add example.com another.example 192.0.2.0/24
python3 -m kefir list
python3 -m kefir remove another.example
python3 -m kefir status
python3 -m kefir doctor
python3 -m kefir plan
```

For the shorter `kefir` command, install into a virtual environment:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
kefir
```

Running without arguments in a terminal opens a numbered menu. Use `kefir setup`
again to change choices while retaining sites. No argument in a pipeline prints help.

Settings live in `$XDG_CONFIG_HOME/kefir/config.json`, or
`~/.config/kefir/config.json`. For isolated experiments, put the global flag before
the command: `kefir --config /tmp/kefir-demo.json setup`.
Writes use a private temporary file and atomic replacement. Concurrent edits from
multiple processes are not supported yet. No VPN keys or credentials are stored.

Domains are normalized, including internationalized domain names. IP addresses
and IPv4/IPv6 CIDRs are accepted. URLs, paths, ports, and wildcard syntax are rejected.
Subdomain inclusion is a separate setup choice. A domain is not automatically a
complete service bundle: video, login, and CDN hosts may need separate entries.

## Country presets

Preview optional country lists, then save one with confirmation:

```sh
kefir preset list
kefir preset show china
kefir preset add ru
kefir preset remove ru
```

Or start with `kefir setup --preset cn`. Sixteen profiles cover China, Russia,
Iran, North Korea, Türkiye, Belarus, Myanmar, Pakistan, Vietnam, UAE, Egypt,
Saudi Arabia, Kazakhstan, USA, UK, and France. North Korea is information-only;
US/UK/France are optional privacy starters. Presets do not defeat VPN protocol
blocking or restore internet access during a shutdown.

Enabled lists are saved as snapshots. Manual entries and personal list exclusions
survive preset changes. See [preset documentation and sources](docs/presets.md)
for exact behavior and coverage limits. Presets do not automatically activate either experimental backend.

## Intended deployment roles

| Role | Intended scope | Current support |
| --- | --- | --- |
| Device | Traffic from this computer | Wizard, lists, policy preview |
| Gateway | Traffic from devices behind a router/Linux gateway | Wizard, lists, policy preview |
| Server | Forwarding/NAT around a VPN exit server | Saved intent only |

Linux is the first experimental live target. The prototype itself also runs on macOS
and Windows. Detection reports capabilities, not compatibility. A `tun`/`wg`/`awg`
interface name is only a hint; it does not prove Amnezia owns the tunnel. Enabling
IP forwarding does not prove the machine is a router. The wizard asks for its role.

AmneziaVPN's desktop application and a standalone AmneziaWG interface are different
integration targets. We must test both before promising automatic coexistence.
OpenWrt and Keenetic require firmware-specific adapters. Mobile support is undecided.

## Development

```sh
python3 -m unittest discover -s tests -v
```

No runtime dependencies. The code currently uses only Python's standard library.
See the backend documents above for current implementation and test limits;
[the roadmap](docs/roadmap.md) describes the broader intended scope.

Inspired by the approachable command-line experience of
[KVAS](https://github.com/qzeleza/kvas). This is an independent project; no affiliation
with KVAS, Amnezia, or WireGuard is implied. Initial code is written independently.

License: [MIT](LICENSE).

Guided installed-service reconnect, sleep, network-change and reboot checks are
documented in [lifecycle acceptance](docs/lifecycle-acceptance.md). The harness
records individual event evidence; its existence is not a live acceptance pass.

On macOS, `kefir doctor --ipv6` optionally probes IPv6 HTTPS connectivity and
checks the actual connection addresses; an IPv4-mapped result does not count as
IPv6. It changes no network settings. `status` and `explain` include address-family
coverage: by default device exceptions manage IPv4 only and the browser proxy uses IPv4.
`kefir setup --dual-stack` opts into experimental IPv6 host routing and bound
browser sockets. Device IPv6 exceptions require the selected VPN's IPv6 default
and a physical IPv6 gateway; missing prerequisites pause the exceptions. This
option is under acceptance testing and is not a device kill switch. Existing
configurations retain their IPv4-only behavior.
