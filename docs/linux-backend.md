# Use Kefir on Linux

Linux mode routes a computer or gateway through a standalone WireGuard or
AmneziaWG tunnel. Run it in the foreground as below, or install the
[Linux background service](linux-service.md) for boot startup and live edits.

For several outbound VPN connections, use [named tunnels and destination rules](linux-multi-tunnel.md).

## Before you start

You need:

- Root access and Python 3.11 or newer.
- `ip`, `ss`, `nft`, `ping`, and `dnsmasq` built with `nftset` support.
- `wg` or `awg` controlling a connected standalone tunnel.
- One tunnel peer with `AllowedIPs = 0.0.0.0/0`, plus `::/0` if it carries IPv6.
- `Table = off` in the standalone tunnel configuration so the tunnel manager does
  not also install default or policy routes.

Kefir refuses detected conflicts with other policy-routing or packet-mark
managers. System tools must be root-owned, executable, and installed under trusted
system directories. Tools in your personal `PATH` are not used for privileged work.

## Configure and run

[Install Kefir](../README.md#install), connect the standalone tunnel, then run
`kefir setup`. Choose device or gateway, enter the tunnel interface, and choose
which direction your destination list should use.

Start with your actual installation and configuration paths:

```sh
sudo /absolute/path/to/kefir/.venv/bin/kefir \
  --config /absolute/path/to/config.json run \
  --experimental --managed-tunnel \
  --dns-direct 9.9.9.9 --dns-vpn 1.1.1.1 --probe 1.1.1.1
```

The probe address must answer ICMP through the tunnel. To enable protected IPv6,
add `--probe6` with a reachable IPv6 address. Without that probe, protected IPv6
follows the disconnect choice saved in setup: blocked or direct fallback.

For gateway mode, specify each LAN interface with `--lan INTERFACE`. IPv4 and
IPv6 forwarding must already be enabled. Use `--bypass CIDR` for additional
management destinations that should stay direct.

## Edit the list and stop

Use `kefir add`, `kefir remove`, and [country presets](presets.md) against the same
configuration file. **Restart a foreground Linux process after list edits**;
the installed systemd service applies destination edits automatically.

Ctrl-C or SIGTERM removes Kefir’s owned rules and restores normal networking.
Use the [systemd service](linux-service.md) to run after logout and at boot.
`status` reports an installed helper’s state, not a live traffic measurement.

If the process crashes, stop any surviving instance before recovery:

```sh
sudo /absolute/path/to/kefir/.venv/bin/kefir recover --runtime-dir /run/kefir
```

Recovery removes owned rules and restores the previous tunnel mark where safe.
It restores normal networking, including direct access.

## DNS and connection limits

Domain routing uses ordinary DNS on port 53. Browser DoH, cached addresses and
existing connections can bypass that classification. Shared IP addresses may
cause other sites to follow the same rule. These lists are not a complete
inventory of every connection a website or app makes.

Health checks are periodic, so disconnect handling is not instantaneous. In
blocking mode, a runtime fault retains protection rules and the recovery journal;
use recovery deliberately when you want to restore normal routing.
