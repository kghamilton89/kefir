# CI and releases

Every push and pull request runs the complete unit suite on Python 3.11 and
3.14. Changes to application, build or CI files also build the source archive,
build a wheel from that archive, check its contents, run the installed CLI and
scan the application with Bandit. Medium/high findings and scanner errors fail
the job; low findings remain visible in the log.

GitHub Actions workflows live in `.github/workflows/` and run on GitHub-hosted
Ubuntu runners. They use read-only repository permissions, no project secrets,
pinned action commits and bounded job runtimes. New pushes cancel superseded
runs on the same branch. They do not publish a release or update Homebrew.

## View or rerun checks

Open [Actions](https://github.com/kghamilton89/kefir/actions). Select **Tests**,
**Package and security** or **Network lab** to inspect a run, or use **Run workflow** on `main`.
No Codeberg approval or self-hosted runner is needed for these checks.

The original `.woodpecker/` configurations are retained for the Codeberg copy;
they are not executed by GitHub Actions. Codeberg activation is optional.

## Run the networking tests

The **Network lab** workflow runs on a disposable GitHub-hosted Ubuntu VM after
relevant changes reach `main`, on version tags, or through **Run workflow**.
It builds the lab images and runs the full matrix sequentially, with a 30-minute
job limit. It has no project secrets and does not run automatically on pull
requests. No rented runner or external VPN server is required.

To run the same checks locally:

```sh
python3 tools/network_ci.py
```

Use a dedicated Linux Docker host, or Docker Desktop for local development.
The command builds reusable images and runs the cases sequentially:

| Lab | Coverage |
| --- | --- |
| WireGuard, single tunnel | Routing, DNS, IPv4/IPv6, cleanup and failures |
| WireGuard, multiple tunnels + systemd | Separate exits, live updates, failure isolation, protected service and worker restart |
| AmneziaWG, multiple tunnels | Same routing cases against the userspace protocol implementation; systemd case skipped |

Each lab creates its endpoints inside a network-isolated container. It does not
need separate droplets for VPN servers, public VPN credentials, or changes to the
host's routing. Containers need NET_ADMIN and SYS_ADMIN; AmneziaWG also needs
`/dev/net/tun`. The systemd lab uses a private cgroup namespace. Docker access is
powerful: keep this runner separate from production and personal machines.

The runner removes its own uniquely named containers after success, failure or
normal cancellation. A host crash or SIGKILL can leave a `kefir-ci-*` container;
inspect and remove those before reusing the machine. Do not globally prune an
unrelated Docker host. `--skip-build` is for local iteration; CI builds normally
to detect Dockerfile changes while reusing cached layers.

The old `tools/ci/network.yaml` remains an inactive Woodpecker template for
anyone choosing that service. GitHub uses `.github/workflows/network.yml`.

Mac acceptance still needs a Mac with a configured VPN; keep guided
routing/reboot tests separate from the hosted Linux lab.

## Keep the suite fast

The initial audit found 252 unit tests completing in about 0.6 seconds locally,
with no exact duplicate bodies. Keep the complete suite. `python3
tools/test_suite.py` buffers passing-test chatter and prints the five slowest
cases; failures retain their captured output.

The expensive work is image construction and platform acceptance. Reuse local image
layers, use two Python versions rather than every minor version, skip packaging
for docs-only changes, and run the multi-WireGuard cases once under systemd
instead of repeating them in another container. Do not replace failure-recovery
tests with mocks just to reduce runtime.

The first local container run took about 63 seconds for 45 executed network
scenarios (one additional systemd-only case is skipped in the AmneziaWG job).
Cold image builds are additional. GitHub-hosted VMs currently build from a cold
cache on each run; these local timings do not predict total hosted job duration.

## Release gate

A green fast-CI run is not release approval. Before tagging a release:

1. Run the full Linux labs and applicable guided Mac acceptance tests.
2. Build the final artifacts and run the [release security checks](../tools/README.md),
   including dependency review, pinned runtime verification and ClamAV.
3. Review results and publish immutable versioned artifacts with checksums.
4. Update the Homebrew formula to that version and checksum, then verify a fresh
   install and an upgrade. Users receive it through `brew upgrade kefir`.

Release publishing and tap updates are not automated by these workflows yet.
The Tests and Network lab badges show live GitHub Actions status. The security
badge is a separate dated scan snapshot.
