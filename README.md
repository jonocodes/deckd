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
- [x] **Running programs list** — tap a deck-grid icon in the bottom chrome to open a list of every open window on the host, labeled by the deck the window would match. Tap a row to raise (focus) that window and close the list. Works on GNOME, KDE Plasma and macOS ([platform parity](docs/PLATFORM-PARITY.md)); X11 shows an "unsupported on this platform" empty state.
- [x] **VLC media widgets** — full VLC control surface with play/pause, seek, volume, album art. Configurable art sources (VLC embedded art + iTunes fallback).
- [x] **Live sensor widgets** — meter and stats widgets pushed to the client in real time (CPU %, memory %, swap %, root disk %), bound to daemon-side sensor sources.
- [x] **GUI deck editor** — build and edit decks from the browser without hand-editing YAML: a widget palette, a drag-to-reorder reflow canvas with span and overflow controls, a properties panel (labels, icons via a searchable picker, colours, actions with key-name autocomplete and a **Try it** button, and which apps or sites a deck shows for), and new-deck creation (including a one-tap deck for the current website, starting empty, from a template such as *Video player*, or as a copy of another deck) — saved back to disk over the write API. In development, but usable today. See [Deck editor](docs/GUIDE.md#deck-editor).
- [x] **Live deck editing** — edit a deck file on the desktop (by hand or via the GUI editor) and every connected phone/tablet re-renders instantly; a bad edit shows an error in place instead of crashing.
- [x] **Per-device tuning** — a settings panel for scroll speed/direction, trackpad sensitivity, content and text size, bar sizes, and keep-screen-awake, all saved on the device.
- [x] **Addressable client views** — the deck, manual control, now playing, settings, editor, and running-windows views have their own URL paths for deep links and browser history.
- [x] **Keep screen awake** while the surface is in use.
- [x] **Install to home screen** (PWA) for a fullscreen, app-like surface.
- [x] **Password auth** — every client authenticates with a shared password (on by default; `--no-auth` disables it for local development). See [The password](docs/GUIDE.md#the-password). Browser requests from other sites are refused either way; see [Cross-site requests](docs/GUIDE.md#cross-site-requests). The link itself is **not encrypted** on a plain LAN — use a Tailscale tailnet for that; see [Security model](docs/GUIDE.md#security-model).
- [x] **LAN scope control** — bind the daemon to a specific network interface (`--bind iface:wlan0`) or literal address; defaults to localhost-only for safety.
- [x] **Accessibility** — keyboard navigation, visible focus ring, screen-reader landmarks and live announcements, larger controls, high contrast, and reduced motion.
- [x] **Runs on Linux: GNOME (Wayland), KDE Plasma (Wayland), X11**
- [x] **Runs on MacOS (barely tested)**
- [x] **Nix flake** — `nix run` for a trial, plus NixOS and home-manager modules that install the daemon as a session service in one import and wire up the GNOME Shell extension or KWin script. See [Nix flake, NixOS, and home-manager](docs/GUIDE.md#nix-flake-nixos-and-home-manager).

**Planned**

- [ ] **Multiple simultaneous clients** with per-device decks and resolutions.
- [ ] **Soundboard** — trigger sound clips from the deck.
- [ ] **Multi-daemon chooser** — pair and pick between several desktops.
- [ ] **Reliable web-app detection** — a browser extension reporting the active tab's real URL, so sites match by domain/path instead of the current window-title heuristic ([#90](https://github.com/jonocodes/deckd/issues/90)).
- [ ] **Windows support**

**Known limitations**

- **Linux typing is limited to what the keyboard layout can type.** Keys and text follow the desktop's layout ([Keyboard layouts](docs/GUIDE.md#keyboard-layouts)), but a character it has no key for (emoji, or `é` on a US layout) is pasted by `text:` and dropped by manual control. macOS types any character.
- **Web-app decks are a heuristic** — matched on the browser's window title, never the URL ([details](docs/GUIDE.md#web-app-decks)).
- **Now playing is Linux-only.** macOS has no MPRIS; a native equivalent is [#56](https://github.com/jonocodes/deckd/issues/56).
- **X11 can't list or raise windows**, so the running programs list and `raise:` don't work there; KDE doesn't report screen lock yet. See [platform parity](docs/PLATFORM-PARITY.md).
- **No transport encryption of its own.** The password gates access but the link is plain HTTP/`ws://`; use a Tailscale tailnet or a TLS proxy ([security model](docs/GUIDE.md#security-model)).
- **macOS builds aren't notarized** (first launch needs **Open Anyway**) and are Apple Silicon only; the macOS port is lightly tested.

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

A Python daemon on the desktop watches the focused app (through a GNOME Shell extension, a KWin script, `xdotool`, or macOS System Events), loads YAML decks, and injects input; a React client in any browser renders the deck and talks to it over one WebSocket. The diagram and key flows are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Getting started

**On a Mac, without a toolchain:** download the DMG from the [releases](https://github.com/jonocodes/deckd/releases) and follow [macOS app: install](docs/GUIDE.md#macos-app-experimental). The first launch needs **Open Anyway** in System Settings → Privacy & Security, because the app isn't notarized. deckd then asks for **Accessibility** and **Automation → System Events** (without them the trackpad, scrolling, and shortcut buttons do nothing). Grants carry over when you upgrade.

**On Linux, without a toolchain:** an AppImage and a tarball (x86_64 and aarch64) are on the same [releases](https://github.com/jonocodes/deckd/releases) page; see [Linux AppImage](docs/GUIDE.md#linux-appimage-experimental).

**From a checkout:** deckd needs Python 3.11+ and Node 22+ (CI and the flox environment use Node 24 LTS). CI tests the 3.11 floor and the 3.12 interpreter the Nix package ships. In brief:

```sh
just setup             # Python deps from uv.lock, plus the client's npm deps
just build-client
just run-daemon        # serves the client at http://127.0.0.1:8865
```

Then open `http://127.0.0.1:8865` in any browser. (Running from a checkout
uses the dev port :8865; installed deckd — the packages, `nix run`, the
service modules — listens on :8765, so the two can run side by side.) The full install story —
per-platform setup (macOS, KDE Plasma Wayland, X11), phone/tablet pairing,
`/dev/uinput` permissions, and running deckd as a login service — is in the
[user & setup guide](docs/GUIDE.md#install-and-run).

**With Nix** (flakes enabled), try it without installing anything — it serves on `http://127.0.0.1:8765`, with the password generated at `~/.config/deckd/password`:

```sh
nix run github:jonocodes/deckd
nix run github:jonocodes/deckd -- --bind 0.0.0.0   # reachable from a phone
```

NixOS and home-manager modules install it as a session service; see [Nix flake, NixOS, and home-manager](docs/GUIDE.md#nix-flake-nixos-and-home-manager).

## Documentation

This README is the index; each topic has one owning doc.

- **[User & setup guide](docs/GUIDE.md)** — install on each platform (packages, Nix, checkout), the security model, writing decks, using the client, troubleshooting.
- **[Reference](docs/REFERENCE.md)** — environment variables, diagnostic endpoints, debug workflow.
- **[Platform parity](docs/PLATFORM-PARITY.md)** — what works on each OS, what's been verified on hardware, and platform quirks (including macOS permissions).
- **[Architecture](docs/ARCHITECTURE.md)** — how the daemon, client, and focus watchers fit together.
- **[Contributor onboarding](docs/ONBOARDING.md)** — repository map, read order, dev loop, worktrees, verification ladder.
- **[Testing](docs/TESTING.md)** — test strategy and tiers, and the desktop-integration gap.
- **[Releasing](docs/RELEASING.md)** — versioning, cutting a release, building and signing the packages (maintainers).
- **[Glossary](CONTEXT.md)** — the project's domain language.
- **[Decision records](docs/adr/README.md)** — why things are the way they are.
- **[Research notes](docs/research/)** — background research behind specific features.
- **[Archive](docs/ARCHIVE.md)** — retired design docs, kept as git tags.
- **[Contributing](CONTRIBUTING.md)** — how to write comments and docs, what a PR should include, and naming the AI model if one was used.
- **[Agent workflow](docs/agents/)** — issue tracker, triage labels, and domain-doc conventions for coding agents.

## License

deckd is free software: you can redistribute it and/or modify it under
the terms of the **GNU General Public License** as published by the
Free Software Foundation, either version 3 of the License, or (at your
option) any later version. See [`LICENSE`](LICENSE) for the full text.
