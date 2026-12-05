# CI and releases

Every push and pull request runs the complete unit suite on Python 3.11 and
3.14. Changes to application, build or CI files also build the source archive,
build a wheel from that archive, check its contents, run the installed CLI and
scan the application with Bandit. Medium/high findings and scanner errors fail
the job; low findings remain visible in the log.
Workflow changes also run Woodpecker's configuration validator.

These are Woodpecker configurations. They become live once the repository is
activated on Codeberg CI. They do not publish a release or update Homebrew.

## Activate ordinary checks

1. Request access using [Codeberg's Woodpecker onboarding form](https://codeberg.org/Codeberg-e.V./requests/issues/new?template=ISSUE_TEMPLATE%2FWoodpecker-CI.yaml).
2. Once approved, log into [Codeberg CI](https://ci.codeberg.org) with Codeberg
   and enable `KeshaXD/kefir`. Leave the default `.woodpecker` configuration path.
3. Require approval of external pull requests before execution. Keep repository
   secrets and privileged access out of these jobs.
4. Run the pipeline on `main`. Add a CI badge and required checks only after the
   first hosted run succeeds and the check names are visible.

Codeberg's hosted agents run Linux/amd64. No rented machine is needed for these
ordinary checks. See [Codeberg CI](https://docs.codeberg.org/ci/).

## Run the networking tests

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

For automation, `tools/ci/network.yaml` is an **inactive, manual-only template**.
Use a dedicated Woodpecker local-backend agent with Python 3.11+, Git, Docker,
`WOODPECKER_MAX_WORKFLOWS=1` and `role=kefir-network`. Attach it using
[Codeberg's own-agent instructions](https://docs.codeberg.org/ci/agents/).
Run the agent as a dedicated non-root account; Docker access still grants control
of the host. Keep credentials and the agent secret outside the repository.

Before copying the template into `.woodpecker/network.yaml`, restrict agent
access to this repository through server-side controls and require approval of
untrusted pipelines. Verify those controls with the deployed Woodpecker version.
Workflow labels and `when` conditions alone are **not** an access boundary: a PR
can edit them. If the hosted service cannot enforce the restrictions, keep the
lab manual on a disposable machine or use a private CI instance. See
[Woodpecker security boundaries](https://woodpecker-ci.org/docs/usage/security-boundaries).

Start with one 2-vCPU/2-GB Linux machine, one job at a time. Allow disk space for
Docker layers and the Go compiler used to build AmneziaWG. Measure cold-build
memory before increasing concurrency. Mac acceptance still needs a Mac with a
configured VPN; keep those guided routing/reboot tests outside public PR CI.

## Keep the suite fast

The initial audit found 252 unit tests completing in about 0.6 seconds locally,
with no exact duplicate bodies. Keep the complete suite. `python3
tools/test_suite.py` buffers passing-test chatter and prints the five slowest
cases; failures retain their captured output.

The expensive work is image construction and platform acceptance. Cache image
layers, use two Python versions rather than every minor version, skip packaging
for docs-only changes, and run the multi-WireGuard cases once under systemd
instead of repeating them in another container. Do not replace failure-recovery
tests with mocks just to reduce runtime.

The first local container run took about 63 seconds for 45 executed network
scenarios (one additional systemd-only case is skipped in the AmneziaWG job).
Cold image builds are additional; these timings are not a droplet benchmark.

## Release gate

A green fast-CI run is not release approval. Before tagging a release:

1. Run the full Linux labs and applicable guided Mac acceptance tests.
2. Build the final artifacts and run the [release security checks](../tools/README.md),
   including dependency review, pinned runtime verification and ClamAV.
3. Review results and publish immutable versioned artifacts with checksums.
4. Update the Homebrew formula to that version and checksum, then verify a fresh
   install and an upgrade. Users receive it through `brew upgrade kefir`.

Release publishing and tap updates are not automated by these workflows yet.
The existing security badge is a dated scan snapshot, not live CI status.
