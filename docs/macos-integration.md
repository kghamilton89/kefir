# Choose a Mac mode

Use **browser mode** for website lists and subdomains. Use **device mode** when
other apps also need selected destinations to bypass the VPN.

| | Browser mode | Device mode |
| --- | --- | --- |
| Traffic affected | The separate Chrome profile opened by Kefir | Connections across apps to listed destination IPs |
| List direction | Through VPN or direct exceptions | Direct exceptions only |
| Subdomains | Included | List each hostname separately |
| Country presets | Yes, with listed sites through VPN | No |
| Administrator password | Not needed for the browser helper | Needed for helper installation and start/stop |
| Automatic startup | Optional at login | System service installed during setup |
| IPv6 | Experimental opt-in | Experimental opt-in; both paths must support IPv6 |

## Get started

1. [Install Kefir](../README.md#install).
2. Connect your VPN.
3. Run `kefir setup` as your normal user.
4. Choose your mode and follow its prompts.

For browser mode, run `kefir start` and `kefir open`. For device mode, setup offers
to install and start the helper for you.

[Browser guide](browser-mode.md) · [Device guide](device-service.md) ·
[Daily commands](cli-workflow.md) · [VPN compatibility](vpn-compatibility.md)

## When the VPN changes

Kefir remembers the VPN selected during setup. It pauses when that connection is
unavailable or another VPN takes over, and checks for its return. Kefir does not
start the VPN app or reconnect it for you.

Changing VPN profiles or switching between browser and device mode requires
setup again. Uninstall an existing device helper before changing its VPN or mode.

## IPv6

The default configuration handles IPv4. To opt into experimental dual-stack
routing, use `kefir setup --dual-stack`.

Device IPv6 exceptions need an IPv6 route through the selected VPN and an IPv6
gateway on your normal connection. If those are missing when IPv6 exceptions are
needed, Kefir pauses exceptions. Browser IPv6 connections stay bound to the
chosen interface. This feature is still experimental; use `kefir doctor --ipv6`
to inspect current connectivity.

Mac device mode is not a kill switch. Outside its exceptions, traffic follows
your system and VPN configuration.
