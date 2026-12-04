# Which VPNs work with Kefir?

Kefir works alongside an existing VPN connection. It is not tied to the Amnezia
protocol and does not need your VPN keys.

## macOS

These clients have been used successfully with Kefir’s browser and device modes:

| VPN client | Version checked |
| --- | --- |
| AmneziaWG | 3.1.4 |
| Official WireGuard | 1.0.16 |
| OpenVPN Connect | 3.9.1 |
| Built-in macOS IKEv2 | Native macOS VPN connection |

Kefir remains experimental. A result for one client does not establish support
for every app using the same protocol. In particular, AmneziaWG and AmneziaVPN
are separate applications.

Connect the VPN before `kefir setup`. Kefir needs to identify that connection and
its routing interfaces. If it cannot, setup stops without guessing. Client kill
switches may prevent direct exceptions; check your VPN’s settings if listed sites
cannot use the normal connection.

IPv4 is the default. IPv6 support is experimental and needs suitable connectivity
on both paths for device-wide direct exceptions.

## Linux

The experimental Linux backend supports separately configured standalone
WireGuard and AmneziaWG interfaces. It requires an explicitly managed tunnel and
does not automatically adopt a desktop VPN app’s routing.

Read [Linux setup](linux-backend.md) before starting it. Linux OpenVPN and IKEv2
integration are not currently provided by that backend.

## Other platforms

There are no supported Windows, mobile, OpenWrt or Keenetic releases yet.
Router firmware needs its own integration; a Linux gateway configuration is not
a universal router installer.
