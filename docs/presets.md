# Country presets

Kefir includes 16 offline country profiles. Fifteen offer small, curated starter
lists of destinations to send through an **already working VPN**. North Korea
has an information-only connectivity profile. Country names describe the user's
network context, not the location of a VPN exit server.

These are not comprehensive or real-time blocklists, and no preset is a verified
way to evade protocol detection. They do not change AmneziaWG obfuscation parameters,
select a server, or establish a tunnel. This release still does not apply routing.

## Use

```sh
kefir preset list
kefir preset show china
kefir setup --preset cn       # New configuration, with review before saving
kefir preset add ru          # Existing configuration; preview and confirmation
kefir preset remove ru       # Preview the list change and confirm
kefir list                   # Effective manual + preset entries
kefir plan
```

`kefir` also offers a Country presets menu. Names, two-letter codes, and aliases
such as `usa`, `uk`, `turkiye`, and `uae` work. Use quotes for names with spaces.
`--yes` on `preset add`/`remove` skips confirmation for scripted use but still
prints the preview. Browsing does not require setup or make network requests.

Country presets require device/gateway mode, `listed-vpn`, and subdomain inclusion.
They never flip a user's existing routing mode. In `listed-direct` mode the same
list would bypass the VPN, so Kefir refuses that combination. Remove active
presets before switching to that mode or disabling subdomain inclusion.

## Catalogue and evidence

Revision 1. Sources reviewed on **2026-12-04**. The Freedom House reports below
describe their **2025 reporting period**, not current measurements. They support
country context, not the claim that each bundled domain is currently blocked.
The exact domain list is independently curated in `kefir/presets.py`; use
`kefir preset show CODE` to see services, domains, scope, limitations, and sources.

| Code | Country | Purpose | Context source |
| --- | --- | --- | --- |
| cn | China | Access starter | [2025 report](https://freedomhouse.org/country/china/freedom-net/2025) |
| ru | Russia | Access starter | [2025 report](https://freedomhouse.org/country/russia/freedom-net/2025) |
| ir | Iran | Access starter | [2025 report](https://freedomhouse.org/country/iran/freedom-net/2025) |
| kp | North Korea | Connectivity advisory only | [Digital 2026](https://datareportal.com/reports/digital-2026-north-korea) |
| tr | Türkiye | Access starter | [2025 report](https://freedomhouse.org/country/turkey/freedom-net/2025) |
| by | Belarus | Access starter | [2025 report](https://freedomhouse.org/country/belarus/freedom-net/2025) |
| mm | Myanmar | Access starter | [2025 report](https://freedomhouse.org/country/myanmar/freedom-net/2025) |
| pk | Pakistan | Access starter | [2025 report](https://freedomhouse.org/country/pakistan/freedom-net/2025) |
| vn | Vietnam | Access starter | [2025 report](https://freedomhouse.org/country/vietnam/freedom-net/2025) |
| ae | United Arab Emirates | Communications/access starter | [2025 report](https://freedomhouse.org/country/united-arab-emirates/freedom-net/2025) |
| eg | Egypt | Communications/access starter | [2025 report](https://freedomhouse.org/country/egypt/freedom-net/2025) |
| sa | Saudi Arabia | Access starter | [2025 report](https://freedomhouse.org/country/saudi-arabia/freedom-net/2025) |
| kz | Kazakhstan | Access starter | [2025 report](https://freedomhouse.org/country/kazakhstan/freedom-net/2025) |
| us | United States | Optional privacy starter | [2025 report](https://freedomhouse.org/country/united-states/freedom-net/2025) |
| gb | United Kingdom | Optional privacy starter | [2025 report](https://freedomhouse.org/country/united-kingdom/freedom-net/2025) |
| fr | France | Optional privacy starter | [2025 report](https://freedomhouse.org/country/france/freedom-net/2025) |

US, UK, and France offer the same small opt-in set (Signal, Proton, Wikipedia),
without asserting that those services or VPNs are blocked nationwide. Other lists
suggest communications, media, and information services for review; conditions
vary by provider, region, and date. A service being listed is not a political
classification or a claim about its present availability.

North Korea is included for accurate discovery and context. Ordinary citizens
generally lack access to the global internet. Installing a domain list on an
isolated intranet cannot provide a path to an external VPN server. Consequently
`preset show kp` works but `preset add kp` returns an explanation without saving.

## Ownership, exclusions, and updates

Adding a preset stores a snapshot of its domains, revision, source links, and
review date. Installing a new Kefir version does not silently update that snapshot.
Re-run `preset add CODE` to preview and accept the catalogue's current version.
Personal entries and saved exclusions survive that update. Multiple presets can
coexist; their union is deduplicated.

Manual sites remain separate. Removing a preset removes only its contribution:
domains also supplied by another preset or added manually remain. `kefir list`
and `kefir plan` show the same effective union.

`kefir remove youtube.com` removes that exact list entry and records a persistent
exclusion from all presets. `kefir add youtube.com` restores it as a manual entry.
Other YouTube domains remain; removing one domain does not remove a service.
Exclusions are exact list-entry exclusions, **not** arbitrary subdomain bypass
rules. Kefir rejects a removal if a broader remaining domain still covers it.

## Coverage limits

- Lists contain domains, not entire national TLDs, provider networks, or shared
  CDN suffixes. Even a service-owned domain can serve multiple products: Google's
  `google.com`/`gstatic.com`/`googleusercontent.com`, for example, are broad.
- Login flows, regional domains, external assets, direct-IP messaging, UDP calls,
  and push notifications may need additional rules. Telegram's web/download
  domains do not represent all native-client connections.
- DNS caches and encrypted DNS can bypass a future DNS-driven routing engine;
  they are unresolved backend integration tasks, not solved by these lists.
- A working VPN does not guarantee a service accepts the exit country. No preset
  bypasses identity checks or makes service-side restrictions disappear.
- There is no geolocation, telemetry, automatic update download, or active probe.
  Connectivity must be tested separately before advertising production support.

Contributions should distinguish a source about country conditions from evidence
about an individual blocked service. Record the measurement date/network for any
future measured blocking claim, explain newly added domains, and increment the
catalogue revision when the effective lists change.
