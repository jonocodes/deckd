# deckd

**[jonocodes.github.io/deckd](https://jonocodes.github.io/deckd/)** — homepage · **[live demo](https://jonocodes.github.io/deckd/demo/)**: pick an app, see its deck.

App-aware touch control surface for your desktop. A Stream Deck-like deck of buttons, sliders, scroll strips, and a manual control mode (a single combined trackpad + keyboard passthrough), rendered in any browser on any touchscreen device, driven by a local daemon that watches the focused application and swaps decks automatically.

## Uses

- Control your desktop from your phone, or tablet, or laptop
- Control multiple computers from one surface
- Control slides/presentations
- Get custom controls for each app you are using — including **websites**: play/pause and skip on YouTube, Netflix, Prime Video, Disney+ or Apple TV, or turn a site into an on-screen piano (see [Web-app decks](docs/GUIDE.md#web-app-decks); title-based, so best-effort today)
- Automatically switch display depending on which app is active
- Expose hotkeys for launching apps, or keyboard shortcuts
- Use phone as a mouse, scrollbar, and keyboard controller
- Voice typing from your phone to desktop


## Screenshots


### Home launcher

![home launcher](docs/screenshot-home.png)

### Portrait phone view

![home portrait](docs/screenshot-portrait.png)

### Firefox

![firefox mode](docs/screenshot-firefox.png)

### Trackpad/keyboard

![trackpad/keyboard](docs/screenshot-trackpad.png)

## Status

Pre-alpha, but usable day-to-day. Here's what deckd can do today and what's still planned.

**Working today**

- [x] **Automatic per-app decks** — focus a window on the desktop and the phone's browser flips to that app's buttons automatically.
- [x] **Web-app decks** — treat a website as an app. A deck can claim a site by matching the browser's window title (e.g. YouTube, Netflix, Prime Video, Disney+ and Apple TV media controls, Gmail's reply/archive), driving each site's own keyboard shortcuts. See [Web-app decks](docs/GUIDE.md#web-app-decks).
- [x] **Buttons** that fire keystrokes, shell commands, launch a terminal, call D-Bus methods (Linux), or run AppleScript (macOS).
- [x] **Buttons that follow the app** — on Linux a button can mirror the app's own toolbar: it lights up for the active tool and swaps to whichever tool the app has in that slot. The GIMP deck uses it for the whole toolbox: switch Paintbrush to Pencil in GIMP and the phone's button turns into Pencil. Read from the desktop's accessibility bus, so no plug-in needed ([ADR-0015](docs/adr/0015-app-state-from-accessibility.md)).
- [x] **Macros** — chain multiple actions in a single button press, with delays and optional continue-on-error.
- [x] **Button styling** — bundled icons (Lucide glyphs + Simple Icons brand logos) and per-button background colours, set in YAML. Optionally, a button or the app badge can use an installed app's own full-colour icon, read from the host's `.desktop` files on Linux or its `.app` bundles on macOS (opt-in). See [App icons](docs/GUIDE.md#app-icons-source-desktop).
- [x] **Scroll strip** — an always-on right-side jogstrip to scroll the focused window, with release momentum.
- [x] **Manual control mode** — the phone becomes a trackpad (move, tap, right-click, drag-lock) and a keyboard, so you can type into and point at the focused app for the things decks don't cover (URL bars, chat boxes, ad-hoc commands).
- [x] **App badge** — the focused app's name, icon, and accent color show in the bottom bar so you can tell at a glance what you're controlling.
- [x] **Chrome media indicator** — the media icon sprouts a pulsing green dot whenever a media player is playing (passive playback indicator), independent of the browser view.
- [x] **Now playing** — control any supported media player (Spotify, Firefox, VLC, etc.) from a dedicated chrome view, with album art, per-player transport controls (greyed out when a player says it can't do them, or view-only when it can't be controlled at all), a progress line for each track (kept through Firefox/YouTube forgetting the track length after a seek), and now-playing metadata. Tap a player (or, with just one, open the view) for a full-screen view with a position scrubber (a LIVE tag for live streams), ±10 s skips (hidden for live streams), the album / track number, the player's own volume (not for browser players), playback-speed chips (on players that allow it, like VLC and mpv), and a button that brings the player's window to the front on the desktop.
- [x] **Session lock awareness** (GNOME and macOS) — when the desktop session locks, the phone swaps to a "Screen locked" takeover and the daemon refuses presses / injection / trackpad / window raising (`--allow-while-locked` opts out); a plain screen blank keeps input live so a press wakes the machine.
- [x] **Missing-permission warnings** — when an OS permission deckd needs is missing (today: macOS Accessibility and Automation → System Events), the phone shows a banner naming what won't work and how to fix it, and clears it by itself once you grant the permission. A key press (or an `applescript:` button) the OS refuses toasts straight away.
- [x] **Running programs list** — tap a deck-grid icon in the bottom chrome to open a list of every open window on the host, labeled by the deck the window would match. Tap a row to raise (focus) that window and close the list. Enumeration and raise are GNOME-only today (via the focus extension); other backends show the list's "unsupported on this platform" empty state.
- [x] **VLC media widgets** — full VLC control surface with play/pause, seek, volume, album art. Configurable art sources (VLC embedded art + iTunes fallback).
- [x] **Live sensor widgets** — meter and stats widgets pushed to the client in real time (CPU %, memory %, swap %, root disk %), bound to daemon-side sensor sources.
- [x] **GUI deck editor** — build and edit decks from the browser without hand-editing YAML: a widget palette, a drag-to-reorder reflow canvas with span and overflow controls, a properties panel (labels, icons via a searchable picker, colours, actions, and which apps or sites a deck shows for), and new-deck creation (including a one-tap deck for the current website) — saved back to disk over the write API. In development, but usable today. See [Deck editor](docs/GUIDE.md#deck-editor).
- [x] **Live deck editing** — edit a deck file on the desktop (by hand or via the GUI editor) and every connected phone/tablet re-renders instantly; a bad edit shows an error in place instead of crashing.
- [x] **Per-device tuning** — a settings panel for scroll speed/direction, trackpad sensitivity, content and text size, bar sizes, and keep-screen-awake, all saved on the device.
- [x] **Addressable client views** — the deck, manual control, now playing, settings, editor, and running-windows views have their own URL paths for deep links and browser history.
- [x] **Keep screen awake** while the surface is in use.
- [x] **Install to home screen** (PWA) for a fullscreen, app-like surface.
- [x] **Password auth** — every client authenticates with a shared password (on by default; `--no-auth` disables it for local development). See [Client auth](docs/GUIDE.md#client-auth). The link itself is **not encrypted** on a plain LAN — use a Tailscale tailnet for that; see [Security model](docs/GUIDE.md#security-model).
- [x] **LAN scope control** — bind the daemon to a specific network interface (`--bind iface:wlan0`) or literal address; defaults to localhost-only for safety.
- [x] **Accessibility** — keyboard navigation, visible focus ring, screen-reader landmarks and live announcements, larger controls, high contrast, and reduced motion.
- [x] **Runs on Linux: GNOME (Wayland), KDE Plasma (Wayland), X11**
- [x] **Runs on MacOS (barely tested)**
- [x] **Nix flake** — `nix run` for a trial, plus NixOS and home-manager modules that install the daemon as a session service in one import and wire up the GNOME Shell extension or KWin script. See [Nix flake, NixOS, and home-manager](docs/GUIDE.md#nix-flake-nixos-and-home-manager).

**Planned**

- [ ] **Screensaver & suspend sync** — dim/lock the surface when the desktop sleeps.
- [ ] **Multiple simultaneous clients** with per-device decks and resolutions.
- [ ] **Soundboard** — trigger sound clips from the deck.
- [ ] **Multi-daemon chooser** — pair and pick between several desktops.
- [ ] **Reliable web-app detection** — a browser extension reporting the active tab's real URL, so sites match by domain/path instead of the current window-title heuristic ([#90](https://github.com/jonocodes/deckd/issues/90)).
- [ ] **Windows support**
- [ ] **Packing and deployment** — self-contained macOS DMG ([#165](https://github.com/jonocodes/deckd/issues/165)) and Linux AppImage + tarball ([#168](https://github.com/jonocodes/deckd/issues/168)), released as CalVer tags (`vYYYYMMDD.N`, [ADR-0013](docs/adr/0013-calver-versioning.md)) with `just release`

## Inspiration and Comparison

The original inspiration was the Stream Deck, and I like all these projects. I wanted something that could do more, have open ended controls, and work across platforms.


| Feature | [deckd](https://github.com/jonocodes/deckd/issues) | [Stream Deck](https://www.elgato.com/us/en/s/explore-stream-deck)* | [KDE Connect](https://kdeconnect.kde.org/) | [Apple Touch Bar](https://support.apple.com/guide/mac-help/use-the-touch-bar-mchlbfd5b039/mac) | [Remote Touchpad](https://github.com/Unrud/remote-touchpad) |
|---|---|---|---|---|---|
| Controller agnostic | ✅ | ❌ | ✅ | ❌ | ✅ |
| Cross platform | ✅ | ✅ | ✅ | ❌ | ✅ |
| Connection | Browser (WiFi) | USB | WiFi | Built-in | WiFi |
| Custom decks | ✅ | ✅ | ❌ | 🟡 | ❌ |
| Custom decks for web apps* | ✅ | ❌ | ❌| ❌ |❌ |
| Open source | ✅ | 🟡† | ✅ | ❌ | ✅ |
| Browser-based client | ✅ | ❌ | ❌ | ❌ | ✅ |
| Keyboard command triggering | ✅ | ✅ | 🟡 | 🟡 | ❌ |
| Global media control | ✅ | ✅ | ✅ | ✅ | ❌ |
| Mouse/touchpad control | ✅ | ❌ | ✅ | ❌ | ✅ |

\*Make decks for any website with keyboard controls. Examples: YouTube, Google Meet, Twitch

†[OpenDeck](https://github.com/nekename/OpenDeck#showcase), and [Boatswain](https://flathub.org/en/apps/com.feaneron.Boatswain) are open source; Elgato's SDK is not

## Architecture

```
                        ┌──────────┐
                        │  Phone / │
                        │  Tablet  │
                        │  Browser │
                        └────┬─────┘
                             │
                      WebSocket (ws://)
                             │
          ┌──────────────────┼───────────────────┐
          │             deckd daemon             │
          │            (aiohttp, asyncio)        │
          │                                      │
          │  ┌──────────┐  ┌──────────┐          │
          │  │   Deck   │  │  Action  │          │
          │  │  Loader  │  │ Dispatch │          │
          │  └──────────┘  └────┬─────┘          │
          │         │           │                │
          └─────────┼───────────┼────────────────┘
                    │           │
        decks/*.yaml    ┌─────┴─────┬──────────┐
                          │           │          │
                      uinput       shell     D-Bus
                     (evdev)     (subprocess)  gdbus
                          │                    │
              scroll + keys + pointer  ┌───────┴───────┐
                          │            │               │
                     /dev/uinput   GNOME Shell     (xdotool —
                                   Extension        any X11 DE)
                                  deckd-focus
                                   @local

                            ┌──────────────────┐
                            │  Focus watchers  │
                            └──────────────────┘
                              GNOME Shell ext.   (Wayland, GNOME)
                              KWin script        (Wayland, KDE Plasma)
                              xdotool           (any X11 session)
                              osascript          (macOS)
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the component breakdown and key flows.

## Getting started

**On a Mac, without a toolchain:** download the DMG from the [releases](https://github.com/jonocodes/deckd/releases) and follow [macOS app: install](docs/GUIDE.md#macos-app-bundle-experimental-165). The first launch needs **Open Anyway** in System Settings → Privacy & Security, because the app isn't notarized. deckd then asks for **Accessibility** and **Automation → System Events** (without them the trackpad, scrolling, and shortcut buttons do nothing). Grants carry over when you upgrade.

**From a checkout:** deckd needs Python 3.11+ and Node 22+ (CI and the flox environment use Node 24 LTS). CI tests the 3.11 floor and the 3.12 interpreter the Nix package ships. In brief:

```sh
uv venv --python 3.11
uv pip install -e ".[dev,uinput,dbus]"
cd client && npm install && cd ..
just build-client
just run-daemon        # serves the client at http://127.0.0.1:8865
```

Then open `http://127.0.0.1:8865` in any browser. (Running from a checkout
uses the dev port :8865; installed deckd — the packages, `nix run`, the
service modules — listens on :8765, so the two can run side by side.) The full install story —
per-platform setup (macOS, KDE Plasma Wayland, X11), phone/tablet pairing,
`/dev/uinput` permissions, and running deckd as a login service — is in the
[user & setup guide](docs/GUIDE.md#running-deckd).

### Nix

The flake at the repo root builds the daemon and the client, and ships
modules for both halves of a NixOS install. It needs flakes enabled
(`experimental-features = nix-command flakes`).

**Try it without installing anything.** `nix run` serves the bundled
client and decks on `http://127.0.0.1:8765`; auth is on, and the
password is generated at `~/.config/deckd/password`:

```sh
nix run github:jonocodes/deckd
nix run github:jonocodes/deckd -- --bind 0.0.0.0   # reachable from a phone
nix run . -- --bind 0.0.0.0                        # from a local checkout
```

**NixOS + home-manager.** Add the input, import the system module and
the home-manager module for your desktop, then rebuild:

```nix
# flake.nix (your own config)
inputs.deckd.url = "github:jonocodes/deckd";

# configuration.nix
imports = [ inputs.deckd.nixosModules.deckd ];
services.deckd = {
  enable = true;
  openFirewall = true;        # only needed when binding beyond localhost
  users = [ "jono" ];         # optional: add to the `input` group
};

# home.nix
imports = [ inputs.deckd.homeModules.deckd-gnome ];  # or homeModules.deckd-kde
services.deckd = {
  enable = true;
  bind = [ "0.0.0.0" ];       # default is localhost-only
};
```

```sh
sudo nixos-rebuild switch --flake .
```

Relogin after the first switch: the GNOME extension appears once the
Shell restarts; the KWin script is hot-started when Plasma is running.
`nix flake update deckd` moves your config to newer commits.

The home-manager module owns:

- `deckd` as a **user** service (`WantedBy=graphical-session.target`) —
  starts with your desktop session, restarts on failure;
- `~/.config/deckd/decks`, seeded once from the package; your edits
  are never overwritten (`seedDecks = false` opts out);
- `~/.config/deckd/password` (generated on first start) — point
  `passwordFile` at a secret to manage it yourself.

**Home-manager standalone** (no NixOS module, e.g. Nix on another
distro) uses the same import; the udev rule and `input` group for
`/dev/uinput` are then yours to install (see
[uinput permissions](docs/GUIDE.md#uinput-permissions)):

```nix
{
  imports = [ inputs.deckd.homeModules.deckd-gnome ];
  services.deckd.enable = true;
}
```

**Without flakes:** `nix profile install github:jonocodes/deckd` (or
`nix build github:jonocodes/deckd` and run `./result/bin/deckd`), then
start it yourself; the classic recipes (`just install-service`,
`just install-focus-extension` / `install-focus-kwin`) still work.

Options, caveats, and the full output list are in the
[setup guide](docs/GUIDE.md#nix-flake-nixos-and-home-manager).

## Upgrading from the `layout` era

The per-app control set is now called a **deck**, not a **layout** (issue #105).
The rename is a hard cutover — there are no aliases and no directory fallback —
so the daemon and client must be upgraded together, and an existing config
directory has to move:

```sh
mv layouts decks             # plus layouts.<platform> → decks.<platform> if present
```

The wire protocol (`LayoutMessage` → `DeckMessage`, `type: "layout"` →
`"deck"`), the demo pin (`?layout=<name>` → `?deck=<name>`,
`HelloMessage.layout` → `.deck`), HTTP endpoints (`/layouts` → `/decks`,
`/layout/<id>` → `/deck/<id>`), the `/diag` JSON keys (`layouts` → `decks`,
`layout_id` → `deck_id`), the `deckctl layout|layouts` subcommands, the
`--decks-dir` flag, the home-manager `decksDir` option, and the Prometheus
`deckd_layout_*` counters all moved with it. "Layout" now means only the
on-screen arrangement (grid/reflow) — see [CONTEXT.md](CONTEXT.md).

## Documentation

- **[User & setup guide](docs/GUIDE.md)** — install, per-platform setup, writing decks, the client features, and the development loop.
- **[Reference](docs/REFERENCE.md)** — every CLI flag, environment variable, and HTTP endpoint.
- **[Architecture](docs/ARCHITECTURE.md)** — how the daemon, client, and focus watchers fit together.
- **[Platform parity](docs/PLATFORM-PARITY.md)** — what's verified working on each OS.
- **[Testing](docs/TESTING.md)** — the test ladder and integration gaps.
- **[Agent onboarding](docs/ONBOARDING.md)** — repository map and read order for contributors and agents.
- **[Contributing](CONTRIBUTING.md)** — how to write comments and docs, what a PR should include, and naming the AI model if one was used.

## License

deckd is free software: you can redistribute it and/or modify it under
the terms of the **GNU General Public License** as published by the
Free Software Foundation, either version 3 of the License, or (at your
option) any later version. See [`LICENSE`](LICENSE) for the full text.
