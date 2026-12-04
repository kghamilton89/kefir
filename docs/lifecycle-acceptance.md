# Guided macOS background lifecycle acceptance

This exercises the **installed** protected device service. It never switches VPNs,
sleeps the Mac, changes Wi-Fi or reboots automatically. Keep the selected VPN
connected initially. Use a fresh disposable policy, not your everyday site list.
It refuses an existing helper installation. No server changes are involved.

The test installs a boot-enabled helper for at most two hours of route activity.
An expired trial cannot apply new exceptions; after wake it pauses/removes them
on reconciliation. Expiry does **not** remove the LaunchDaemon or its files:
run cleanup even if you abandon the test. If the terminal disappears, the protected
checkpoint survives, and the daemon/watchdog retain their normal recovery behavior.
The checkpoint is `/var/db/kefir-lifecycle-test/checkpoint.json`, readable only as
root; it contains test addresses and service identity, not VPN credentials.

## Prepare and start

From the repository, using the already downloaded pinned runtime:

```sh
.venv/bin/python -m kefir.lifecycle_smoke prepare \
  --config build/lifecycle-check/policy.json \
  --runtime-archive build/runtime-cache/python-arm64.tar.gz
sudo .venv/bin/python -m kefir.lifecycle_smoke start \
  --config build/lifecycle-check/policy.json \
  --runtime-archive build/runtime-cache/python-arm64.tar.gz
```

Preparation changes no routes. Start verifies two matching VPN HTTPS exits,
installs/starts the helper, adds one public IPv4 exception using the ordinary-user
CLI and verifies the direct exception and protected VPN control. The installed
service stays running after this command exits. Do not run `kefir start` or repair
its routes during the remaining checks: those commands only observe recovery.

## Guided events

Run each command separately and follow its Terminal prompts:

```sh
sudo .venv/bin/python -m kefir.lifecycle_smoke step --event reconnect
sudo .venv/bin/python -m kefir.lifecycle_smoke step --event sleep
sudo .venv/bin/python -m kefir.lifecycle_smoke step --event network
```

For reconnect, disconnect the selected VPN and press Enter **before reconnecting**.
The harness requires loss of selected VPN ownership, paused state and removal of
owned routes. Reconnect only at its second prompt. For sleep, sleep/wake and
reconnect the VPN if needed, then confirm. For network, switch Wi-Fi or use a
hotspot; a changed interface, gateway or direct exit is required to establish a
measurable network change. Skip the network command if no second network is
available; missing events are not passes.

If another working VPN is available, optionally run:

```sh
sudo .venv/bin/python -m kefir.lifecycle_smoke step --event other-vpn
```

This requires identification of a different active VPN, a safe pause, and then
recovery on the original selected VPN. Deleted lab profiles cannot be used.

Before prompting, transient probe errors are retried at most three times, with
two-second gaps. Attempts are saved under `preflights`, separately from event
results. Wrong routes, mismatched exits or an expired trial fail immediately.
A failed preflight leaves the helper installed: retry the step or run cleanup.
It does not count as a reconnect attempt or pass.

Each prompt has a five-minute limit. After confirmation, the harness allows
90 seconds for recovery and records failed attempts plus final route/HTTPS
observations. A changed VPN public exit makes the check fail rather than silently
accepting a new baseline. Network tests allow the direct exit to change.
A step failure or Ctrl-C during the prompted check attempts uninstall and
preserves the failure record. If cleanup fails, use the explicit cleanup command.

## Reboot and resume

```sh
sudo .venv/bin/python -m kefir.lifecycle_smoke reboot
```

This only saves a checkpoint. Reboot manually, log in, reconnect the originally
selected VPN, then run (within the two-hour deadline):

```sh
cd /Users/kenneth.hamilton/kefir # use your checkout path
sudo .venv/bin/python -m kefir.lifecycle_smoke resume
sudo .venv/bin/python -m kefir.lifecycle_smoke report
```

Resume requires a new macOS boot-session UUID. It checks the existing running
service and traffic without issuing a service start/restart, then uninstalls and
cleans up the fixture. Running resume without rebooting cannot produce a pass.
This establishes recovery after login and VPN reconnection; it does not establish
pre-login VPN availability or that Kefir starts the VPN client itself.

## Cleanup at any time

```sh
sudo .venv/bin/python -m kefir.lifecycle_smoke cleanup
sudo .venv/bin/python -m kefir.lifecycle_smoke report
```

Cleanup verifies the installation belongs to this run, stops/uninstalls it,
checks the service is unloaded and the journal has no owned routes, and removes
the fixture through the normal-user CLI. When the selected VPN is available,
it also verifies both HTTPS destinations return through the VPN. When unavailable,
that final traffic check is explicitly recorded as not tested. The report persists.
A finished run can be replaced with another fresh prepared policy.

## What the evidence means

Only events explicitly marked `passed` are verified. Sleep is user-reported;
reboot uses a changed boot ID; network changes require measurable path changes.
Probes are sampled at checkpoints and during recovery retries, **not continuous
packet capture or proof of zero transient leaks**. Recovery timing starts at the
user's confirmation, not the unknown instant the network became usable. A failed
step uninstalls as cleanup, not as a repair to make the check pass.

The tests cover selected IPv4 destinations. They do not establish DNS, all site
subdomains, IPv6, arbitrary client compatibility, or a kill switch. When the VPN
is absent, ordinary traffic follows macOS routing. Keep protocol/client, OS and
the event report together when recording acceptance. A passing mocked unit test
for this harness is not live lifecycle acceptance.
