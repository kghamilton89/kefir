# What’s next

The goal is a CLI you configure once, then manage with `kefir add` and
`kefir remove`.

## Before a packaged release

- Finish Homebrew installation, updates and clean removal.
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
