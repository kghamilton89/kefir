"""Offline, reviewed starter lists, not measurements of current blocking.

Service domains are independently curated. Sources document country context;
they do not establish that every suggested domain is blocked on every network.
"""
from copy import deepcopy

REVISION = 1
REVIEWED = "2026-12-04"
LIMITS = (
    "Suggested routing destinations, not a live blocklist or complete service coverage. "
    "A working tunnel and global connectivity are required. These lists do not defeat "
    "VPN protocol blocking, shutdowns, or service-side country restrictions. "
    "Choose a supported routing mode and start its helper to use the saved list."
)

# No entire country TLDs, provider ASNs, IP ranges, or generic CDN suffixes.
SERVICES = {
    "youtube": ("YouTube", ["youtube.com", "youtu.be", "youtube-nocookie.com", "ytimg.com", "googlevideo.com"]),
    "telegram": ("Telegram web/downloads", ["telegram.org", "t.me", "telegram.me", "telesco.pe"]),
    "signal": ("Signal", ["signal.org", "signal.art", "signal.group", "signal.link", "signal.me"]),
    "whatsapp": ("WhatsApp", ["whatsapp.com", "whatsapp.net", "wa.me"]),
    "facebook": ("Facebook", ["facebook.com", "facebook.net", "fb.com", "fbcdn.net", "fbsbx.com"]),
    "instagram": ("Instagram", ["instagram.com", "cdninstagram.com"]),
    "x": ("X / Twitter", ["x.com", "twitter.com", "t.co", "twimg.com"]),
    "discord": ("Discord", ["discord.com", "discord.gg", "discordapp.com", "discordapp.net", "discord.media"]),
    "wikipedia": ("Wikipedia", ["wikipedia.org", "wikimedia.org"]),
    "proton": ("Proton web services", ["proton.me", "protonmail.com", "protonmail.ch"]),
    "bbc": ("BBC", ["bbc.com", "bbc.co.uk", "bbci.co.uk"]),
    "dw": ("Deutsche Welle", ["dw.com"]),
    "rferl": ("Radio Free Europe / Radio Liberty", ["rferl.org", "svoboda.org", "azattyq.org", "radiofarda.com"]),
    "meduza": ("Meduza", ["meduza.io"]),
    "google": ("Google web services (broad)", ["google.com", "gmail.com", "gstatic.com", "googleusercontent.com"]),
}


def _country(name, slug, services, context, kind="access-starter", aliases=()):
    return dict(name=name, aliases=list(aliases), kind=kind, services=services.split(),
                context=context,
                sources=[f"https://freedomhouse.org/country/{slug}/freedom-net/2025"],
                evidence_period="Freedom on the Net 2025 (historical context, not live status)")


