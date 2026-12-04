# Country presets

Pick a country to add its websites to your VPN list. You can change the list afterward.

| Country | Code | Websites included |
| --- | --- | --- |
| China | `cn` | Google and Gmail, YouTube, Facebook, Instagram, X / Twitter, Telegram, Signal, WhatsApp, Wikipedia, BBC, Deutsche Welle, Proton |
| Russia | `ru` | YouTube, Instagram, Facebook, X / Twitter, Discord, Signal, Telegram, WhatsApp, BBC, Deutsche Welle, Radio Free Europe / Radio Liberty, Meduza, Proton |
| Iran | `ir` | YouTube, Instagram, Facebook, X / Twitter, Telegram, Signal, WhatsApp, BBC, Deutsche Welle, Radio Free Europe / Radio Liberty, Proton |
| North Korea | `kp` | No websites; no installable preset. |
| Türkiye | `tr` | X / Twitter, YouTube, Instagram, Facebook, Discord, Telegram, Signal, Wikipedia, BBC, Deutsche Welle |
| Belarus | `by` | YouTube, Telegram, X / Twitter, Discord, Signal, BBC, Deutsche Welle, Radio Free Europe / Radio Liberty |
| Myanmar | `mm` | Facebook, Instagram, WhatsApp, Signal, Telegram, YouTube, X / Twitter, BBC |
| Pakistan | `pk` | X / Twitter, YouTube, Facebook, Instagram, WhatsApp, Telegram, Signal, BBC |
| Vietnam | `vn` | Telegram, Signal, BBC, Deutsche Welle, Wikipedia, Proton |
| United Arab Emirates | `ae` | WhatsApp, Signal, Telegram, Discord, BBC, Proton |
| Egypt | `eg` | Signal, WhatsApp, Telegram, BBC, Deutsche Welle, Proton |
| Saudi Arabia | `sa` | Signal, Telegram, BBC, Deutsche Welle, Wikipedia, Proton |
| Kazakhstan | `kz` | Signal, Telegram, BBC, Deutsche Welle, Radio Free Europe / Radio Liberty, Proton |
| United States | `us` | Signal, Proton, Wikipedia |
| United Kingdom | `gb` | Signal, Proton, Wikipedia |
| France | `fr` | Signal, Proton, Wikipedia |

The USA, UK and France presets use the same optional list: Signal, Proton and
Wikipedia. Inclusion in a preset does not mean a website is blocked everywhere
in that country. North Korea currently has no installable list.

## Use a preset

```sh
kefir preset list
kefir preset show russia
kefir preset add ru
kefir list
kefir preset remove ru
```

Country names and codes both work: `china` or `cn`, `russia` or `ru`, `uk` or
`gb`, `uae` or `ae`. Quote names containing spaces.

**Presets send listed sites through your existing VPN.** On macOS, choose browser
mode during `kefir setup`, then answer **no** to “Use the list for direct-connection
exceptions?” Device mode currently supports direct exceptions only, so these
presets cannot be used in that mode. For Linux, choose listed sites through VPN
with subdomains enabled; see [Linux setup](linux-backend.md).

To include a preset during initial setup, use `kefir setup --preset ru` and make
the same routing choice.

## Websites and their exact domains

Each country list above includes all domains shown here for its listed websites,
including their subdomains.

| Website | Domains added |
| --- | --- |
| YouTube | `youtube.com`, `youtu.be`, `youtube-nocookie.com`, `ytimg.com`, `googlevideo.com` |
| Telegram | `telegram.org`, `t.me`, `telegram.me`, `telesco.pe` |
| Signal | `signal.org`, `signal.art`, `signal.group`, `signal.link`, `signal.me` |
| WhatsApp | `whatsapp.com`, `whatsapp.net`, `wa.me` |
| Facebook | `facebook.com`, `facebook.net`, `fb.com`, `fbcdn.net`, `fbsbx.com` |
| Instagram | `instagram.com`, `cdninstagram.com` |
| X / Twitter | `x.com`, `twitter.com`, `t.co`, `twimg.com` |
| Discord | `discord.com`, `discord.gg`, `discordapp.com`, `discordapp.net`, `discord.media` |
| Wikipedia | `wikipedia.org`, `wikimedia.org` |
| Proton | `proton.me`, `protonmail.com`, `protonmail.ch` |
| BBC | `bbc.com`, `bbc.co.uk`, `bbci.co.uk` |
| Deutsche Welle | `dw.com` |
| Radio Free Europe / Radio Liberty | `rferl.org`, `svoboda.org`, `azattyq.org`, `radiofarda.com` |
| Meduza | `meduza.io` |
| Google and Gmail | `google.com`, `gmail.com`, `gstatic.com`, `googleusercontent.com` |

## Make it your own

```sh
kefir add example.com
kefir remove youtube.com
```

Removing a domain keeps it excluded even if you add the preset again. Adding it
back restores it. Removing `youtube.com` does not remove the other YouTube domains
listed above; remove those separately if you want the whole group gone.

Removing a preset keeps sites you added yourself and sites supplied by another
active preset. Re-running `kefir preset add CODE` previews and saves the current
list; updates do not silently replace your saved presets.

These lists cover websites and supporting domains, not every connection made by
a native messaging app or voice call. Your VPN must already connect successfully.
