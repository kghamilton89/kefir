# Check background recovery

For contributors validating a release, the guided lifecycle harness checks that
an installed device helper recovers without a manual Kefir restart. It is not
needed for everyday use.

It uses a disposable policy and refuses to replace an existing helper. The test
helper stays installed between checks, with a two-hour routing trial limit.
Expiry does not uninstall it; run cleanup if you stop testing.

## Prepare and start

Connect the VPN. From your checkout, using a previously downloaded pinned runtime:

```sh
.venv/bin/python -m kefir.lifecycle_smoke prepare \
  --config build/lifecycle-check/policy.json \
  --runtime-archive build/runtime-cache/python-arm64.tar.gz
sudo .venv/bin/python -m kefir.lifecycle_smoke start \
  --config build/lifecycle-check/policy.json \
  --runtime-archive build/runtime-cache/python-arm64.tar.gz
```

Use the matching runtime archive on an Intel Mac.

## Check a disruption

Run the checks you can actually perform and follow the prompts:

```sh
sudo .venv/bin/python -m kefir.lifecycle_smoke step --event reconnect
sudo .venv/bin/python -m kefir.lifecycle_smoke step --event sleep
sudo .venv/bin/python -m kefir.lifecycle_smoke step --event network
sudo .venv/bin/python -m kefir.lifecycle_smoke step --event other-vpn
```

Do not restart Kefir to help a check pass. For reconnect, leave the VPN disconnected
until the harness asks you to reconnect. Network switching needs another working
network; the other-VPN check needs another working VPN profile.

Sleep is a user-reported action. Recovery probes are sampled; they are not
continuous leak monitoring. Missing checks are not recorded as passes.

## Check a reboot

```sh
sudo .venv/bin/python -m kefir.lifecycle_smoke reboot
```

Reboot manually, reconnect the selected VPN, return to your checkout and run:

```sh
sudo .venv/bin/python -m kefir.lifecycle_smoke resume
```

Resume requires a changed boot-session ID, checks routing without starting Kefir,
and then cleans up. Complete it within the original two-hour trial window.

## Finish or cancel

```sh
sudo .venv/bin/python -m kefir.lifecycle_smoke cleanup
sudo .venv/bin/python -m kefir.lifecycle_smoke report
```

The local report remains at `/var/db/kefir-lifecycle-test/checkpoint.json`.
Keep detailed acceptance results local; use the public docs for supported behavior
and limitations, not development-session transcripts.
