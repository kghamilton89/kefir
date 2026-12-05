# Kefir

[![Tests](https://github.com/kghamilton89/kefir/actions/workflows/tests.yml/badge.svg)](https://github.com/kghamilton89/kefir/actions/workflows/tests.yml)
[![Network lab](https://github.com/kghamilton89/kefir/actions/workflows/network.yml/badge.svg)](https://github.com/kghamilton89/kefir/actions/workflows/network.yml)
[![Security scan snapshot](docs/security-scan.svg)](docs/security-scan.md)

**Keep your VPN on. Choose which sites go through it.**

Kefir manages routing for an existing VPN connection. Use it to send selected
sites through your VPN, or let specific sites use your normal connection without
turning the VPN off for everything else.

Answer a few setup questions, then manage your list from the terminal:

```sh
kefir add example.com
kefir remove example.com
```

## Choose how you want to use it

| What you want | Use |
| --- | --- |
| Keep most browsing on the VPN, with direct exceptions | macOS browser mode |
| Send only selected websites through the VPN | macOS browser mode, with “listed sites through VPN” selected during setup |
| Let selected destinations bypass the VPN across your Mac’s apps | macOS device mode |
| Route a Linux computer or gateway with standalone WireGuard/AmneziaWG tunnels | Advanced Linux mode |
| Send different destinations through different Linux VPN exits | [Named tunnels](docs/linux-multi-tunnel.md) |

**Browser mode** opens a separate Chrome profile and supports subdomains. Your
normal browser windows are unchanged. **Device mode** runs a background helper
and applies IP-based exceptions across apps. [Compare the two Mac modes](docs/macos-integration.md).

Kefir works alongside your VPN. It does not provide a VPN subscription, create a
server, or connect the VPN app for you.

## Install

The current release is [0.1.0rc1](https://github.com/kghamilton89/kefir/releases/tag/v0.1.0-rc1), a release candidate.
On macOS, add the Kefir tap and install:

```sh
brew tap kghamilton89/kefir
brew install kefir
```

Browser mode also needs Google Chrome. Device setup checks its pinned runtime
without requiring Apple developer tools beyond Homebrew’s own prerequisites.

To update:

```sh
brew update
brew upgrade kefir
```

If you use device mode, run `kefir upgrade` afterward to update its protected
background helper. Your list is preserved. For browser mode, run `kefir restart`.

<details>
<summary>Install from source (Linux or development)</summary>

You need Git and Python 3.11 or newer.

```sh
git clone https://github.com/kghamilton89/kefir.git
cd kefir
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
```

Activate the environment again in new terminals with
`source /path/to/kefir/.venv/bin/activate`.

</details>

## Set up on your Mac

Connect your VPN first, then run:

```sh
kefir setup
```

Confirm the detected VPN and choose browser or device mode. Run setup as your
normal user; device mode asks for administrator authentication when it needs it.

For browser mode:

```sh
kefir start
kefir open
```

Use the Chrome window Kefir opens. To start the browser helper automatically when
you log in, run `kefir startup enable`.

For device mode, accept the background-helper installation and start prompts in
setup. If you choose to start later, run `kefir start`. Once installed, daily list
changes do not need `sudo`.

Linux has a separate [setup guide](docs/linux-backend.md) and
[background-service installation](docs/linux-service.md) for boot startup and live list edits.

## Everyday commands

| Command | What it does |
| --- | --- |
| `kefir add example.com` | Adds a site to your chosen routing list |
| `kefir remove example.com` | Removes it from the list |
| `kefir list` | Shows your effective list, including presets |
| `kefir status` | Shows whether Kefir is running or paused |
| `kefir explain www.example.com` | Explains the saved rule for a destination |
| `kefir doctor` | Checks the detected network and configuration |
| `kefir stop` | Stops routing through Kefir’s helper without disconnecting your VPN |
| `kefir uninstall` | Removes Kefir’s background service, keeping your list and VPN settings |

Use domains such as `example.com`, not URLs such as `https://example.com/page`.
List changes affect new browser connections or the device helper’s next update.
An existing browser connection may keep its old route until you reopen the Kefir
browser.

## Country presets

Start with a ready-made list, then add or remove sites yourself:

```sh
kefir preset show russia
kefir preset add ru
kefir preset remove ru
```

Presets send their listed websites through the VPN. On a Mac, choose browser mode
and “listed sites through VPN” during setup to use them.

[See each country’s included websites and domains](docs/presets.md).

## What to expect

- macOS checks have covered AmneziaWG, official WireGuard, OpenVPN Connect and
  built-in IKEv2. See [VPN compatibility](docs/vpn-compatibility.md) for scope.
- Device exceptions use resolved IP addresses. Shared IPs can affect other sites,
  and browser-specific DNS or extra service domains can need separate rules.
- IPv4 is the default. `kefir setup --dual-stack` enables experimental IPv6 support;
  device IPv6 exceptions require IPv6 on both the VPN and normal connection.
- Mac device mode is not a kill switch. When the VPN is disconnected, ordinary
  traffic follows your system’s routing.
- Router firmware, Windows and mobile apps are not supported releases.

## More help

- [Daily use and troubleshooting](docs/cli-workflow.md)
- [Browser mode](docs/browser-mode.md) · [Device mode](docs/device-service.md)
- [Country presets](docs/presets.md) · [Linux setup](docs/linux-backend.md)
- [What’s next](docs/roadmap.md)
- [CI and releases (contributors)](docs/ci.md)

The badge links to a dated [security scan summary](docs/security-scan.md), with
its scanned commit and artifact hashes. It is not a live CI or certification badge.

For contributors: run `python -m unittest discover -s tests -v`.
Release tooling is documented in [tools/README.md](tools/README.md).

Inspired by the command-line experience of [KVAS](https://github.com/qzeleza/kvas).
Independent of KVAS, Amnezia and WireGuard. [MIT license](LICENSE).
