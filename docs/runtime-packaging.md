# Protected runtime packaging and bounded daemon validation

Kefir now pins Python Build Standalone's CPython 3.14.10, release 20261201, for
macOS arm64 and x86_64 in `kefir/runtime-manifest.json`. The URLs, byte sizes and
SHA-256 digests come from the upstream release's asset metadata. This pins the
artifact; it is not an independent signature/provenance verification or a malware
scan. Release security tools remain scheduled before Homebrew tap configuration.

Sources: [upstream distribution guidance](https://docs.astral.sh/python-build-standalone/)
and [pinned release](https://github.com/astral-sh/python-build-standalone/releases/tag/20261201).
The bundled runtime retains its upstream licenses. Its updates must be deliberate
manifest changes followed by packaging, native-dependency and lifecycle checks.

## Preparation without administrator privileges

```sh
python -m kefir.runtime_bundle download build/runtime-cache/python-arm64.tar.gz
python -m kefir.runtime_bundle prepare build/runtime-cache/python-arm64.tar.gz --destination build/helper-python
```

The download command selects the current architecture; choose a corresponding
filename on Intel Macs. Existing extraction destinations are refused.

Archive extraction accepts only a bounded `python/` tree of regular files,
directories and internal relative symlinks. It rejects path traversal, duplicate
paths, symlink ancestors, hard links, device nodes and FIFOs; file modes are
normalized without setuid/setgid bits. The installer first makes its own private
copy and verifies that copy before extraction, preventing archive replacement
between checksum verification and extraction.

Every Mach-O file is inspected with `/usr/bin/otool -l`. Native references and
search paths must resolve inside the bundle or into macOS `/usr/lib` and
`/System/Library`; external Homebrew paths and embedded loader-environment
commands are refused. References are checked again after relocation. This audits
declared loader references, not arbitrary runtime `dlopen` calls or malicious code.
`otool` currently requires Apple's developer tools; removing that end-user
prerequisite is still release packaging work.

Installation with `device-service install --runtime-archive PATH` extracts into
`/Library/Application Support/Kefir/device/runtime`, audits the result and checks
root ownership and permissions. It does no downloading as root. The existing
advanced `--python` option still performs filesystem ownership checks; use the
pinned archive path for the dependency-audited distribution flow.

## Bounded live check

Prepare a new empty policy as the ordinary user while the VPN is connected:

```sh
python -m kefir.device_smoke prepare --config build/device-service-check/policy.json --runtime-archive build/runtime-cache/python-arm64.tar.gz
```

Then, from the repository, run the live test with the installed CLI interpreter:

```sh
sudo .venv/bin/python -m kefir.device_smoke run --config build/device-service-check/policy.json --runtime-archive build/runtime-cache/python-arm64.tar.gz --crash
```

It refuses an existing protected installation, a nonempty test policy, an active
foreground worker/watchdog, or unresolved prior route recovery. Baseline HTTPS
checks must agree before installation. It temporarily installs a system service,
uses ordinary-user CLI commands to add/remove one public IPv4 exception, checks
exception and control exits, and reads status without root. With `--crash`, it
kills only the worker PID recorded for this test, observes independent watchdog
cleanup and VPN restoration, then observes launchd restart and checks routing
again. The policy is briefly cleared during crash recovery so a relaunch cannot
race the restored-path measurement.

The test registration expires after eight minutes. A worker's route session is
bounded by the remaining lifetime; launchd retries after expiry cannot apply new
exceptions. Expiry does not delete the boot registration: normal test cleanup
stops and uninstalls it. If the harness itself is killed, expiry limits routing
activity, but run `device-service uninstall` with the same absolute test config
path to remove the remaining registration. The test never reconnects the VPN or
changes the server. Sleep/wake, reboot and different protocols remain separate
acceptance tests.

If cleanup fails, the helper and journal are retained rather than claiming a
successful uninstall. Logs: `/var/log/kefir-device.log` and
`/var/run/kefir-macos/watchdog.log`. Do not delete the helper while its watchdog
may still need it.

## Evidence so far

On the development Apple Silicon Mac: pinned arm64 archive checksum verified;
bundle extracted and relocated; 10 Mach-O files audited successfully; isolated
Python and SSL imports worked; the unit suite passed under the bundled interpreter.
The empty live-test policy was prepared without changing routes.

The user ran the root daemon test on 2026-12-05: protected installation/start,
ordinary-user add/status/remove, measured direct/VPN exits, SIGKILL watchdog
recovery, launchd restart and stop all passed. Final uninstall exposed a race: the
stopped journal was published just before the worker/watchdog released the
ownership lock (EAGAIN). Uninstall now retries only lock contention for up to
65 seconds; other recovery errors fail immediately, and timeout preserves the
installation. Regression tests cover release-after-contention and timeout.
The user then successfully removed the retained installation and reran the
normal lifecycle test with the fix: protected install/start, ordinary-user
add/status/remove, measured traffic, stop and uninstall all passed. The output
ended with `DEVICE SERVICE TEST PASSED`. The helper directory and LaunchDaemon
plist were independently checked and were absent afterward. Measured VPN exit:
143.246.205.90; direct exception exit: 213.232.244.32. These are test observations,
not fixed configuration values.

Together the two runs establish the tested normal lifecycle and earlier crash
recovery/restart on this Apple Silicon Mac with AmneziaWG. The crash test was not
repeated after the uninstall-only fix. Intel execution, system boot, sleep/wake,
other protocols and signed release packaging remain unverified.
