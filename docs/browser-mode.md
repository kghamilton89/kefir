# Route websites in Chrome

Browser mode lets you route websites and their subdomains without changing the
routing of other apps. It opens a separate Chrome profile for Kefir.

## Set it up

Connect your VPN, then run:

```sh
kefir setup
```

Choose browser traffic. When asked whether to use the list for direct-connection
exceptions:

- Answer **yes** to keep most browsing on the VPN and let listed sites go direct.
- Answer **no** to send listed sites through the VPN and let other sites go direct.
  Choose this option to use country presets.

Then start browsing:

```sh
kefir start
kefir open
```

Use the Chrome window Kefir opens. Your usual Chrome profile, Safari, Firefox
and other apps are not routed by this helper.

## Manage your sites

```sh
kefir add example.com
kefir explain www.example.com
kefir list
kefir remove example.com
```

`example.com` also matches `www.example.com` and deeper subdomains. It does not
match a different domain that merely contains the same text. Login, payments,
video and downloads may use additional domains that need their own entries.

Changes affect new connections. To make sure an open site uses a changed rule,
quit the Kefir browser window and reopen it with `kefir open`.

## Run in the background

```sh
kefir startup enable
kefir status
```

This starts the helper at login; use `kefir open` when you want the browser.
`kefir stop` stops the current session. `kefir uninstall` disables login startup
and stops the helper, keeping your site list and browser profile.

If the helper stops while its browser is open, new proxied requests fail. Start
Kefir again instead of changing the browser to bypass the proxy.

## What it covers

Browser mode handles proxied web connections on ports 80 and 443. It supports
hostname rules even when Chrome’s Secure DNS setting is enabled: Kefir resolves
the proxied destinations using the system resolver. It does not intercept or
decrypt browser DoH traffic.

The launcher disables QUIC and requests that WebRTC avoid non-proxied UDP.
Extensions, browser background traffic and other applications are not all covered
by the web proxy. This is not a device-wide kill switch.

IPv4 is enabled by default. Experimental IPv6 support is available with
`kefir setup --dual-stack`. Private/local destination addresses are not supported
by the proxy. Avoid running a second routing helper with conflicting rules.

For a site list to start with, see [country presets](presets.md).
