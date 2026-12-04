# Temporary remote VPN compatibility lab

This lab complements the isolated routing-engine tests. It provisions three real
VPN transports on a disposable Ubuntu droplet and validates them from disposable
Linux containers before manual macOS client acceptance. It does not modify the
existing user VPN server or change the Mac's connection automatically.

## Boundaries and provisioning

`vpn_server.py` refuses non-root execution, hosts whose name does not begin with
`kefir-vpn-lab-`, and reprovisioning over existing credentials. It creates:

- WireGuard on UDP 51820, pool 10.78.0.0/24, one client.
- OpenVPN on UDP 1194, pool 10.79.0.0/24, certificate authentication and tls-crypt.
- strongSwan IKEv2 on UDP 500/4500, pool 10.80.0.0/24, certificate authentication.
- A dedicated nftables forwarding/NAT table, with TCP MSS bounded to 1200 bytes
  for traffic through the lab pools. This avoids large TLS packet stalls when the
  test tunnel is itself carried over the Mac's existing VPN.

Apply it only to a new disposable host with a cloud firewall allowing the VPN
ports, required outbound traffic, and SSH restricted to the operator's addresses.
The actual test droplet uses a dedicated SSH key and a locally pinned host key.
DigitalOcean credentials never go onto the droplet. No backups, attached volumes
or reserved IPs are requested.

Generated keys, profiles, cloud-init data and account-specific resource IDs live
outside this repository. On the development Mac they are under
`~/.local/share/kefir/vpn-lab/`, mode 0700, with private profiles mode 0600.
Import copies are in `~/Downloads/Kefir VPN Lab/`. Never commit those files.
The resource record includes the droplet, firewall, SSH key and tag IDs; a local
`teardown.py --delete` removes only the recorded lab resources after checking
ownership. The server remains billable until deleted, including when powered off.

The test CA/client certificates expire after seven days. The IKEv2 mobileconfig
contains the test identity and temporary CA; it is a removable user profile.
Remove it after the tests. These IPv4-only lab profiles are not production privacy
configurations, do not provide IPv6 protection, and do not claim censorship
resistance.

## Container transport checks

```sh
docker build -f lab/Dockerfile.protocols -t kefir-protocol-lab .
docker run --rm --cap-add NET_ADMIN --device /dev/net/tun \
  -v "$HOME/.local/share/kefir/vpn-lab/profiles:/profiles:ro" \
  -v "$PWD/lab:/work:ro" kefir-protocol-lab \
  python3 /work/protocol_client.py wireguard
```

Repeat with `openvpn` and `ikev2`. No host network, host routing changes or Docker
socket mount is used. The only credential mount is the lab profiles, read-only.
A controller should impose an overall timeout and remove its named test container
in `finally`, including on failure. The client checks authenticated establishment
and the actual HTTPS public exit. DNS is set inside the container to the profiles'
public resolver; Docker's private host resolver is not routable through the VPN.

## Recorded evidence (2026-12-05)

All three client-container tests passed against the same DigitalOcean server,
with HTTPS exiting through its public IP. Server services were active, all expected
UDP listeners were present, and the server certificate verified against the lab CA.
Server package versions: WireGuard tools 1.0.20210914-1ubuntu4, OpenVPN
2.6.19-0ubuntu0.24.04.5, strongSwan swanctl 5.9.13-2ubuntu4.24.04.5.

An initial WireGuard test used Docker's private resolver after replacing the
container's route, which prevented DNS resolution; the harness now uses the
profile's resolver. IKEv2 authenticated and passed pinned-destination HTTPS but
had intermittent TLS stalls on the nested path; the bounded MSS rules resolved
the observed issue. The final normal hostname HTTPS checks passed for all three.

These results establish remote transport/server readiness only. They do not
establish Kefir routing, reconnect behavior or service-identity discovery with
WireGuard.app, OpenVPN Connect, or macOS native IKEv2. Those are the next manual
client acceptance steps in `docs/vpn-compatibility.md`.
