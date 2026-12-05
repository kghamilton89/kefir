# What’s next

The goal is a CLI you configure once, then manage with `kefir add` and
`kefir remove`.

## v1 release order

1. Validate protected-helper upgrades, rollback and configuration preservation.
2. Add Linux multi-tunnel routing: named outbound tunnels, destination rules,
   and independent health/disconnect handling for each tunnel.
3. Automate CI and release checks, then publish the Homebrew tap.

The Linux multi-tunnel runner is implemented. Its current scope is documented in
[the multi-tunnel guide](linux-multi-tunnel.md).

## Release checks

- Review the bundled runtime’s native-library advisories and rescan final artifacts.
- Finish the remaining boot, network-change and macOS IPv6 acceptance work.
- Extend packaged acceptance beyond the verified Apple Silicon/AmneziaWG case;
  verify migration between distinct released helper versions when available.

## Later

- Expand Linux integration with more VPN clients.
- Add Keenetic integration with an explicit tested model/version matrix, including older versions where feasible.
- Expand service-domain lists where they make website routing easier.

There is no supported Windows or mobile release planned for the current milestone.
The Homebrew tap now distributes [0.1.0rc1](https://github.com/kghamilton89/kefir/releases/tag/v0.1.0-rc1).
It is a release candidate; the remaining release checks above still apply.