COUNTRIES = {
    "cn": _country("China", "china", "google youtube facebook instagram x telegram signal whatsapp wikipedia bbc dw proton",
                   "The 2025 report describes extensive restrictions on internet access and expression.", aliases=("china",)),
    "ru": _country("Russia", "russia", "youtube instagram facebook x discord signal telegram whatsapp bbc dw rferl meduza proton",
                   "The 2025 report documents platform blocking, YouTube throttling, and regional connectivity disruptions.", aliases=("russia",)),
    "ir": _country("Iran", "iran", "youtube instagram facebook x telegram signal whatsapp bbc dw rferl proton",
                   "The 2025 report documents severe restrictions and a nationwide shutdown. Availability varies with network and time.", aliases=("iran",)),
    "tr": _country("Türkiye", "turkey", "x youtube instagram facebook discord telegram signal wikipedia bbc dw",
                   "The 2025 report documents online censorship. These are suggested destinations to review, not permanent nationwide blocking claims.", aliases=("turkiye", "türkiye", "turkey")),
    "by": _country("Belarus", "belarus", "youtube telegram x discord signal bbc dw rferl",
                   "The 2025 report documents election-period restrictions on foreign sites and communications platforms.", aliases=("belarus",)),
    "mm": _country("Myanmar", "myanmar", "facebook instagram whatsapp signal telegram youtube x bbc",
                   "The 2025 report describes a severely restricted internet environment. A routing list cannot restore a disconnected network.", aliases=("myanmar", "burma")),
    "pk": _country("Pakistan", "pakistan", "x youtube facebook instagram whatsapp telegram signal bbc",
                   "The 2025 report documents platform restrictions and disruptions; availability changes across time and networks.", aliases=("pakistan",)),
    "vn": _country("Vietnam", "vietnam", "telegram signal bbc dw wikipedia proton",
                   "The 2025 report describes substantial controls over online information and expression.", aliases=("vietnam",)),
    "ae": _country("United Arab Emirates", "united-arab-emirates", "whatsapp signal telegram discord bbc proton",
                   "A communications-oriented starter list in a restricted internet environment. Calls may use direct IPs not captured by domain lists.", aliases=("uae", "united arab emirates")),
    "eg": _country("Egypt", "egypt", "signal whatsapp telegram bbc dw proton",
                   "The 2025 report documents news-site and VoIP restrictions. These domains do not cover every call endpoint.", aliases=("egypt",)),
    "sa": _country("Saudi Arabia", "saudi-arabia", "signal telegram bbc dw wikipedia proton",
                   "The 2025 report describes a restricted online environment. Suggested services are not a verified local blocklist.", aliases=("saudi arabia", "saudi")),
    "kz": _country("Kazakhstan", "kazakhstan", "signal telegram bbc dw rferl proton",
                   "The 2025 report cites measured blocking of media sites and circumvention tools.", aliases=("kazakhstan",)),
    "us": _country("United States", "united-states", "signal proton wikipedia",
                   "Optional privacy routing for selected services. This profile does not assert nationwide VPN or service blocking.",
                   kind="privacy-starter", aliases=("usa", "united states", "united states of america")),
    "gb": _country("United Kingdom", "united-kingdom", "signal proton wikipedia",
                   "Optional privacy routing. The 2025 report describes relatively limited website blocking alongside privacy concerns.",
                   kind="privacy-starter", aliases=("uk", "united kingdom", "britain")),
    "fr": _country("France", "france", "signal proton wikipedia",
                   "Optional privacy routing for selected services. This profile does not assert nationwide VPN or service blocking.",
                   kind="privacy-starter", aliases=("france",)),
    "kp": dict(name="North Korea", aliases=["north korea", "dprk"], kind="connectivity-advisory", services=[],
               context="Ordinary citizens generally lack access to the global internet. A local intranet alone cannot reach a VPN server. No deployable domain list is offered without evidence of a usable external connection.",
               sources=["https://datareportal.com/reports/digital-2026-north-korea"],
               evidence_period="Digital 2026: North Korea; connectivity context only"),
}


def resolve(value):
    value = value.strip().casefold()
    for code, item in COUNTRIES.items():
        if value == code or value == item["name"].casefold() or value in item["aliases"]:
            return code
    raise ValueError(f"Unknown country preset: {value}. Run kefir preset list.")


def get(value):
    code = resolve(value)
    item = deepcopy(COUNTRIES[code])
    item.update(code=code, revision=REVISION, reviewed=REVIEWED, limitations=LIMITS,
                routing="listed-vpn", requires_subdomains=True)
    item["domains"] = sorted({domain for service in item["services"] for domain in SERVICES[service][1]})
    item["service_names"] = [SERVICES[x][0] for x in item["services"]]
    return item


def catalog():
    return [get(code) for code in sorted(COUNTRIES, key=lambda code: COUNTRIES[code]["name"])]


def attached_sites(data):
    return {domain for item in data.get("presets", {}).values() for domain in item["domains"]}


def effective_sites(data):
    # Manual additions are explicit; removing a preset must never remove them.
    return sorted(set(data["sites"]) | (attached_sites(data) - set(data.get("preset_exclusions", []))))


def attach(data, value):
    item = get(value)
    if item["kind"] == "connectivity-advisory":
        raise ValueError("North Korea is an information-only profile, not an installable routing list. Use kefir preset show kp.")
    if data["mode"] == "server":
        raise ValueError("Country routing presets require device or gateway mode.")
    if data["routing"] != "listed-vpn":
        raise ValueError("These presets send destinations through VPN. Remove existing presets before changing routing mode; choose listed-vpn in setup to add one.")
    if not data["subdomains"]:
        raise ValueError("Country presets require subdomain inclusion. Enable it with kefir setup first.")
    result = deepcopy(data)
    # Snapshot domains and provenance so future catalogue changes are opt-in.
    result.setdefault("presets", {})[item["code"]] = {
        key: item[key] for key in ("revision", "reviewed", "domains", "sources")
    }
    return result


def detach(data, value):
    code = resolve(value)
    result = deepcopy(data)
    result.setdefault("presets", {}).pop(code, None)
    return result
