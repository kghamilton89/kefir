# Using Kefir

[Install Kefir](../README.md#install), connect your VPN, then run `kefir setup`.
Choose whether your list means “send these sites through VPN” or “let these sites
use my normal connection.” Device mode on macOS supports the second option only.

## Add and remove sites

```sh
kefir add example.com another.example
kefir list
kefir remove example.com
```

Use domain names without `https://`, paths, ports or wildcards. In browser mode,
`example.com` also covers subdomains such as `www.example.com`. Device mode needs
each hostname explicitly listed. A site may use other domains for login, video
or downloads; add those if needed.

Browser changes apply to new connections. If a tab keeps using its previous
route, quit the Kefir Chrome window and reopen it with `kefir open`. Device list
changes are normally picked up within five seconds; hostname addresses refresh
about once a minute.

Public IP addresses are also accepted. Mac device mode accepts individual hosts,
not whole IP ranges. IPv6 entries require experimental dual-stack mode.

An installed [Linux background service](linux-service.md) also applies destination
edits automatically. Foreground Linux runners require a restart. Tunnel/setup
changes require reinstalling the Linux service.

## Start, stop and remove

```sh
kefir start
kefir status
kefir stop
```

For browser mode, open the managed Chrome profile with `kefir open`.
Enable automatic login startup with `kefir startup enable`; disable it with
`kefir startup disable`. Disabling startup does not stop an already running
session—use `kefir stop` as well.

Device mode installs a system background service during setup. Start and stop
may request your administrator password. `stop` stops it for the current boot;
to remove future startup and the installed helper, use:

```sh
kefir uninstall
```

Your saved list, VPN configuration and browser profile are preserved. To remove
the source installation too, uninstall the helper first, deactivate the virtual
environment, then delete your checkout if you no longer need it.

## Upgrade

After updating the Kefir package, run `kefir upgrade` to update an installed Mac
device helper. It requests administrator authentication, preserves your list,
and restarts the helper only if it was running. `kefir status` reports available
helper updates. For browser mode, restart the helper after updating the package.

## Understand a rule

```sh
kefir explain www.example.com
kefir doctor
```

`explain` shows the configured route, not a live traffic measurement. `status`
shows the helper’s state; it does not prove a website is reachable.
`kefir doctor --ipv6` optionally checks actual IPv6 connectivity on macOS.

## If something is not working

| What you see | What to do |
| --- | --- |
| `kefir: command not found` | Activate your installation’s `.venv`, or run its `bin/kefir` directly. |
| Setup cannot find a VPN | Connect the VPN, then retry setup in your normal Terminal as your user. |
| Kefir is paused | Reconnect the VPN selected during setup, then check `kefir status`. |
| A different VPN is connected | Return to the selected VPN, or reconfigure Kefir for the new one. |
| A browser site ignores the list | Use the Chrome profile opened by `kefir open`; reopen it to end old connections. Check for extra domains. |
| Device mode does not cover a whole website | Add its other hostnames, or use browser mode for subdomain matching. |
| A preset will not install | Choose browser mode with listed sites going through VPN. Device direct-exception mode cannot use these presets. |
| Dual-stack exceptions pause | Check IPv6 on both paths. If unavailable, use IPv4-only mode instead. |
| Uninstall reports incomplete cleanup | Keep the helper files, check the error and retry after recovery completes. Do not delete a helper still needed for cleanup. |

## Change VPN or mode

For an installed device helper, run `kefir uninstall` first. Connect the new VPN,
then rerun `kefir setup`. For browser mode, stop the helper before changing setup
and start it afterward. Setup keeps your existing list.

If you are changing from “listed sites through VPN” to direct exceptions, remove
active country presets first. Kefir will not silently reverse their meaning.

## Configurations and agents

Settings normally live in `~/.config/kefir/config.json` (or under
`$XDG_CONFIG_HOME`). Put `--config` before the command to use a different file:

```sh
kefir --config /absolute/path/policy.json status
```

Use the same path for setup, list edits and service management. Do not run a
second conflicting helper against the same traffic.

For scripts and agents:

```sh
kefir add example.com --json
kefir remove example.com --json
kefir list --json
kefir status --json
kefir explain www.example.com --json
kefir doctor --json
```

JSON responses use `schema: 1`. Invalid edits fail without partially saving the
batch; errors use a nonzero exit status. Setup is interactive. Prefer CLI edits
over changing the configuration file while another process is writing it.
