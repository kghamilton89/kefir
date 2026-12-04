# Browser hostname mode (experimental, macOS)

This optional mode handles hostname and subdomain decisions before DNS resolution.
It runs a local SOCKS5 TCP proxy, bound only to 127.0.0.1. A separate Chrome profile
sends browser HTTP/HTTPS requests through it. Each upstream IPv4 socket is bound
to either the selected physical interface or the verified VPN interface using
macOS IP_BOUND_IF. No administrator password, route changes, server changes,
certificates, TLS interception, or system-wide proxy settings are needed.

## Secure DNS and subdomains

Chrome sends destination hostnames to SOCKS5 proxies for proxy-side resolution:
[Chromium proxy documentation](https://chromium.googlesource.com/chromium/src/+/HEAD/net/docs/proxy.md).
Kefir matches that original hostname, then uses the macOS resolver to find its IPv4
addresses and connects on the selected interface. Browser Secure DNS settings can
remain enabled, but proxied destination resolution is done by Kefir, **not by
browser DoH**. This is not DoH interception or decryption and does not demonstrate
that browser DoH queries were sent. The macOS resolver's own DNS transport is not
changed. Browser background DNS and other traffic are outside this guarantee.

A rule for `example.com` with subdomains enabled matches the root and any depth of
subdomain, such as `a.b.example.com`. It does not match `notexample.com` or
`example.com.attacker.test`. Matching uses normalized IDNA names and DNS label
boundaries, without enumerating or guessing subdomains. Two hostnames sharing an
IP can take different paths because their proxy sockets are independent. This
avoids the shared-IP behavior of system-wide host routes.

A domain is not a complete service. Third-party sign-in, payments, media and CDN
hosts need their own rules. `bundles` lists curated starter groups reused from the
country-preset catalog; `add-bundle youtube` adds the listed domains to your policy.
These are additive snapshots, not a guarantee of complete service coverage. No
entire generic CDN or country TLD is added automatically. Remove individual rules
with `remove`; removing a parent does not remove separately listed child rules.

## Unified background workflow

For the current configure-once workflow, use `kefir setup`, `kefir start`, and
`kefir open`. Optional login startup is `kefir startup enable`; stop/restart and
service-identity tracking are described in [the CLI workflow](cli-workflow.md).
The commands below remain available as a legacy foreground workflow.

## Use

From the installed virtual environment (or prefix with `python -m kefir`):

```sh
kefir browser setup
kefir browser add example.com
kefir browser explain www.example.com
kefir browser bundles
kefir browser add-bundle youtube
kefir browser launch --tunnel utun10
```

Use the verified current tunnel interface; `utun10` is an example. The default
browser policy is separate at `~/.config/kefir/browser.json`. Setup defaults to
VPN traffic with direct exceptions, includes subdomains, and requires no direct
fallback for protected proxy sockets. Both listed-direct and listed-vpn policies
are supported. Country presets must still obey their existing policy constraints.

`launch` opens a separate persistent Kefir Chrome profile at
`~/.local/share/kefir/chrome`, starts the proxy, and stays in the foreground. On
first creation this profile has Secure DNS configured; existing profile settings
are preserved. Your normal Chrome profile and other browsers are untouched. Keep
this terminal running. Closing the dedicated browser normally stops the launcher.
If the proxy exits while the browser remains open, proxied requests fail; restart
the launcher rather than adding a direct fallback. To remove the optional browser
mode, stop it and remove its separate policy/profile if no longer wanted; it has
not installed a service or changed system settings.

In another terminal, `kefir browser add/remove/list/explain` manages rules. Each
**new connection** reads the latest policy. Existing HTTP/2, WebSocket and other
connections keep their established path; closing a tab may not end a pooled
connection. Restart the dedicated browser to guarantee all connections use a new
policy. This is not a browser extension and does not control normal browser tabs.

For manually configured clients, `kefir browser run --tunnel utun10` exposes
`socks5h://127.0.0.1:1088`. Use proxy-side DNS. Local processes can use this loopback
proxy; it is not an authentication boundary between users on the same computer.
It refuses private/non-public destination addresses and destination ports other
than 80/443, has a 64-connection limit, and retains no browsing log.

## Limits

- IPv4 TCP only. IPv6 literal URLs and IPv6-only origins fail; no IPv6 system policy.
- QUIC is disabled for the dedicated Chrome launcher so supported requests use TCP.
  UDP/WebRTC is not proxied; the launcher requests disabling non-proxied WebRTC UDP.
  That setting is not a general claim that every browser traffic type is covered.
- Browser extensions, background services, DNS prefetch, and other applications
  are outside the HTTP/HTTPS proxy guarantee. This is not a system kill switch.
- VPN interface name and index are pinned at startup. Changed identity refuses
  new protected connections; verify the new interface and restart. Never fall
  back to an unbound socket when binding or connecting fails.
- Do not run the system-wide route companion with conflicting exceptions at the
  same time. The modes are separate experiments, not a verified combined setup.
- DNS lookups use the system resolver and can block a worker. Worker concurrency
  is bounded; connections have bounded buffers and a 60-second idle timeout.
- Tested browser: installed Google Chrome. Safari/Firefox/Brave are not certified
  by the Chrome test merely because they support proxies.

## Verification

```sh
python -m kefir.browser_smoke --tunnel utun10
```

This requires no sudo. It uses disposable headless Chrome profiles with Secure DNS
configured and checks the actual public exit IP for a subdomain of a listed
parent and an unrelated VPN control. It removes/restores the rule between fresh
browser connections and checks that a stopped proxy produces a browser proxy
error. It never uses your normal profile or changes network configuration.

On the development Mac, live socket binding and the Chrome split/remove/restore
checks passed. The test does not establish browser DoH query transport; it verifies
hostname routing with Secure DNS configured while SOCKS5 resolves destinations
in Kefir. Unit tests cover deep subdomains, suffix lookalikes, IDNA, shared-IP
policy isolation, interface changes, binding failures, private-address rejection,
SOCKS protocol restrictions and opaque bidirectional payload relay.
