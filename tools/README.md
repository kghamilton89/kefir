# Release security checks

These are development/release tools, not installed application dependencies.
Create a separate Python environment and install `security-requirements.txt`.
Install ClamAV separately and update its official signatures with `freshclam`.
Do not enable a scanning daemon or delete/quarantine files as part of this check.

From a clean committed checkout, build the candidate artifacts, then run:

```sh
build/security-tools/bin/python -m build --outdir build/security/artifacts
build/security-tools/bin/python tools/security_scan.py \
  --artifacts build/security/artifacts \
  --runtime build/runtime-cache/python-arm64.tar.gz \
  --clam-db build/security/clamdb \
  --output build/security/review-1
```

Use the matching pinned runtime when checking another architecture. Reports remain
under ignored `build/security/`. The manifest records commit, artifact hashes,
scanner environment, database hashes/version, timestamps and return codes.
The wheel's package files must match the scanned source and the runtime must
match a pinned hash/size. Rebuild and rescan after source or packaging changes.

Bandit retains all findings; medium/high findings and scan errors block the
automated check. Low-severity findings still need review. The current subprocess
calls use argument arrays rather than shell interpolation. Review executable
selection, privilege boundaries and validated arguments when those calls change;
a subprocess warning is neither proof of a vulnerability nor an automatic waiver.
Linux commands are selected from fixed system directories, with root ownership
and non-writable ancestry checks, including symlink targets. Subprocesses receive
a minimal environment rather than inherited PATH or dynamic-loader settings.

pip-audit checks the wheel's declared Python runtime dependencies, not the
unpublished local project name. It does not cover CPython or native libraries in
the standalone helper runtime. Those require a separate runtime advisory review.
ClamAV scans the built wheel, source archive and pinned runtime archive, with
scan-limit alerts enabled. Scanner errors or detections block the check.

`automated_checks_passed` does not mean `release_approved`: reports always leave
the latter false. Review low-severity findings, native runtime advisories,
artifact provenance and platform acceptance before publishing. Passing scans are
not certification that software is secure or malware-free.

To publish a compact snapshot after scanning, run:

```sh
build/security-tools/bin/python tools/publish_scan_summary.py   build/security/review-1/manifest.json --output docs
```

This exports a dated SVG badge and brief report with the exact scanned commit,
tool versions and artifact hashes. It omits local paths and raw findings. Commit
those summaries separately. The badge is a snapshot, not a continuous CI status;
rescan changed source/artifacts before generating the next snapshot.
