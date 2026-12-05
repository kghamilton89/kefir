# Homebrew candidate

`kefir.rb.in` is the formula template for `kghamilton89/homebrew-kefir`.
Before updating that tap, substitute the candidate version, immutable source
archive URL and its SHA-256. Never use a moving branch archive.

The formula installs an isolated CLI environment. It does not install a daemon,
start a service, change routes or run privileged commands. Users opt into the
protected helper with `kefir setup`; `kefir upgrade` updates an existing helper.
Do not use `brew services` for the protected device service.

For each candidate:

1. Build and scan the wheel, sdist and both pinned helper runtimes from a clean
   commit. Keep scan evidence linked to that exact commit and artifact hashes.
2. Render the formula against that commit's archive, fetch it and check its hash.
3. Run `brew install`, `brew test`, `brew audit` and `brew style` on the candidate.
4. Verify packaged helper install, routing, stop/uninstall and upgrade on a Mac
   with a test VPN. Keep policy preservation and stopped-state checks enabled.
5. Publish the release and update the tap only after candidate acceptance.

The CLI is Python source, not a new native app bundle or installer package.
Developer ID signing is not part of this formula. The separately downloaded
upstream helper runtimes remain pinned by size and SHA-256.
