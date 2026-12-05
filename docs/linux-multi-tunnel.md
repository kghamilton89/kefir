# Send different destinations through different VPN tunnels

Run Kefir on a Linux server or computer with multiple existing WireGuard or
AmneziaWG connections. Name each tunnel, then choose the exit for each destination.
Unlisted traffic uses the normal connection.

This is an experimental Linux backend. It does not create VPN tunnels,
store their credentials, or change which traffic your remote VPN clients send
to the server.

## Before you start

Follow the [Linux prerequisites](linux-backend.md#before-you-start) for **every**
outbound tunnel: a separate interface, one peer with full-tunnel `AllowedIPs`,
and `Table = off`. Kefir supports up to eight named tunnels in one runner.

## Name your tunnels

These examples assume `wg-fr` and `wg-us` already exist. Use names that describe
your own exits; calling a tunnel `france` does not select or verify its country.

```sh
kefir tunnel add france --interface wg-fr --dns 9.9.9.9 --probe 1.1.1.1
kefir tunnel add usa --interface wg-us --dns 8.8.8.8 --probe 1.1.1.1
kefir tunnel list
```

Each tunnel needs a **different DNS upstream address**, reachable through that
exit. Health probes must answer ICMP through their respective tunnels. Add
`--probe6 IPV6_ADDRESS` for each tunnel whose IPv6 routing you want enabled.

Use a new configuration if your existing one contains single-tunnel sites or
presets. Put `--config /path/policy.json` before every command to select it.

## Choose destinations

```sh
kefir add example.com --via france
kefir add another.example --via usa
kefir add 203.0.113.0/24 --via usa
kefir list
kefir explain www.example.com
kefir remove example.com
```

Domain rules include subdomains by default. Adding an existing destination with
a different `--via` moves that rule. Kefir rejects overlapping networks or
parent/subdomain rules that choose different tunnels.

Remove a tunnel with `kefir tunnel remove france` after removing its destination
rules. Country presets currently belong to the single-tunnel workflow.

## Start routing

Use your actual installation and configuration paths:

```sh
sudo /absolute/path/to/kefir/.venv/bin/kefir \
  --config /absolute/path/to/policy.json run \
  --experimental --managed-tunnel --dns-direct 1.0.0.1
```

The direct DNS address must differ from all tunnel DNS addresses. Per-tunnel
DNS and probes come from `kefir tunnel add`; the runner’s legacy `--dns-vpn`,
`--probe` and `--probe6` settings do not override them.

**For automatic startup and live destination edits, install the
[Linux background service](linux-service.md).** Foreground runners still require
a restart after edits. Tunnel/setup changes require service reinstallation.
`list`, `plan` and `explain` describe saved intent; `status` can report an installed
service’s state, but does not prove traffic paths.

For forwarded LAN traffic, include `--mode gateway` in a tunnel add command,
enable forwarding as described in the Linux guide, and supply each
`--lan INTERFACE` to the runner.
On a server, the default device mode covers that server’s own outbound traffic.

## When a tunnel fails

The default is **block**: destinations assigned to that tunnel stop working while
healthy tunnels and unlisted direct traffic continue. Each tunnel is checked
independently and its routes return when connectivity recovers.

To explicitly allow a tunnel’s destinations to use the normal connection when
it fails, repeat its add command with `--on-disconnect direct`:

```sh
kefir tunnel add usa --interface wg-us --dns 8.8.8.8 \
  --probe 1.1.1.1 --on-disconnect direct
```

There is no automatic fallback to another named VPN. IPv6 without a successful
configured probe follows that tunnel’s block/direct choice. Checks are periodic,
not instantaneous.

Ctrl-C stops the runner and removes its rules. After a crash, stop any surviving
runner and use `kefir recover --runtime-dir /run/kefir` as root. Recovery restores
normal routing; it deliberately removes the blocking rules too.

## Website coverage

Linux domain rules use ordinary DNS on port 53. Browser DoH, cached answers and
existing connections can escape domain classification; this mode is not a browser
hostname proxy. Local networks and SSH management bypasses stay direct.

If domains assigned to different exits resolve to the same address, Kefir blocks
that ambiguous address instead of choosing an exit. This can also affect other
sites sharing that address. DNS-derived address sets remain until the runner is
restarted; they are not a complete inventory of every connection a service makes.
