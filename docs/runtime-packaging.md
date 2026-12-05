# Maintaining the Mac helper runtime

This page is for contributors packaging the device helper. For normal setup,
use `kefir setup` and follow the [device guide](device-service.md).

The device helper uses its own protected Python runtime so it does not execute
from a user-writable checkout or Homebrew environment. Supported runtime archives
for Apple Silicon and Intel Macs are pinned in `kefir/runtime-manifest.json`.

## Prepare a runtime

Download and check the current architecture’s archive as your normal user:

```sh
python -m kefir.runtime_bundle download build/runtime-cache/python.tar.gz
python -m kefir.runtime_bundle prepare build/runtime-cache/python.tar.gz \
  --destination build/helper-python
```

Use a new extraction destination. The installer verifies archive size and SHA-256,
checks archive paths and links, and audits declared native-library dependencies.
Device installation copies the verified runtime and worker into a root-owned
location. It does not download as root.

Native dependency inspection reads bounded Mach-O metadata directly. It rejects
malformed tables and loader-environment overrides, and keeps the same internal
or system-library restriction without invoking Apple developer tools. The
reader is compared with `otool` during release preparation on both pinned
architecture archives; `otool` is not needed during user installation.

## Update checklist

1. Update the architecture-specific URLs, sizes and hashes in the manifest.
2. Prepare the runtime and verify that its dependencies stay within the bundle
   or approved system-library locations.
3. Rebuild Kefir and run the [release security checks](../tools/README.md), including
   the exact runtime archive intended for distribution.
4. Review CPython and native-library advisories separately from `pip-audit`.
5. Validate install, routing, recovery and uninstall with the packaged runtime.

Keep upstream runtime licenses in the distribution. After updating the CLI, use `kefir upgrade` to replace an installed helper and
its runtime while preserving policy and the prior running/stopped state.
Updating the CLI alone does not update the protected copy.
