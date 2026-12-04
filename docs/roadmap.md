# What’s next

The goal is a CLI you configure once, then manage with `kefir add` and
`kefir remove`.

## v1 release order

1. Validate protected-helper upgrades, rollback and configuration preservation.
2. Add Linux multi-tunnel routing: named outbound tunnels, destination rules,
   and independent health/disconnect handling for each tunnel.
3. Automate CI and release checks, then publish the Homebrew tap.

Multi-tunnel routing is planned for v1; the current Linux backend uses one tunnel.

## Release checks

- Review the bundled runtime’s native-library advisories and rescan final artifacts.
- Finish the remaining boot, network-change and macOS IPv6 acceptance work.
- Remove the Command Line Tools requirement from normal device-helper installation.

## Later

- Improve Linux background operation and integration with more VPN clients.
- Add dedicated router integrations rather than treating every router as generic Linux.
- Expand service-domain lists where they make website routing easier.

There is no supported Windows or mobile release planned for the current milestone.
Homebrew packaging is still in progress; use the [source installation](../README.md#install)
for the experimental version.
