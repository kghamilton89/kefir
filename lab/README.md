# Disposable network lab

Run from the repository root with Docker on Linux or Docker Desktop. These tests
create temporary client, VPN-server, and LAN network namespaces inside a container.
They generate temporary keys and use synthetic DNS records. They do not connect to
your VPN server or change the host's network configuration.

The images default to UID and GID 65534. The integration commands explicitly
select container root with `--user 0:0` because Kefir checks for UID 0 and the
tests manage network namespaces. For inspection, omit the override and extra
capabilities, for example `docker run --rm --network none kefir-lab id`.

```sh
docker build -f lab/Dockerfile -t kefir-lab .
docker run --rm --network none --user 0:0 \
  --cap-add NET_ADMIN --cap-add SYS_ADMIN \
  --security-opt apparmor=unconfined --security-opt systempaths=unconfined \
  -v "$PWD:/work:ro" kefir-lab
```

For the userspace AmneziaWG implementation:

```sh
docker build -f lab/Dockerfile.awg -t kefir-lab-awg .
docker run --rm --network none --user 0:0 --device /dev/net/tun \
  --cap-add NET_ADMIN --cap-add SYS_ADMIN \
  --security-opt apparmor=unconfined --security-opt systempaths=unconfined \
  -v "$PWD:/work:ro" kefir-lab-awg
```

The extra capabilities allow network namespaces and their sysctls in the disposable
container. Do not mount host networking, credentials, or the Docker socket. The
AmneziaWG build fetches upstream source at the commits pinned in Dockerfile.awg;
upstream components retain their own licenses. It tests non-default handshake
headers, padding, and junk-packet settings, not every protocol version or option.

Both variants use the same assertions for actual IPv4/IPv6 packet paths, DNS
classification, gateway forwarding/NAT, disconnect/reconnect, crash recovery,
rollback, and preservation of unrelated firewall state. Passing these tests does
not establish compatibility with the Amnezia desktop app, a particular server,
router firmware, or a censored network.

For real external protocol endpoints and disposable client containers, see
[the remote VPN lab](remote-vpn-lab.md). Its transport checks do not replace
Kefir backend or macOS client acceptance.

## Multiple outbound tunnels

Add `-e KEFIR_LAB_MULTI=1` to either Docker run command to exercise two outbound
tunnels simultaneously. The lab uses distinct encrypted interfaces and observed
packet counters for each exit, plus a direct path. It covers IPv4/IPv6, independent
disconnect/reconnect, per-tunnel direct fallback, DNS/shared-IP conflicts, gateway
NAT, partial-apply rollback and crash recovery. No public VPN credentials or
cloud resources are needed.

## Linux systemd lifecycle

After building `kefir-lab`, build `lab/Dockerfile.systemd` as
`kefir-lab-systemd`. Run systemd with a **private cgroup namespace** and no network
or host cgroup mounts:

```sh
docker run -d --name kefir-systemd-lab --network none --user 0:0 \
  --cap-add NET_ADMIN --cap-add SYS_ADMIN --cgroupns private \
  --security-opt apparmor=unconfined --security-opt systempaths=unconfined \
  --tmpfs /run --tmpfs /run/lock -v "$PWD:/work:ro" \
  kefir-lab-systemd /bin/sh -c \
  'mount -o remount,rw /sys/fs/cgroup && exec /sbin/init'
docker exec --user 0:0 -e KEFIR_LAB_MULTI=1 kefir-systemd-lab python3 lab/integration.py
docker rm -f kefir-systemd-lab
```

The lifecycle test installs the actual protected snapshot and systemd unit, enables
startup, edits live destinations, kills the worker, checks automatic restart with
protection retained, then stops and uninstalls it. A runtime-only unit override
places the service in the disposable client network namespace. This tests the
service manager and packet paths, not a physical machine's full boot sequence or
VPN-manager startup ordering.
