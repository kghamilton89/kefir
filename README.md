# Kefir

Guided routing configuration for Amnezia users. Answer plain-language questions,
then manage your destination list with `kefir add` and `kefir remove`.

**Status: early configuration prototype, not a working VPN routing manager yet.**
The wizard, persistent lists, country presets, capability detection, and policy preview work.
This release does **not** change DNS, routes, firewall rules, NAT, or startup services.
`kefir apply` deliberately exits with an error. Saved disconnect settings provide
no protection until a live backend is implemented and enabled.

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
for exact behavior and coverage limits. Live routing remains unimplemented.

## Intended deployment roles

| Role | Intended scope | Current support |
| --- | --- | --- |
| Device | Traffic from this computer | Wizard, lists, policy preview |
| Gateway | Traffic from devices behind a router/Linux gateway | Wizard, lists, policy preview |
| Server | Forwarding/NAT around a VPN exit server | Saved intent only |

Linux is the first planned live target. The prototype itself also runs on macOS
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
See [the implementation roadmap](docs/roadmap.md) for the boundary between this
prototype and a usable networking release.

Inspired by the approachable command-line experience of
[KVAS](https://github.com/qzeleza/kvas). This is an independent project; no affiliation
with KVAS, Amnezia, or WireGuard is implied. Initial code is written independently.

License: [MIT](LICENSE).
