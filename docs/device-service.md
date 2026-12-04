# Let selected destinations bypass the VPN across your Mac

Device mode is useful when a destination needs your normal connection from apps
outside the browser. Kefir adds direct exceptions while your existing VPN stays
connected.

This mode supports **VPN by default, listed destinations direct**. For the
opposite direction or country presets, use [browser mode](browser-mode.md).

## Install the background helper

Connect your VPN and run as your normal user:

```sh
kefir setup
```

Choose device-wide exceptions, save your choices, and accept the helper download
and installation. macOS asks for administrator authentication. Setup then asks
whether to start routing now.

The current source installation needs Apple Command Line Tools for runtime
checks. If they are missing, run `xcode-select --install` before setup.

## Daily use

```sh
kefir add example.com
kefir list
kefir status
kefir remove example.com
```

These commands do not need `sudo`. The running helper normally notices list edits
within five seconds and refreshes hostname addresses about once a minute.

If you did not start during setup, use `kefir start`. Kefir waits for the VPN
selected during setup and pauses exceptions if that VPN is unavailable. It does
not connect the VPN app for you.

## Stop or uninstall

```sh
kefir stop
```

This removes Kefir’s active exceptions and stops the helper for the current boot.
The installed service remains registered for future system boots.

To remove the background service and its startup registration:

```sh
kefir uninstall
```

Your site list and VPN settings stay intact. If cleanup is incomplete, uninstall
reports it and keeps the helper available for recovery. Do not delete its files
to bypass that error.

To change the selected VPN or switch modes, uninstall the helper first, then
rerun setup.

## Update the helper

After updating the Kefir package, run as your normal user:

```sh
kefir upgrade
```

Kefir checks the replacement runtime before requesting administrator authentication.
It preserves your list and selected VPN, then replaces the protected helper.
A running service restarts; a stopped service stays stopped. During replacement,
Kefir removes its direct exceptions, so traffic follows your ordinary VPN routing.

`kefir status` tells you when the installed helper needs updating. Updating the
CLI alone does not replace the protected helper.

If replacement fails, Kefir attempts to restore the previous helper. If an upgrade
is interrupted or recovery cannot finish, run `kefir upgrade` again to recover;
recovery does not need a download. Keep the retained helper files until it finishes.

## What to know about website rules

Device rules operate on IP addresses, not individual web requests:

- List each hostname you need; subdomains are not automatically included.
- Other websites sharing an address may also use the direct exception.
- An app using different DNS results or cached addresses may need additional rules.
- The limit is 64 listed entries and 64 resolved destination addresses.
- Individual public IPv4 hosts are supported; whole address ranges are not.

IPv6 is experimental and opt-in via `kefir setup --dual-stack`. It requires
IPv6 connectivity on both the selected VPN and normal connection.

**This mode is not a kill switch.** When the VPN is disconnected, ordinary traffic
follows macOS routing. Use your VPN’s own protection settings if you need a kill
switch, and check that they allow the direct exceptions you want.

## Troubleshooting

Start with `kefir status` and `kefir doctor`. A paused service usually means the
selected VPN is unavailable or a required route cannot be verified.

For detailed local diagnostics, the device log is `/var/log/kefir-device.log`;
recovery information is under `/var/run/kefir-macos`. Keep these files while
investigating incomplete cleanup.
