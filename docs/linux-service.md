# Run Kefir in the background on Linux

Install the systemd helper to keep Kefir running after you close SSH and start it
at boot. Destination edits apply automatically; you do not need to restart the
service after `kefir add` or `kefir remove`.

This supports the [single-tunnel](linux-backend.md) and
[multi-tunnel](linux-multi-tunnel.md) Linux configurations. Your existing VPN
software must create and connect the tunnels. Kefir manages their routing.

## Install once

You need systemd, system Python 3.11 or newer at `/usr/bin/python3`, and the
[Linux networking prerequisites](linux-backend.md#before-you-start). Connect the
tunnels first. Stop any foreground Kefir runner before installing the service.

Use the actual paths to your installation and saved policy:

```sh
sudo /absolute/path/to/kefir/.venv/bin/kefir \
  --config /absolute/path/to/policy.json linux-service install \
  --managed-tunnel --dns-direct 1.0.0.1
```

For a single tunnel, also supply the `--dns-vpn`, `--probe`, and optional
`--probe6` values you use with `kefir run`. Named tunnels use their saved DNS and
probe settings. For gateway mode, include each `--lan INTERFACE`.

Installation copies the helper into a root-owned directory and enables boot
startup. It does not start routing immediately. Run:

```sh
kefir --config /absolute/path/to/policy.json start
kefir --config /absolute/path/to/policy.json status
```

Start, stop and removal require administrator authorization. Daily destination
edits run as the account that owns the registered policy file. Root-owned policies
are edited as root. Use the same configuration path for every command.

## Daily changes

For a named-tunnel configuration:

```sh
kefir add example.com --via france
kefir remove example.com
```

For a single-tunnel configuration, omit `--via`. The helper checks for edits
about every five seconds, plus the time needed for tunnel health checks. Existing
connections may retain connection-tracking state; check new connections when
verifying a changed route.

Malformed or unavailable policy files leave the last valid rules active. `status`
reports whether the saved policy matches the running helper. To change tunnel
interfaces, DNS upstreams, routing direction, LANs or other setup choices, stop
and uninstall the service, make your changes, then install it again.

## Stop or remove

```sh
kefir stop
kefir uninstall
```

`stop` removes Kefir’s rules now. Boot startup stays enabled. `uninstall` also
removes the helper and boot registration. Both preserve your policy and VPN
configuration. Stopping deliberately restores ordinary system routing.

For now, replace an installed Linux helper by uninstalling it, updating the Kefir
package, and installing it again. Updating the CLI alone does not update the
protected helper; `kefir upgrade` currently handles the Mac helper only.

## Recovery and diagnostics

Systemd restarts a crashed worker. The replacement adopts Kefir’s existing
firewall and learned DNS addresses rather than clearing protection first. If
ownership or recovery checks fail, the helper retains the rules and retries;
it does not silently remove protection to get itself running.

```sh
kefir status --json
sudo journalctl -u kefir.service -n 50
```

The service waits and retries if required tunnels are missing at startup. **Boot
registration is not a guarantee that traffic is blocked before Kefir starts.**
Configure the VPN services to start automatically too; a separate boot-time
firewall policy is needed if you require protection before routing is ready.

Explicit stop or uninstall attempts cleanup after systemd has stopped the whole
service. If cleanup fails, keep the installation and investigate the error before
removing files. The service recovery journal is under `/run/kefir-service`.
