# Experimental Linux backend

This is a foreground routing backend for a separately configured, connected
AmneziaWG or WireGuard interface. It is not automatic integration with the Amnezia
desktop application. macOS routing, server mode, router firmware adapters, boot
integration, and automatic tunnel creation are not implemented.

## Prerequisites

- Linux with root access, Python 3.11+, iproute2 (including ss), nftables, ping,
  and dnsmasq built with nftset support; awg or wg must control the tunnel.
- A standalone tunnel with one peer whose AllowedIPs include 0.0.0.0/0 and,
  when the tunnel has IPv6, ::/0. Use Table=off with awg-quick/wg-quick so the
  tunnel manager does not install default or policy routes.
- A policy created with `kefir setup` pointing at that interface.
- No competing policy-routing or packet-mark manager. Kefir refuses detected
  conflicts rather than assuming it can coexist with them.

## Run and stop

Use an absolute configuration path so sudo does not select root's configuration:

```sh
sudo /absolute/path/to/venv/bin/kefir --config /absolute/path/to/config.json run \
  --experimental --managed-tunnel \
  --dns-direct 9.9.9.9 --dns-vpn 1.1.1.1 --probe 1.1.1.1
```

The probe must answer ICMP through the tunnel. Add `--probe6` with a reachable
IPv6 address to enable protected IPv6. Without it, protected IPv6 follows the
configured disconnect behavior: blocked for `block`, direct for `direct`.
DNS upstreams must be distinct. Selected-domain lookups use the corresponding
upstream; protected DNS upstream traffic uses the tunnel.

For gateway policies, specify each LAN interface with `--lan`. IPv4 and IPv6
forwarding must already be enabled. Kefir marks forwarded traffic and applies
masquerading on tunnel egress. Connected local networks, tunnel transport, and
detected established SSH management peers bypass the tunnel policy. Additional
management destinations can be preserved with repeated `--bypass CIDR` options.

Ctrl-C or SIGTERM restores the original network behavior. This intentionally
removes Kefir's protection. Changes to saved destination lists require a restart;
the running process uses a policy snapshot. Saved autostart choices do not install
a service. `status` describes configuration, not live backend health.

## Failures and recovery

Kefir checks tunnel connectivity periodically. In blocking mode, protected traffic
must not leave through another interface; a runtime fault retains the blocking
rules and recovery journal. In direct-fallback mode, a failed probe removes the
tunnel route. Detection is periodic, and retry probes briefly reinstall the
tunnel route, so this is not instantaneous or interruption-free failover.

After a crash, inspect the problem, stop any surviving Kefir process, then run:

```sh
sudo /absolute/path/to/venv/bin/kefir recover --runtime-dir /run/kefir
```

Recovery removes owned rules and restores the original tunnel mark. It restores
normal networking, including direct access. It refuses to recover a still-running
instance. The runtime directory must be root-owned and not writable by others.

## Domain-routing limits

Domain classification depends on intercepted ordinary TCP/UDP DNS on port 53.
Browser DoH, application DNS caches, and existing connections can bypass this
classification. DNS-derived address sets grow during a run and reset on restart;
they are not a complete, continuously refreshed inventory of a service's addresses.
Shared IPs cannot be distinguished by hostname at this routing layer. An exception
for a shared IP can consequently affect other sites using that IP. The DNS helper
uses the nobody account; other processes with that UID share its DNS exemption.

Country lists are optional starting points, not censorship-evasion guarantees.
See [the disposable lab](../lab/README.md) for reproducible packet-path tests.
Lab coverage does not establish compatibility with a particular deployed server.
