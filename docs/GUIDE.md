# deckd — user & setup guide

Everything beyond the [README](../README.md) showcase: installing and running the
daemon, per-platform setup, writing decks, the client features, and the
development loop. For the exact CLI flags, environment variables, and HTTP
endpoints see [REFERENCE.md](REFERENCE.md); for the system architecture see
[ARCHITECTURE.md](ARCHITECTURE.md); for what works on which OS see
[PLATFORM-PARITY.md](PLATFORM-PARITY.md).

## Contents

- [Repository layout](#repository-layout)
- [Web-app decks](#web-app-decks)
- [Running deckd](#running-deckd) — install, macOS ([app + permissions](#macos-app-bundle-experimental-165)), KDE Plasma Wayland, phone/tablet testing
- [Design tooling](#design-tooling-no-daemon-required), [hosted demo](#hosted-demo-github-pages), [PWA install](#pwa-install-over-https-tailscale)
- Client features — [chrome](#client-chrome), [manual control](#manual-control-mode), [deck editor](#deck-editor), [app badge](#chrome-app-badge), [app icons](#app-icons-source-desktop), [tuning](#client-tuning), [accessibility](#accessibility)
- [uinput permissions](#uinput-permissions), [live reload](#live-reload), [focus watcher](#focus-watcher), [dev UX](#dev-ux-auto-ignore--deck-override), [smoke test](#smoke-test), [CLI](#cli)
- [Running in production](#running-in-production)
- [Security model](#security-model) — what the password gates, what isn't encrypted, where to expose the daemon
- [Configuration](#configuration) — decks, actions, auth, bind scope, overlays, buttons that follow the app, live widgets
- [Under the hood](#under-the-hood), [why a venv](#why-a-venv-not-a-nix-shell)
- Media surfaces — [VLC media widgets](#vlc-media-widgets), [now playing](#now-playing), [running programs list](#running-programs-list-stage-2-of-the-switcher-design)

## Repository layout

```
daemon/deckd/      Python daemon: aiohttp server, WebSocket, deck loader, action dispatch
client/            Vite + React + TS web client (the dumb renderer)
decks/             Per-app YAML decks (default.yaml + one per app)
scripts/smoke.py   End-to-end test that boots the daemon over WS, clicks every button
```

## Web-app decks

A deck normally claims a desktop app by putting its `app_id`/`wm_class` in the
`match:` list. A deck can also claim a **website** with a `title:` token — a
case-insensitive glob matched against the focused browser's *window title*
(any whitespace, including the non-breaking spaces some sites put in their
titles, matches a plain space):

```yaml
match:
  - "title:*- YouTube*"   # any tab whose title ends in "- YouTube"
```

When the focused app is a browser, a `title:` match outranks a generic
browser deck (so `youtube.yaml` wins over `firefox.yaml`), and falls back to
the browser deck when no site matches. The buttons are ordinary actions —
the shipped `decks/youtube.yaml`, `decks/netflix.yaml`, `decks/prime-video.yaml`,
`decks/disney-plus.yaml`, `decks/apple-tv.yaml`, `decks/google-meet.yaml`
and `decks/gmail.yaml` drive each site's own keyboard shortcuts (`key: k`,
`key: s`, …), so no special capability is needed beyond a deck file. (Gmail
ships with its shortcuts off: turn on Settings → General → "Keyboard
shortcuts on".)

The same idea also turns a site into an **on-screen musical keyboard**:
`decks/musicca.yaml` matches `title:*Musicca*` and fires the letter/number
keys that [Musicca](https://www.musicca.com/piano)'s keyboard instruments listen
for (top letter row = white keys, number row = black keys). Because Musicca's
piano and synthesizer share one mapping, a single deck plays both — and any
other site using the same mapping, once you add its title to `match:`. It's just
keystrokes (no MIDI/velocity). See [#96](https://github.com/jonocodes/deckd/issues/96)
for range/sustain/UI follow-ups.

**This is a heuristic.** Desktop focus backends can only see the browser's
window title, never the active tab's URL, so:

- a site is only matchable if its name appears in the `<title>`;
- sub-pages of the same site can't be told apart (both share a title suffix);
- the match breaks silently if a site changes how it formats its title;
- when several site decks match one title, the first by filename wins — so a
  YouTube trailer titled "… | Disney+ - YouTube" gets the Disney+ deck
  (harmless in practice: YouTube's player takes the same Space/F/M/arrow keys).

Reliable URL/domain matching is planned via a browser extension
([#90](https://github.com/jonocodes/deckd/issues/90)).


## Running deckd

You need Python 3.11+ and Node 22+ (CI and the flox environment use Node 24 LTS). Dependencies are managed with `[uv](https://docs.astral.sh/uv/)`:

```sh
# 1. Install uv (one-time)
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"

# 2. Create the venv and install deps
uv venv --python 3.11
uv pip install -e ".[dev,uinput,dbus]"   # aarch64: source-builds python-evdev — see note below

# 3. Install JS client deps (once)
cd client && npm install && cd ..

# 4. Build the client so the daemon can serve it
just build-client

# 5. Run the daemon (serves the built client at http://127.0.0.1:8865)
just run-daemon
```

Open `http://127.0.0.1:8765` in any browser. You should see the active deck's buttons filling the main area, an always-on jogstrip pinned to the right edge, and a chrome bottom strip with the app name, a connection status dot, a `manual control` button, and a `settings` button. Drag or flick vertically on the right-side jogstrip to emit `REL_WHEEL_HI_RES` deltas through uinput (log-only when uinput is unavailable). Tap the `manual control` button to swap the button grid for a combined trackpad + IME surface — see the [Manual control mode](#manual-control-mode) section.

> **aarch64 Linux (e.g. Asahi):** `evdev-binary` publishes x86_64 wheels only, so it can't cover aarch64. Instead `just setup-linux` source-builds `python-evdev` via `scripts/install_evdev_source.sh` (the `uinput` extra also declares plain `evdev` on non-x86_64 via a `platform_machine` marker). The source build needs a C compiler and kernel headers — the flox dev env pins `gcc` for exactly this (Nix hides the headers from evdev's `build_ecodes`, so the script locates them via the compiler and passes them explicitly). With that plus `/dev/uinput` write access (see [uinput permissions](#uinput-permissions)), scroll/key/trackpad injection works natively on aarch64, **including KDE Plasma Wayland** — keys are injected at the kernel evdev layer, so the compositor routes them to the focused window. If the build is skipped the sink degrades gracefully to log-only.



### macOS

The daemon runs on macOS via `daemon/deckd/platform_macos.py` — focus + key injection work out of the box, and the jogstrip + trackpad need `pyobjc-framework-Quartz` (pulled in via the `[macos]` extra). The GNOME Shell focus extension is Linux-only. The `[dbus]` extra (`dbus-fast`) is Linux-only and deliberately skipped on macOS — there's no session bus and the default deck's D-Bus/MPRIS targets don't exist, so the daemon wires a null bus factory and serves without the `dbus:` action primitive or MPRIS now-playing (issue #27).

Setup (no `uv`/uinput bits):

```sh
just setup            # auto-picks setup-macos on Mac, setup-linux elsewhere
just build-client
just dev-daemon       # listens on http://127.0.0.1:8865, auto-restarts on Python edits
```

`just dev-daemon` wraps the daemon in the `deckd-dev` supervisor so Python edits hot-reload (YAML hot-reloads either way). For a one-shot `deckd` invocation use `just run-daemon`. Running multiple `git worktree`s side-by-side? Run `just worktree-adopt` once inside each new checkout — it assigns non-colliding ports, wires the toolchain to the primary checkout's env, and installs dependencies (see [docs/ONBOARDING.md](ONBOARDING.md#worktrees-git-worktree)).

To force a specific platform's setup (e.g. on a CI box): `just setup-linux` or `just setup-macos`.

First time you focus a non-default window, **System Events** will pop a TCC prompt asking you to allow the controlling terminal/iTerm/whatever wraps Python. Accept it once and the focus watcher runs forever after. The focus backend uses the process name as `app_id`, so decks match by process name — `firefox`, `Terminal`, `kitty`, `code` etc. work as-is. The GNOME-specific per-app YAMLs (`org.gnome.Console`, `foot`, `konsole`…) won't match on macOS unless you rename them to the Mac process name.

What works / doesn't on macOS:


| capability                         | macOS                                                                                   |
| ---------------------------------- | --------------------------------------------------------------------------------------- |
| focus detection                    | yes (osascript + System Events)                                                         |
| running-window enumeration         | yes (Quartz `CGWindowList`, front-to-back order) — app names only, see TCC below; system agents (the Accessibility-access prompt, notification and login UI, Control Center) are left out |
| running-window raise              | yes (AppKit activation + Accessibility `AXRaise`)                                       |
| `raise:` action                    | yes (AppKit app activation by name / bundle id / executable — no Accessibility needed)   |
| running-window row → deck match  | yes (identity matching is case-insensitive, so `CGWindowList`'s `Firefox` matches the `firefox` token — #140) |
| `key:` action (printable + combos) | yes (osascript `keystroke`)                                                             |
| `key:` action (non-printable)      | partial (HID-code map covers the common ones — arrows, esc, tab, enter, F-keys)         |
| `shell:` / `terminal:` actions     | yes                                                                                     |
| `dbus:` action                     | no (macOS D-Bus exists but GNOME services don't)                                        |
| `applescript:` action              | yes (osascript; the macOS counterpart to `dbus:`)                                       |
| MPRIS media browser + chrome media icon | no (MPRIS is session-bus D-Bus; `/mpris/players` reports `available: false`) — [#56](https://github.com/jonocodes/deckd/issues/56) tracks a MediaRemote equivalent |
| `media` widget (VLC HTTP backend)  | untested (plain HTTP to VLC's web interface — nothing platform-specific in the path)     |
| trackpad pointer + clicks + drag   | yes (PyObjC Quartz `CGEventCreateMouseEvent`)                                           |
| jogstrip scroll                    | yes (PyObjC Quartz `CGEventCreateScrollWheelEvent` — pulled in via the `[macos]` extra) |

Machine-verified on hardware 2026-08-06 (macOS 15.6.1, Apple Silicon) by driving the running daemon over its own WebSocket API: focus, enumeration, raise, and pointer deltas. Scroll, clicks, and key injection are implemented but **nobody has watched an injected event land in an app** — see the evidence table in [PLATFORM-PARITY.md](PLATFORM-PARITY.md#verification-status) for what's actually been observed versus what merely compiles.

**TCC permissions are per-process-tree, and that bites.** macOS attributes a grant to the *responsible* process — the terminal (or launchd agent) that started the daemon — not to `python` itself. Consequences worth knowing before you debug the wrong layer:

- **Accessibility** gates Quartz `CGEventPost` *and* the `AXRaise` half of raise. Without it, pointer/click/drag/scroll are **silently dropped** (no per-event error; the daemon only logs one `Accessibility is not granted …` warning at startup) and `raise_window` fails with `kAXErrorAPIDisabled` (-25211) after the app has already been activated — so the app comes forward but the specific window doesn't rise. The daemon re-checks this every few seconds and shows a banner on the client while it's missing (see [Feedback and recovery](#feedback-and-recovery)).
- **System Events** (the focus + `keystroke` path) is a *separate* grant, which is why focus detection and key injection can work fine while every Quartz path is dead.
- Run the daemon from a *different* terminal (or under an editor/agent harness) and you inherit that tree's grants, not the ones you clicked through earlier.
- **Screen Recording** gates `kCGWindowName`. Without it every enumerated window's `title` is `None`, so the running-windows list is labelled by app name alone. deckd works either way — the label falls back — but title-based deck matching (`title:` tokens) can't see enumerated windows.

When the deck doesn't switch as expected, run `python scripts/check_focus_macos.py` for a one-shot diagnostic: it prints what `osascript` reports for the frontmost app, whether the auto-ignore rule would hold, and which deck `resolve_deck` would pick. Saves reading the daemon log for the common cases (TCC denied, stale daemon, wrong app_id).

### KDE Plasma Wayland

Two KDE-specific pieces on top of the base setup: a **KWin script** for focus-based deck switching, and `/dev/uinput` **access** so button/scroll/trackpad injection actually reaches apps. This walkthrough is distro-neutral; Nix/flox users get the extra CLI tools automatically (see the [Tooling note](#kde-plasma-wayland-sessions) under the focus watcher) and can skip the package-install hints.

**0. Check the KDE CLI tools are present.** These ship with a standard Plasma 6 desktop; run this to spot any gaps:

```sh
for t in kpackagetool6 kwriteconfig6 qdbus gdbus; do command -v "$t" >/dev/null || echo "missing: $t"; done
```

If something is missing, install it from your distro: `kpackagetool6`/`kwriteconfig6` come with **KDE Frameworks 6** (KPackage / KConfig tools), `qdbus` with **Qt 6 tools**, and `gdbus` with **glib** (Debian/Ubuntu `libglib2.0-bin`, Fedora `glib2`, Arch `glib2`). The daemon shells out to `gdbus` on every focus poll, so it's not optional.

**1. Install deps and build the client.**

```sh
just setup          # venv + Python/JS deps incl. the uinput sink (auto-picks setup-linux)
just build-client
```

On **x86_64** the `uinput` extra installs the prebuilt `evdev-binary` wheel. On **aarch64** (e.g. Asahi) there is no such wheel, so `just setup-linux` source-builds `python-evdev` instead — that needs a C compiler and kernel headers:

```sh
# Debian/Ubuntu
sudo apt install build-essential linux-libc-dev
# Fedora
sudo dnf install gcc kernel-headers
# Arch
sudo pacman -S base-devel linux-api-headers
```

**2. Grant** `/dev/uinput` **write access.** Without it, keys/scroll/trackpad are silently no-ops (the daemon logs `platform sink unavailable` at startup). Follow [uinput permissions](#uinput-permissions) — the udev rule plus adding yourself to the `input` group, then log out and back in. `just check-uinput` confirms it.

**3. Run the daemon**, then install the focus KWin script:

```sh
just run-daemon                 # owns org.deckd.Focus; serves the client at :8865
just install-focus-kwin         # installs + enables + hot-starts the KWin focus script
```

Order matters slightly: the script pushes focus to the *running* daemon, so start the daemon first (or just re-run `install-focus-kwin` afterwards — see [Cold-start ordering](#kde-plasma-wayland-sessions)). Details and verification are in [KDE Plasma Wayland sessions](#kde-plasma-wayland-sessions) under the focus watcher.

**4. Verify.** Open `http://127.0.0.1:8865`, focus different apps and watch the deck follow (`just watch-focus`), and press a browser button — it should fire the keystroke in the focused window. If buttons do nothing, it's almost always step 2 (`just check-uinput`).

### Phone/tablet testing

The phone must load the web client from a daemon address it can reach. Build the client, run the daemon on all interfaces, then open the desktop's LAN IP from the phone:

```sh
just build-client
just run-daemon-lan

# In another terminal, find the desktop IP:
hostname -I
```

Open `http://<desktop-lan-ip>:8865` on the phone, for example `http://192.168.30.117:8865` (an installed deckd uses `:8765` instead). The client connects its WebSocket back to the same host automatically, so no separate `VITE_DECKD_WS` setting is needed for this built-client path.

### Design tooling (no daemon required)

The client can be viewed and design-iterated without a running daemon:

- **Demo mode** — append `?demo=<name>` to the client URL (`firefox`, `default`, or `showcase`) to render a fixture deck with the WebSocket disabled. The `showcase` fixture exercises every icon path (Lucide glyphs, Simple Icons brand logos, per-button colour, a no-icon button, and the unknown-icon placeholder). Dev-only; adds no cost when the param is absent. (For forcing a *real* daemon deck with a live backend, use the per-client `?deck=<name>` pin — see [Deck override](#dev-ux-auto-ignore--deck-override).)
- **Responsive gallery** — `cd client && npm run dev`, then open `/gallery.html`. Renders the real client in phone / large-phone / 7" / 10"-tablet iframes at once, with deck, orientation, and **key hints** selectors — for checking how a deck reads across screen sizes (the key-hints toggle drives each frame's `?showKeyHints=1`). Dev-only entry, not in the production build.
- **Screenshot page** — `cd client && npm run dev`, then open `/screenshots.html`. Renders curated demo views inside phone-framed iframes, one per configured shot — the source of truth for `just screenshots`. Curate the list by editing the `SHOTS` array in `client/src/Screenshots.tsx`.
- **Layout explainer** — `cd client && npm run dev`, then open `/help`. The user-facing help page (also mounted standalone as `/help.html`, and from Settings via the **How layout and sizing work** link). It imports the real `client/src/reflow.ts`, so its diagrams cannot disagree with the app; a design mockup with chrome modelling and every settled-fork toggle lives at `docs/mockups/reflow-adr0011.html`.
- **Ladle** (component workbench) — `cd client && npm run ladle`. Browse `ButtonGrid` / `Icon` / `JogStrip` stories in isolation with width/theme controls, plus `Surface → Device sizes` stories that render the grid in fixed phone/tablet frames (size + orientation) for a quick per-component resolution check. Stories live in `src/*.stories.tsx` (Storybook-compatible CSF).
- **Lint** — `cd client && npm run lint` (ESLint flat config; `npm run build` still runs `tsc --noEmit`).



### Hosted demo (GitHub Pages)

Every push to `main` builds the homepage, the client and Ladle and publishes them to GitHub Pages, so the previews above can be browsed with no daemon and no local checkout. `scripts/build_pages.sh` assembles the site, and `just pages` builds and serves the same thing locally on :5290.

- **Homepage** — [jonocodes.github.io/deckd/](https://jonocodes.github.io/deckd/). Source in `site/`; its phones embed the client's showcase demo decks (`?demo=home`, `gmail`, `meet`, `media`, …). `media-player` seeds a single player, so it opens straight into the full-screen player shown next to the `media` list.
- **Live demo** — [jonocodes.github.io/deckd/demo/](https://jonocodes.github.io/deckd/demo/). Pick an app on a pretend desktop and the client (below) switches to its deck. Source in `site/demo/`.
- **Demo client** — `demo/client/` is the real client running on pretend data. It's there only for the homepage and the demo page to embed (`demo/client/?demo=gmail`, …), so nothing links to it; a visit without `?demo=` (or `?playground`) forwards to the demo page (`VITE_DEMO_PAGE`, set by `scripts/build_pages.sh`). A daemon-served client never redirects. Deep links to a view (`demo/client/trackpad?demo=firefox`) work because the site's `404.html` is the client.
- **Responsive gallery** — [jonocodes.github.io/deckd/demo/client/gallery.html](https://jonocodes.github.io/deckd/demo/client/gallery.html).
- **Layout help** — [jonocodes.github.io/deckd/demo/client/help.html](https://jonocodes.github.io/deckd/demo/client/help.html). The standalone build of the in-app explainer (below); no daemon, no icons.
- **Ladle stories** — [jonocodes.github.io/deckd/ladle/](https://jonocodes.github.io/deckd/ladle/).

Source: `.github/workflows/deploy-pages.yml`. The client builds with `VITE_BASE_PATH=/deckd/demo/client/` and Ladle with `--base /deckd/ladle/` so the Project-Pages sub-paths resolve; local dev keeps base `/`. `just build-pages` assembles the same tree into `_site/deckd/`; `just pages` builds and serves it (`PAGES_HOST=0.0.0.0 just pages` to reach it from another device, e.g. over Tailscale).

### PWA install over HTTPS (Tailscale)

"Add to Home Screen" on Android Chrome / Edge only prompts over a **secure context** (`localhost` or HTTPS). Plain `http://<lan-ip>:8765` from a phone doesn't qualify, so the install banner never shows. iOS Safari is looser and accepts HTTP LAN, so it's Chrome/Edge that need help.

If both devices are on a [Tailscale](https://tailscale.com/) tailnet, deckd has a `just dev-client-tailscale` recipe that:

1. Uses `tailscale cert` to provision (or reuse) a Let's-Encrypt cert for your tailnet hostname.
2. Runs Vite's dev server on `:5173` with HTTPS backed by that cert.
3. Configures Vite to proxy `/ws` and `/health` to the local dev daemon on `:8865`, so the whole app is same-origin — no extra `VITE_DECKD_WS` config, HMR still works, PWA install still eligible.

```sh
# One-time: enable HTTPS certs for your tailnet
# https://login.tailscale.com/admin/dns  →  "Enable HTTPS"

# Terminal 1 — daemon on localhost (the recipe expects it at 127.0.0.1:8865):
just dev-daemon

# Terminal 2 — Vite HTTPS backed by tailscale cert:
just dev-client-tailscale
```

On first run the recipe writes `<host>.crt` / `<host>.key` under `client/.tls/` (gitignored). Then it prints the URL. Open `https://<hostname>.<tailnet>.ts.net:5173/` on the phone — Chrome's install banner should appear, tap "Add to Home Screen", and deckd installs fullscreen.

Cert files last ~3 months (Let's Encrypt); delete `client/.tls/*` and rerun the recipe to renew.

**What Tailscale is (and isn't) doing.** This flow uses Tailscale for three lightweight things, and nothing else:

1. **DNS.** `<host>.<tailnet>.ts.net` resolves to the desktop's tailnet IP.
2. **Routing.** The phone (on the tailnet) can reach that IP.
3. **The cert.** `tailscale cert` mints a Let's Encrypt cert for the hostname and drops the `.crt` / `.key` files where Vite reads them.

Tailscale is **not** running an application proxy — `tailscale serve status` will show nothing when this is set up, and that's correct. Vite binds `0.0.0.0:5173` directly with HTTPS, terminates TLS with the cert itself, and proxies `/ws` internally to the daemon at `127.0.0.1:8865`. The phone's connection lands on Vite; the daemon only ever sees localhost traffic.

That's why the URL you see in devtools is `wss://<host>.<tailnet>.ts.net:5173/ws` (Vite's port), not `:8865` (daemon's port).

**Troubleshooting — page loads but `wss://…:5173/ws` won't connect and no password prompt appears.** This is almost always the daemon being down, not a cert problem: the page loads over HTTPS (so the cert is fine, and `wss://` reuses it), but Vite's `/ws` proxy has no upstream to forward to, so the socket is dropped mid-handshake. Because the auth exchange never completes, the client never receives the `unauthorized` frame and the password gate never renders — it just loops on reconnect. Check `curl -s http://127.0.0.1:8865/health`; if it fails, (re)start the daemon. Note the password lives in per-origin `localStorage`, so entering it once at `localhost:5173` does **not** carry over to the `<host>.ts.net:5173` origin — enter it again there. If the daemon itself won't start, it now fails fast with `cannot bind 127.0.0.1:8865 — another process is already listening there` (usually a stale `deckd`); clear it with `pkill -f bin/deckd` and relaunch.

**Contrast:** `tailscale serve` **(persistent URL, no dev server).** If you want an installable PWA at `https://<host>.<tailnet>.ts.net/` (no port, works without any process running on the desktop besides the daemon), that's a different setup — `just build-client` + `just run-daemon` + `tailscale serve --bg 8865`. Tailscale proxies `:443 → 127.0.0.1:8865`, the daemon serves the built `client/dist/`. You lose HMR but gain a URL that survives closing your dev terminals. Not covered by any `just` recipe yet — file an issue if you want one.

### Client chrome

Every deck renders inside a persistent **chrome** shell that the daemon does not know about:

- **Bottom strip** (always visible): the current app badge (from `DeckMessage.app` — optionally a branded icon + `display_name` + `theme` colour from the deck's YAML, see [Chrome app badge](#chrome-app-badge)), a connection dot (live / reconnecting / disconnected) whose text label collapses to just the dot when the strip is too narrow for it (portrait phones) and returns on rotation to a wider viewport, a `manual control` button that swaps the main area for the combined trackpad + IME surface (see [Manual control mode](#manual-control-mode)), a `now playing` button (when enabled — see [Now playing](#now-playing); ADR-0008 records the chrome-view carve-out that lets the client pin a specific deck) that asks the daemon for the global now-playing view, a `fullscreen` button that toggles the browser's fullscreen mode, and a `settings` button (see [Client tuning](#client-tuning)). To keep the strip uncluttered on narrow screens, the daemon-driven buttons appear only when they're actionable: `manual control`, `now playing`, and `running programs` all require a live connection, so they're hidden while disconnected (leaving the badge, status, `fullscreen`, and `settings`); `now playing` additionally appears only when a media session is present (playing or paused), staying out of the way when there's nothing to control. (`fullscreen` and `settings` are client-side, so they stay put regardless of connection.) The deck editor is reached from the `settings` view rather than the strip (see [Deck editor](#deck-editor)).
- **Right-side jogstrip** (always visible): a full-height scroll strip that works the same as the in-grid `jogstrip` widget. A deck can suppress it with `jogstrip: false` at the YAML top level — the daemon forwards this as `jogstrip_enabled` on every `DeckMessage`.

Widgets in a deck's `widgets:` list are an **ordered list** that reflows against the viewport width (ADR-0010). There are no grid coordinates. The client packs widgets left-to-right and wraps down, computing the column count from the available width against a client-side cell-size band. A widget may carry a `size: [w, h]` span (default `[1, 1]`) for non-uniform cells; the list order is the only positional input. Portrait just fits fewer columns — no transpose, no orientation conventions.

### Feedback and recovery

Every non-happy state explains itself in plain language rather than leaving a stale or dead surface:

- **Reconnecting / disconnected** — when the socket drops, an overlay sits over the last-rendered deck naming the attempt count and the last error (e.g. *Attempt 3 — daemon not reachable*). While the client is retrying it offers **Cancel** to pause the auto-retry loop; once paused (or when the socket is closed) it offers **Retry** to reconnect immediately. The bottom-strip connection dot keeps showing live / reconnecting / disconnected alongside it.
- **Screen locked / asleep** — the full-surface lock takeover names the cause (*Screensaver or lock screen active on ‹host›*) and states that input is held until you unlock. The soft "asleep" banner shown for a blank that hasn't locked says *suspend or display blank*, and a press wakes the machine.
- **Deck errors** — a deck that fails to load (bad YAML or a schema violation) replaces the grid with the pydantic detail plus a plain-language line naming the deck and the offending widget (`Couldn't load the "firefox" deck. Widget "back" is invalid.`) and a **Return to focused app** button that clears a pinned chrome view. A chrome view that no longer resolves shows *That view isn't available on this daemon.* with the same button.
- **Missing permissions** — when the daemon knows input will fail silently because an OS permission is missing (today: macOS Accessibility or Automation → System Events not granted), a banner above the grid names the problem, what won't work (*trackpad & clicks, scrolling, key presses, raising windows from the list, switching decks with the app in front*), and the exact fix, including the app to grant and the System Settings path. Pressing a key button the OS refuses also shows a toast at once (*Key press blocked: deckd.app needs Accessibility permission.*). It clears by itself a few seconds after you grant the permission, with no reconnect needed. **Dismiss** hides it for the rest of this page session. `deckctl diag` shows the same list under `health`.
- **Media errors** — a media command the daemon couldn't deliver (player gone, method rejected, or no reply within 2 s — a hung or stopped player) surfaces a non-blocking toast naming the player (`VLC media player — player disappeared`) with **Retry** (re-sends the last command for that player) and **Dismiss**.

Each of these is announced through the client's `aria-live` region, and every animation is suppressed under `prefers-reduced-motion: reduce` or the in-app *Reduce motion* setting.

### Manual control mode

Tap the `manual control` button in the bottom chrome and the deck area is replaced by a single combined surface: a **trackpad** for cursor movement and a **keyboard passthrough** for typing into the currently-focused desktop app, both live at the same time. No mode switching. The trackpad handles pointing and clicking, and a small **strip at the top** of the surface hosts the few keys mobile IMEs can't produce (Esc, Tab, arrows) plus a keyboard-icon toggle that raises the phone's soft keyboard when you want to type. When the IME is open you can still drag on the trackpad area to move the cursor — the two coexist.

Manual control covers the long tail decks don't: URL bars, chat boxes, ad-hoc commands, plus anywhere you'd normally reach for a trackpad. Known per-app shortcuts stay in decks as buttons.

**Trackpad gestures** (client-side; daemon receives `pad` / `pad_tap` / `pad_drag` events and maps them to `REL_X` / `REL_Y` + `BTN_LEFT` / `BTN_RIGHT` on the same uinput device that handles keys and scroll):


| Gesture                                                      | Action                                                            |
| ------------------------------------------------------------ | ----------------------------------------------------------------- |
| One-finger drag                                              | Move the desktop cursor (relative motion, like a laptop trackpad) |
| Quick tap (< 250ms, < 10px)                                  | Left click                                                        |
| Two-finger tap (both down, both up together)                 | Right click                                                       |
| Tap-and-a-half (tap, then touch again within 400ms and drag) | Left button held during the drag; release on finger lift          |


The helper strip is a 4×2 keypad — the four arrows on the top row, and `esc` / `tab` / a sticky `ctrl` / the IME toggle on the bottom — with every key at the 44px touch minimum. The right-side jogstrip stays available for scrolling while you're pointing. Tap `ctrl` to arm it (it highlights); the next key or typed character is then sent as a `ctrl+…` combo and the modifier clears — tap it again to cancel.

**Keyboard passthrough** is opt-in: the IME is closed when you enter manual control. Tap the keyboard-icon button on the strip to raise the phone's soft keyboard; tap it again to dismiss. While the IME is open, the hidden input behind the trackpad captures glyphs and forwards them to the daemon via the `type` / `key` wire messages — the same path deck `key` actions use. The trackpad surface still captures pointer events; you can type and move the cursor in the same session without switching modes.

- **The IME does the typing.** Letters, symbols, autocorrect, swipe-typing — the client diffs the hidden field's contents on every input event and sends the delta (`type` message), so whatever the IME commits is what the desktop gets. Enter and Backspace travel as named `key` messages instead (Android: via `beforeinput` inputType inspection; iOS / physical keyboards: via `keydown`).
- **Minimal strip.** Mobile keyboards have no Esc / Tab / arrow keys, so the strip at the top of the surface sends those as named combos. There are deliberately no sticky Ctrl/Alt modifiers — combos belong in decks.
- **ASCII only, US layout.** Injected text is translated to evdev keycodes char-by-char; capitals and shifted symbols get an implicit Shift per the **US keyboard layout**. The desktop's own layout reinterprets keycodes, so exact fidelity requires the desktop to use US layout. Anything outside printable ASCII (accented characters, CJK, emoji) is logged and dropped.
- **Focus guard.** Injected keystrokes land on whatever window has desktop focus. If that's the deckd client itself (you opened the client on the same machine as the daemon), the daemon drops `type` / `key` messages rather than feed the client's own input back into itself.
- **Physical keyboards.** A Bluetooth keyboard paired to the phone works through the `keydown` path with no extra setup.

> ⚠️ **Security.** The keyboard passthrough is a remote text-injection primitive — with a terminal focused it is arbitrary command execution. Every client authenticates with a shared password (see [Client auth](#client-auth)) unless the daemon is started with `--no-auth`. The password is a single shared secret over a plaintext WebSocket, not per-user auth or transport encryption — still expose the daemon (`--bind 0.0.0.0`) only on a network you trust, ideally a Tailscale tailnet, and put TLS in front of it if the link isn't already private. See [Security model](#security-model). (Auth is enforced from the `hello` message, so it holds up behind a proxy — a TLS terminator or the Vite dev proxy — without any `X-Forwarded-For` trust.)



### Deck editor

Open **settings** and tap the prominent **Edit deck** button at the top to build and edit decks in the browser — no hand-editing YAML. (Editing is occasional, so its launch point lives in settings rather than taking a permanent slot in the bottom chrome; the `4` keyboard shortcut still opens it directly.) Like manual control and now playing, it's a chrome view that swaps in over the button grid.

- **Palette** — pick a widget kind (button, meter, stats or blank) to append it to the deck.
- **Reflow canvas** — widgets render exactly as the live deck does (ADR-0010, ordered-list reflow). Drag to reorder, adjust a widget's `size` span, and toggle the deck's `overflow` mode; the canvas repacks as you go.
- **Properties panel** — edit the selected widget's `label`, `icon` (via a searchable picker with Lucide, Brands (Simple Icons) and Apps tabs; Apps lists the host's installed apps, see [App icons](#app-icons-source-desktop)), `color`, and its `action`. Macros aren't editable yet (#113). `color` offers a native colour swatch plus one-tap presets, alongside a free-text field that still accepts any CSS colour string; values the swatch can't hold (named colours, `hsl(...)`, `#RRGGBBAA`) show as a read-only preview and stay editable as text. Clearing the field unsets `color`. Fields the editor doesn't model yet are passed through opaquely, so editing a deck never drops hand-authored config.
- **New decks** — create a deck from scratch, setting its first `match:` pattern; the deck's id and filename are derived from it on first save. When a browser is focused, the editor also offers a deck for the current site: it splits the tab title into its parts (dropping the browser's own name) and offers each as a `title:*…*` pattern, site name first, so "Watch Dark Matter - Apple TV" offers `title:*Apple TV*` rather than a pattern that only matches that one page.
- **Shows for** — with no widget selected, the properties panel lists the deck's `match:` patterns. The first is the deck's id and is fixed; the rest can be edited, removed or added to, e.g. a second site title on the same deck. Blank rows are dropped on save.

Saving writes back to disk over the authed write API (`PUT`/`POST /decks`, below), preserving YAML comments and widget identity; `watchfiles` then hot-reloads every connected client. The editor is in active development — most YAML is round-trippable today, but hand-editing remains the escape hatch for anything it doesn't yet surface.

### Chrome app badge

The bottom strip's app badge carries the focused app's brand identity, sourced from the active deck's YAML — three optional top-level fields the daemon relays opaquely to the client:

- `display_name: Mozilla Firefox` — the human-readable label shown instead of the raw `match` token. Without it the badge falls back to the match token.
- `theme: "#ff7139"` — any CSS colour string (hex, `hsl(...)`, named); tints the badge border and a thin accent stripe along the top edge of the bottom chrome, so the focused app reads at a glance from across the room.
- `icon: { source: simple-icons, name: firefox }` — the same `{source, name}` dispatch widgets already use (ADR-0006); reuses the bundled Lucide + Simple Icons sets, so badging a new app is a YAML edit with no client/daemon rebuild.

A deck with none of these keeps the chrome unchanged (the badge is just the bold app name). The daemon never *derives* an icon on its own, from `.desktop` files or the web. Presentation stays in user-owned config, exactly like per-widget `color`. A deck can explicitly opt in to the app's own icon with `source: desktop` (see [App icons](#app-icons-source-desktop)). See ADR-0007 and ADR-0014 for the full rationale.

```yaml
match:
  - firefox
display_name: Firefox
theme: "#ff7139"
icon:
  source: simple-icons
  name: firefox
widgets:
  - ...
```



### App icons (`source: desktop`)

Besides the bundled Lucide glyphs and Simple Icons logos, any widget or badge `icon` can name an installed app's own full-colour icon, the one your dock shows:

```yaml
icon:
  source: desktop
  name: com.gexperts.Tilix   # Linux: the .desktop file's basename
# name: org.mozilla.firefox  # macOS: the app's bundle id
```

**This is opt-in only.** deckd never swaps in a host icon by itself. The shipped decks and every default keep their bundled icons. In the deck editor, the icon picker's **Apps** tab lists installed apps so you don't need to know the id.

How it resolves on Linux (ADR-0014): the daemon finds `<name>.desktop` under the XDG data dirs, then reads its `Icon=` key. It looks that up in the `hicolor` icon theme (`scalable` SVG first, then the largest PNG), then in `pixmaps/`. Besides `XDG_DATA_HOME` / `XDG_DATA_DIRS`, it always searches the Flatpak exports (`~/.local/share/flatpak/exports/share`, `/var/lib/flatpak/exports/share`) and the Nix profiles (`~/.nix-profile/share`, `/etc/profiles/per-user/$USER/share`, `/run/current-system/sw/share`). A newly installed app shows up within 30 seconds, no restart needed. The client loads the image from `GET /desktop-apps/<id>/icon`.

How it resolves on macOS: `name` is the app's bundle id (`CFBundleIdentifier`, e.g. `org.mozilla.firefox`, `com.apple.calculator`). Find one with `osascript -e 'id of app "Firefox"'`, or just use the **Apps** tab. The daemon lists the `.app` bundles in `/Applications`, `/System/Applications` and `~/Applications`, plus one level of subfolders (`Utilities`, `Home Manager Apps`, `Chrome Apps`…), reading only each bundle's `Info.plist`. Menu-bar-only apps (`LSUIElement`) are included; bundles with no id are skipped. An icon is converted the first time it's asked for: apps with an asset catalog (`Assets.car`, most Apple apps) go through AppKit, which gives the icon Finder shows (the `.icns` beside a catalog can be a blank stub, as with Books on macOS 26); other apps' `.icns` goes through `sips`. The 256 px PNG is cached in `~/Library/Caches/deckd/app-icons/` and redone when the app's icon file changes. A newly installed app shows up within 30 seconds.

Things to know:

- **Portability.** A deck naming a `desktop` icon only renders it on hosts with that app installed. Elsewhere you get the usual missing-icon placeholder. Ids are per OS and case-sensitive. A Linux desktop id and a macOS bundle id sometimes match (the Firefox Flatpak and Firefox for Mac are both `org.mozilla.firefox`) but often don't (VLC is `org.videolan.VLC` on Flathub, `org.videolan.vlc` on macOS), so a deck shared between the two may show a `desktop` icon on only one of them. Windows resolves nothing yet, so the Apps tab is empty there.
- **Full colour.** These icons keep their own colours. They ignore the button's text colour, and in the badge they skip the themed circle. A few icons are dark (Tilix, for one) and are hard to see on the default dark button. Give that button a lighter `color` or pick a different icon.
- **Your icon theme isn't used.** deckd shows the app's own `hicolor` icon, so a theme like Papirus that restyles your dock won't restyle deckd. On macOS a custom icon you pasted onto an app in Finder isn't used either, for apps that ship an `.icns`.
- **Demo mode.** With no daemon (`?demo=` / `?playground`), a few bundled fixture icons in `client/public/demo-app-icons/` stand in. `?demo=apps` shows them mixed with the other sources.

### Client tuning

Tap the `settings` button in the bottom chrome for a control panel:

- **Scroll scale** (slider, integer 1–10, default 3) — high-resolution wheel units per CSS pixel.
- **Scroll invert** (toggle) — flip vertical scroll direction.
- **Bar width** (slider, 40%–100%, default 100%) — width of the persistent right-side jogstrip (the scroll bar), as a fraction of its responsive base width, so you can slim it down on devices where it reads as too wide.
- **Trackpad sensitivity** (slider, float 0.5×–3.0×, default 1.0×) — multiplier applied to raw pointer deltas before they're sent to the daemon.
- **Min button size** (slider, 48–400 px, default 100 px) — the smallest a button may be drawn, which is what decides *how many* fit: raise it and fewer show. Under **Hide extras** it is a hard floor; under **Shrink buttons** it is never applied.
- **Max button size** (slider, 48–400 px, default 240 px) — a cap on how large buttons grow, so a two-widget deck doesn't become two enormous tiles on a large screen.
- **When there's no room** (Follow deck / Hide extras / Shrink buttons) — what happens when the deck doesn't fit at **Min button size**. **Hide extras** keeps the floor and hides trailing buttons; **Shrink buttons** shows every button and ignores the floor; **Follow deck** uses the active deck's `overflow:` default. Default is **Hide extras** ([ADR-0011](adr/0011-reflow.md)).
- **How layout and sizing work** — opens the in-app explainer at `/help`: a live, resizable sandbox plus three illustrated answers (why buttons move, why some are hidden, and why the last row is short). The same page ships standalone as `help.html`; changes to the size sliders there are only applied if you tap **Apply** when you close.
- **Content size** (slider, float 0.75×–2.5×, default 1.0×) — multiplier for grid content (button icon + label, in-grid jogstrip) on top of the responsive base, so the deck stays readable across phone and tablet screens. The persistent chrome is unaffected.
- **Text size** (slider, float 0.5×–1.5×, default 1.0×) — multiplier for the button label (the caption under each icon), applied on top of Content size, so the text can be dialled down without shrinking the icon.
- **Bottom bar** (slider, 40%–100%, default 100%) — size of the persistent bottom chrome bar (app badge, connection indicator, trackpad + settings buttons), so you can shrink it down on devices where it reads as too tall.
- **Keep screen awake** (toggle, default on) — holds a Screen Wake Lock while the socket is open and the tab is visible, so a phone acting as the surface doesn't sleep mid-use. Released on tab hidden / socket disconnect; re-acquired on visible / reconnect. Unsupported browsers or denied permissions are logged and swallowed.
- **Show key hints** (toggle, default off) — renders the key combo a button sends (its `action.key`, or the first `key` step of a macro) as a small dimmed caption under the label, e.g. `Ctrl+A`. Modifiers are named the way the host's keyboard does: `primary` reads Ctrl on Linux and Cmd on macOS, and on a Mac `super` reads Cmd and `alt` reads Option. Buttons whose action isn't a key combo (shell, url, dbus, …) show no hint.

Values persist per-device to `localStorage` — closing and reopening the client keeps your tuning. The persistent right-side jogstrip stays live inside the settings view so you can feel scale/invert changes immediately.

URL query params still work as a one-shot dev override (won't touch `localStorage`):

```text
http://<host>:5173/?scrollScale=2
http://<host>:5173/?scrollScale=4&scrollInvert=1
http://<host>:5173/?padSensitivity=1.5
http://<host>:5173/?contentScale=1.5
http://<host>:5173/?labelScale=0.7
http://<host>:5173/?jogWidth=0.6
http://<host>:5173/?bottomScale=0.7
http://<host>:5173/?wakeLock=0
http://<host>:5173/?showKeyHints=1
```

Daemon-side flick momentum can be tuned with CLI flags:

```sh
.venv/bin/deckd --decks-dir decks \
  --scroll-momentum-friction 0.90 \
  --scroll-momentum-cutoff 20 \
  --verbose
```

Lower friction decays faster; `--scroll-momentum-friction 0` effectively disables momentum after one frame. The helper script can test release momentum without the touch UI:

```sh
sleep 2 && .venv/bin/python -u scripts/send_scroll.py --velocity 1200
```


### Accessibility

The client is usable end-to-end without a mouse (issues [#60](https://github.com/jonocodes/deckd/issues/60) and [#62](https://github.com/jonocodes/deckd/issues/62)).

**Touch targets** — every interactive control has a hit area of at least 44×44 CSS pixels, with at least 8px between adjacent controls in the bottom chrome and on the manual-control key strip (issue [#61](https://github.com/jonocodes/deckd/issues/61)). This floor holds even when the visible glyph is smaller or the Bottom-bar size is dialled down; the settings sliders, toggles, media transport, and now-playing transport carry the same minimum. The optional Larger-controls preference raises it to 48px.

**Keyboard navigation** — `Tab` walks every interactive element in DOM/logical order: the bottom-chrome buttons (manual control / now playing / settings), the deck's widgets, the in-grid jogstrip, the settings sliders and toggles. `Shift+Tab` walks back. The focused element has a high-contrast cyan focus ring (a double-box-shadow; meets WCAG 2.1 SC 1.4.11 contrast); the ring is `focus-visible`-only, so a mouse click doesn't surface it.

**Keyboard activation** — every button (chrome, grid, media, nowplaying, settings, jog-strip) responds to `Enter` and `Space`. Native `<button>` elements get this for free when they have an `onClick`; the project's `onPointerDown`-only pattern (kept for fast touch response) is paired with a matching `onKeyDown` so the keyboard path is preserved.

**Keyboard alternatives for the pointer surfaces** — the right-side jogstrip and the trackpad each expose a keyboard mode so they aren't pointer-only:

| Surface     | Keys                                                                                            |
| ----------- | ----------------------------------------------------------------------------------------------- |
| JogStrip    | `↑/↓/←/→` (small step), `PageUp/PageDown` (large step), `Home`/`End` (jump), held = auto-repeat |
| Trackpad    | `↑/↓/←/→` (move), `Numpad 1/3/7/9` (diagonals), `PageUp/PageDown` (big step), `Space`/`Enter` (left click) |

**Global shortcuts** — `1` toggles trackpad mode, `2` opens now playing, `3` opens settings, `Escape` returns to the focused-app deck. Shortcuts are suppressed while a text input is focused, so typing into the password gate or the trackpad IME isn't hijacked.

**Focus restoration** — opening a chrome view (settings, trackpad, now playing) pushes focus into the first interactive element of that view; closing it (via `Escape` or the same button) hands focus back to the chrome button that opened it. The password gate also restores focus to the surface after a successful submit, so a keyboard user can Tab into the deck without clicking anywhere.

**OS-level preferences** — the theme respects `prefers-contrast: more` (thicker focus ring, higher-contrast cell borders, white halo on the connection dot) and `prefers-reduced-motion: reduce` (the connection-state pulse and the media-icon playback dot stop animating; press feedback loses its scale-down but keeps the static brightness shift). Status (connection state, playback state) is conveyed by **icon + text + colour** so it doesn't depend on colour alone: the connection indicator has a visible "live" / "reconnecting" / "disconnected" / "sign-in needed" label, and the media icon carries a screen-reader-only "now playing" / "idle" string alongside the pulsing green dot.

**Typography** — labels scale with the browser zoom *and* the existing Text-size slider; cell sizes use `clamp(min, vw, max)` so they grow with the viewport. The Content-size and Bottom-bar sliders affect icon + chrome sizes without clipping adjacent content.



### uinput permissions

Any real injection — scroll, **keys (browser buttons etc.)**, or trackpad — needs write access to `/dev/uinput`; without it the daemon logs `platform sink unavailable` at startup and every press is a no-op logged as `[key log]`. For a quick one-session test you can grant it with an ACL (reverts on reboot):

```sh
sudo setfacl -m u:"$USER":rw /dev/uinput
```

The reproducible setup is the udev rule plus membership in `input`:

```sh
sudo install -m 0644 packaging/udev/70-deckd-uinput.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=misc --sysname-match=uinput
sudo usermod -aG input "$USER"
```

On **NixOS**, don't do the above by hand — the flake's NixOS module loads the `uinput` module, installs the same udev rule, and creates the `input` group (see [Nix flake, NixOS, and home-manager](#nix-flake-nixos-and-home-manager)). Enable it (or lift those lines into your config) and relog.

Log out and back in, then check:

```sh
ls -l /dev/uinput
id
just check-uinput
```

Both paths (flake modules or the classic unit) end in the same check above; if `/dev/uinput` is writable, injection is live.

### Live reload

Deck YAML is watched by the daemon itself — any edit under `decks/` is picked up automatically and pushed to every connected client. No manual `deckctl reload` needed. A broken save (bad YAML, schema violation) is trapped: the daemon keeps the last-good decks live and sends a `DeckMessage` with `error: "<parse error>"` so the client shows a diagnostic in place of the grid until the next successful save.

Python changes need a daemon restart. `just dev-daemon` runs a supervisor that watches `daemon/**/*.py` and restarts the child on save:

```sh
# Terminal 1
just dev-daemon           # daemon under a Python-file-restart supervisor

# Terminal 2 (LAN so a phone can hit it)
just dev-client-lan
```

Open `http://lute:5173` on the phone when hostname resolution is available, or use the Network URL printed by Vite. `lute` is listed in Vite's `server.allowedHosts`. Vite proxies `/ws` to the dev daemon on `127.0.0.1:8865`, so the page talks to it with no `VITE_DECKD_WS` setting — and an installed deckd service on lute's `:8765` is left alone.

### Focus watcher

GNOME Shell's built-in `org.gnome.Shell.Introspect` API returns `AccessDenied` for window queries. Instead, a tiny GNOME Shell extension (`deckd-focus@local`) publishes the focused window as JSON over session D-Bus (`org.deckd.Focus`). The daemon polls this at 100ms via `GnomeShellFocusBackend`.

Install and enable (relogin required on Wayland if the extension is not yet listed):

```sh
just install-focus-extension
# If it says "Installed but not enabled", log out/in then:
gnome-extensions enable deckd-focus@local
```

Verify:

```sh
just watch-focus           # polls and prints focus changes
just watch-focus-once      # single snapshot
```

Expected output:

```text
app_id='org.gnome.Console' wm_class='org.gnome.Console' pid=1234 title='Terminal'
app_id=None wm_class='firefox' pid=188566 title='YouTube — Mozilla Firefox'
```

**Deck stuck on Home?** Check `deckctl diag` → `focus.healthy`. It is `true` only when the backend started, the watcher task is alive, and the latest focus poll succeeded; `focus.query_error` carries the current failure (e.g. `ServiceUnknown … not activatable` while the extension isn't loaded yet). The watcher retries every poll, so a daemon started at login before the extension is ready catches up on its own once the bus name appears.


#### X11 sessions (any desktop environment)

On any X11 session — XFCE, MATE, Cinnamon, Budgie, LXQt, KDE-X11, GNOME-X11, standalone i3/openbox, etc. — the focus watcher uses `[xdotool](https://manpages.ubuntu.com/manpages/xdotool)` directly. No GNOME extension is needed; no D-Bus service is required. The daemon picks `X11FocusBackend` automatically when `XDG_SESSION_TYPE=x11`.

Make sure `xdotool` is on `$PATH`:

```sh
# Debian / Ubuntu
sudo apt install xdotool
# Fedora
sudo dnf install xdotool
# Arch
sudo pacman -S xdotool
```

Then verify the same way:

```sh
just watch-focus           # app_id=None, wm_class=<class>, title=<title>
just watch-focus-once
```

On X11 there is no `app_id` analogue (no Wayland / Flatpak app id), so `app_id` is always `None` and decks match on `wm_class` only. If `xdotool` is missing or cannot reach the display, `watch-focus` and the daemon both print an install hint instead of crashing.

#### KDE Plasma Wayland sessions

KDE Plasma Wayland does not export the active window to outside clients over a documented D-Bus interface (the spike in `docs/spike-kde-wayland-focus.md` ruled out every Wayland-protocol and `org.kde.KWin` session-bus path). Instead deckd ships a tiny **KWin script** that runs inside the compositor and `callDBus`-pushes the focused window snapshot into the daemon's own `org.deckd.Focus` cache over the session bus. The wire shape on the consumer side is byte-identical to the GNOME extension, so the daemon's `KdeFocusBackend` reads from the same in-process cache the GNOME backend polls via `gdbus`.

Install + enable + hot-start in one go:

```sh
just install-focus-kwin
```

**Tooling.** The recipe needs `kpackagetool6`, `kwriteconfig6`, and `qdbus` on `$PATH`, and the daemon itself shells out to `gdbus` (from glib) on every focus poll. On a stock Plasma 6 install these all come with the desktop. The flox dev env additionally pins `glib` (→ `gdbus`) and `kdePackages.kconfig` (→ `kwriteconfig6` / `kreadconfig6`) so `flox activate` covers the two tools NixOS doesn't put in the system profile — see the comments in `.flox/env/manifest.toml`. (`kconfig` is pinned to 6.26.0 there because 6.27+ moves those binaries into a `devtools` output flox's catalog resolver can't select.)

That recipe:

1. Installs the KWin Script package into `~/.local/share/kwin/scripts/deckd-focus/` via `kpackagetool6 -i` (falling back to `-u` when a copy is already installed).
2. Persists `deckd-focusEnabled=true` in `kwinrc` so the script survives relogin.
3. `qdbus org.kde.KWin /KWin reconfigure` applies the enable flag without a relogin.
4. Hot-starts the script via `org.kde.kwin.Scripting.loadScript`, which fires the script's initial `push(workspace.activeWindow)` against the running daemon's `org.deckd.Focus` cache so the deck switches to the currently focused app immediately instead of waiting for the next alt-tab.

Verify:

```sh
just watch-focus           # polls and prints focus changes
just watch-focus-once      # single snapshot
```

Expected output:

```text
app_id='org.kde.dolphin' wm_class='dolphin' pid=4242 title='Dolphin — Home'
app_id=None wm_class='firefox' pid=188566 title='YouTube — Mozilla Firefox'
```

If the KWin script isn't installed or the daemon couldn't own `org.deckd.Focus`, `watch-focus` and the daemon both print the `install-focus-kwin` hint and keep running on the default deck (the same graceful-failure stance the X11 backend takes when `xdotool` is missing).

**Lifecycle note.** The daemon owns `org.deckd.Focus` only on KDE Plasma Wayland sessions (`XDG_CURRENT_DESKTOP=KDE` + `XDG_SESSION_TYPE=wayland`), so the GNOME extension and the KDE daemon-side cache never fight over the same bus name. KDE-X11 falls back to the `xdotool` path documented above.

**Cold-start ordering.** Because KWin scripts can only `callDBus` outbound (they can't own a D-Bus name — see spike), the script's initial `push(workspace.activeWindow)` lands *nowhere* if the daemon isn't yet running. The cache stays empty until the next window activation, or until you re-run `just install-focus-kwin` (which hot-reloads the script and re-fires the initial push against the now-running daemon). Long-running sessions with the script enabled in `kwinrc` automatically re-fire the initial push on the next KWin restart, so day-to-day use doesn't require re-running the recipe.

### Dev UX: auto-ignore + deck override

Two conveniences for local development without a separate device:

**Auto-ignore.** When the focus watcher reports the deckd client browser window gaining focus (matched by the daemon's own port appearing in the window title, or the deckd page title `"deckd"` in the title), the daemon **holds the current deck** instead of switching away. So clicking the browser tab that's rendering the control surface doesn't flip the deck to the browser's own (e.g. Firefox) deck while you're testing something else.

**Deck override.** `deckctl deck <name>` force-switches every connected client to a named deck regardless of focus, so you can test a specific app's deck without opening that app:

```sh
deckctl deck firefox    # force the firefox deck on all clients
deckctl deck default    # back to the default deck
deckctl deck nonexistent  # error: unknown deck (exit 1)
```

This hits `POST /deck/<name>` on the daemon. The override is **global** (every connected client) and **not sticky**: the next genuine (non-deckd-window) focus change clears it and normal focus-driven switching resumes.

**Deck save/create (write API).** The in-development deck editor writes decks back to disk over two authed HTTP endpoints (plural `/decks`, distinct from the runtime-override `POST /deck/<id>`): `PUT /decks/<id>` performs an idempotent full-snapshot save of an existing deck (URL `<id>` must equal `match[0]`; a `match[0]` change is a `409` rename, use create instead), and `POST /decks` creates a new file on first save, deriving the filename from slugified `match[0]` (`Slack` → `slack.yaml`) with a `409` on id collision. Both return sanitized structured `400`s (`loc`/`msg`/`type` only — no action payloads) and `200` echoing the canonical re-read; writes are atomic (temp + `os.replace`) so `watchfiles` hot-reloads the live deck. See [docs/REFERENCE.md](REFERENCE.md) for the full endpoint table.

**Per-client pin (`?deck=<name>`).** For a demo device you want to park on one view, append `?deck=<name>` to the client URL (e.g. `?deck=tilix`). The client sends the name in its `hello` frame and the daemon pins **just that session** to the named deck, ignoring host focus and unaffected by other clients — so a window switch on the host won't move it. The pinned deck is fully live, not view-only: presses, media controls, app-state faces, and `meter` / `stats` readings all follow the deck the pinned client shows. The name is matched case-insensitively against each deck's id, `display_name`, or any `match` token, so `?deck=tilix` finds the deck even though its id is the reverse-DNS token `com.gexperts.Tilix`. The pin lives in the URL (survives reload) and re-resolves from disk on `deckctl reload`; an unknown name is ignored and the client follows focus as normal. This is the backend-driven counterpart to the backend-free `?demo=<name>` fixtures (see [Design tooling](#design-tooling-no-daemon-required)) — `?deck=` serves the *real* daemon decks, so it never drifts.

### Smoke test

`scripts/smoke.py` boots the daemon in-process, connects a WS client, fires every action primitive, and asserts the right things happen. Useful as a quick "did I just break the wire?" check:

```sh
uv pip install -e ".[dev]"   # installs the websockets test dep
.venv/bin/python -u scripts/smoke.py
```



### CLI

`deckctl` is the control CLI — `status`, `diag`, `reload`, `deck <id>`, `decks`, `metrics`.

> **Canonical reference:** every `deckd` / `deckctl` flag, command, environment variable, HTTP endpoint, `just` recipe, and diagnostic workflow lives in **[REFERENCE.md](REFERENCE.md)** ([Control CLI](REFERENCE.md#control-cli-deckctl) · [Daemon flags](REFERENCE.md#daemon-deckd) · [Authentication](REFERENCE.md#authentication)). It is the single source of truth, so this guide does not repeat the command tables.

## Running in production

The commands above are for a foreground / development run. To have deckd start with your desktop and stay running, install it as a per-user session service.

**deckd is a per-user desktop-session daemon, not a detachable backend.** One process both runs the logic and serves the built web client (there is no separate frontend server in production — `--client-dist client/dist` is served at `:8765`). Because it watches the focused window through a compositor plugin, injects input, and calls your **session** D-Bus bus, it must run **inside your logged-in graphical session**. That makes a **systemd _user_ service** (Linux) or a **launchd LaunchAgent** (macOS) the right vehicle — not a system daemon (no session bus/display) and **not Docker** (it would need host `/dev/uinput`, the host session-bus socket, and the host display, and still couldn't host the compositor plugin — so containerising buys no isolation).

**1. Build the client the daemon serves** (one-time; re-run after upgrading):

```sh
just setup && just build-client
```

**2. Set up input + the focus watcher** for your platform:

- **Linux** — grant `/dev/uinput` write access (udev rule + `input` group, per [uinput permissions](#uinput-permissions); without it injection is a silent no-op), then install the focus watcher for your desktop:

  ```sh
  just install-focus-extension    # GNOME Shell
  just install-focus-kwin         # KDE Plasma Wayland (see the KDE section for prerequisites)
  ```

- **macOS** — no udev/uinput; the first focus change pops a one-time **TCC prompt** for System Events (accept it once). See the [macOS](#macos) section for the focus/injection capability matrix.

**3. Install the service** — OS-aware, like `just setup`: the systemd user unit on Linux, the launchd agent on macOS:

```sh
just install-service
```

On Linux this installs [`packaging/systemd/deckd.service`](../packaging/systemd/deckd.service) (with your checkout path substituted for `@PROJECT_DIR@`) to `~/.config/systemd/user/`, then `systemctl --user enable --now deckd` — `WantedBy=graphical-session.target`, so it starts on login and restarts on failure. On macOS it installs [`packaging/launchd/com.deckd.daemon.plist`](../packaging/launchd/com.deckd.daemon.plist) to `~/Library/LaunchAgents/` and `launchctl load`s it (`RunAtLoad` + `KeepAlive`).

Auth is on by default — the shared password is read from (or generated at) `~/.config/deckd/password` on first start; the bind is localhost-only unless you add `--bind 0.0.0.0` (or `--bind iface:wlan0`) to the unit's `ExecStart` / the plist's `ProgramArguments`.

```sh
# Linux
systemctl --user status deckd           # check it's running
journalctl --user -u deckd -f           # follow logs
systemctl --user restart deckd          # only after a code/unit change — deck YAML hot-reloads
sudo loginctl enable-linger $USER       # optional: keep running while logged out (headless deck host)

# macOS
launchctl list | grep deckd             # confirm it's loaded
tail -f deckd.log                       # follow logs (written in the checkout)
```

**Prefer not to use `just`?** The recipes are thin wrappers you can run by hand — `install-service` is a path-substituting `sed` into `~/.config/systemd/user/` (or `~/Library/LaunchAgents/`) followed by the `systemctl --user enable --now` / `launchctl load` above; `install-focus-extension` is `gnome-extensions pack/install/enable` on `packaging/gnome-shell/deckd-focus@local`. See the `Justfile` for the exact commands.

### macOS app bundle (experimental, [#165](https://github.com/jonocodes/deckd/issues/165))

Beyond the source-checkout + LaunchAgent path above, deckd ships as a self-contained `deckd.app`: a private Python runtime, the built client, and the decks in one bundle, driven by a menu-bar UI. The target Mac needs no Python, Node, or Homebrew. Apple Silicon only for now.

#### Install

1. Download `deckd-<version>.dmg` from the [GitHub releases](https://github.com/jonocodes/deckd/releases) and drag **deckd** into **Applications**.
2. Open it once to get past Gatekeeper. Release DMGs are signed with the project's self-signed certificate (see [Code signing](#code-signing-self-signed-certificate)) but **not notarized** (no paid Apple Developer Program), so macOS refuses the first launch of a browser download with *"deckd" Not Opened* / *Apple could not verify…*. This happens once per install, not on every launch:
   - **macOS 15 (Sequoia) and later:** click **Done** on that dialog, open System Settings → **Privacy & Security**, scroll down to **Security**, click **Open Anyway** next to the deckd message, confirm, and enter your password. The button only appears after a blocked launch, and only for about an hour. Right-click → **Open** no longer works on these versions.
   - **macOS 14 and earlier:** right-click deckd in Applications → **Open** → **Open**.
   - **Either version, from Terminal:** remove the quarantine flag, then open it normally:

     ```sh
     xattr -dr com.apple.quarantine /Applications/deckd.app
     ```

3. Launch it. deckd runs as a menu-bar app (no Dock icon), seeds decks into `~/Library/Application Support/deckd/decks`, logs to `~/Library/Logs/deckd.log`, and serves the surface on port 8765 to your local network: `http://<your-mac>.local:8765` from a phone or tablet, `http://127.0.0.1:8765` on the Mac. The password for the surface is in `~/.config/deckd/password`. If the macOS firewall is on (System Settings → Network → Firewall), macOS may ask whether deckd may *accept incoming network connections*: click **Allow**, or phones and tablets can't reach it.
4. **Grant permissions** (next section). macOS asks for two of them on its own within seconds of launch. Without them deckd *looks* half-working: decks still follow the focused app, but the trackpad, scroll strip, and every keyboard-shortcut button do nothing, and the phone shows a missing-permission banner.
5. Open the surface on your phone or tablet. **Allow LAN access** is on by default; turn it off for localhost-only (below).

#### Grant permissions

Grants belong to `deckd.app` itself, in System Settings → **Privacy & Security**:

| permission | what breaks without it | how to grant |
| --- | --- | --- |
| **Accessibility** | trackpad pointer, click, drag, scroll strip, keyboard-shortcut buttons (System Events refuses to type for an app without it), raising a specific window | Prompted at every launch until granted: *"deckd would like to control this computer using accessibility features"* → **Open System Settings**, then turn on **deckd** in the list (the prompt has already added it). If you dismissed the prompt, choose **Grant Accessibility permission…** from the deckd menu-bar icon; it opens the same pane and only shows while the permission is missing. If deckd isn't in the list, click **+** under it and pick `/Applications/deckd.app`. The phone's banner clears within a few seconds; if buttons still do nothing after that, restart deckd (menu → Restart server, or quit and relaunch). |
| **Automation → System Events** | following the focused app (decks don't switch), keyboard-shortcut buttons (e.g. Firefox **New window** sends ⌘N) | Prompted shortly after launch, the first time deckd checks which app is focused: *"deckd wants access to control System Events"* → **Allow**. If you clicked Don't Allow, turn it on under **Automation → deckd → System Events**. |
| **Screen Recording** *(optional)* | window titles in the running-windows list (labels fall back to the app name) and `title:` deck matching on enumerated windows | Open **Screen Recording**, add `deckd.app`. |

To check, look for these lines in `~/Library/Logs/deckd.log` after a restart. A clean start has none of them:

- `Accessibility is not granted to deckd.app` → Accessibility missing (or granted to a previous build, see *Upgrading*).
- `osascript is not allowed to send keystrokes (1002)` → Accessibility missing.
- `Not authorized to send Apple events to System Events. (-1743)` → Automation missing.

The phone shows a banner while either grant is missing ([#195](https://github.com/jonocodes/deckd/issues/195), [#196](https://github.com/jonocodes/deckd/issues/196)), and a key press refused for either one toasts straight away. An `applescript:` button that talks to another app (Music, Finder, …) needs Automation for *that* app too: macOS asks on its first press, and if it's refused the toast names the app to turn on under **Automation → deckd**. Automation can't be added with **+**: macOS lists deckd only after it has asked once. If deckd isn't listed, or System Events is on but keys still fail, run `tccutil reset AppleEvents com.deckd.daemon` and click **OK** when macOS asks again.

#### LAN access

**Allow LAN access** is on by default: the app listens on all interfaces, so the surface is at `http://<your-mac>.local:8765` (or the Mac's hostname / IP), and every client other than the Mac itself must enter the password. Untick it in the menu to make the app localhost-only. The choice is remembered across quits, reboots, and upgrades. You can also set it without the menu bar, which helps if macOS isn't showing the icon ([#200](https://github.com/jonocodes/deckd/issues/200)):

```sh
defaults write com.deckd.daemon AllowLAN -bool false   # localhost-only (true, or `defaults delete com.deckd.daemon AllowLAN`, for the default: LAN on)
osascript -e 'quit app id "com.deckd.daemon"'; open -a deckd   # relaunch to apply
```

The menu offers Open surface / Open decks folder / Restart server / Allow LAN access / Quit, plus **Grant Accessibility permission…** at the top while that permission is missing. Opening deckd.app again while it's already running (Finder, Spotlight, `open -a deckd`) opens the surface in your browser, so the app stays reachable even with no menu-bar icon. Without the menu, restart it with the `osascript … quit` / `open -a deckd` pair above.

#### Upgrading

macOS records each Accessibility / Automation grant against the app's code identity (its "designated requirement"). Builds signed with the project's certificate keep the same identity from version to version, so **your grants carry over when you upgrade** ([#194](https://github.com/jonocodes/deckd/issues/194)). Two cases still need a re-grant:

- **The first signed build after an ad-hoc one** changes the identity once.
- **Ad-hoc builds** (older releases, local builds without the certificate) are identified by their content hash, so every new build looks like a different app.

In both cases the old grants stop applying. deckd's Accessibility prompt may appear at launch, but switching on the existing entry doesn't help, because that entry belongs to the old build. The symptom is the same as never granting: decks still switch while the trackpad, scroll strip, and shortcut buttons do nothing, and the phone shows the missing-permission banner. The toggle in System Settings may still show *on*, for the old build. `codesign -d -r- /Applications/deckd.app` tells the two kinds apart: `certificate leaf = H"…"` is a signed build, `cdhash H"…"` an ad-hoc one.

To fix it, quit deckd, clear its stale entries (this only touches deckd's grants), reopen it, and grant again as above. On reopening, macOS asks for both permissions again:

```sh
osascript -e 'quit app id "com.deckd.daemon"'
tccutil reset Accessibility com.deckd.daemon
tccutil reset AppleEvents com.deckd.daemon
open -a /Applications/deckd.app
```

(In System Settings you can instead select the `deckd` row by its name, not its toggle, and press **−** under the list.) Decks, the password, and the LAN setting survive an upgrade.

#### Building it yourself

Build **on a Mac** (a `.app` needs Apple tooling):

```sh
just build-macos-app     # -> dist/deckd.app
just build-macos-dmg     # -> dist/deckd-<version>.dmg
```

Without the signing certificate a local build is ad-hoc, so running it means granting permissions to `dist/deckd.app`, and again after every rebuild. Set `DECKD_CODESIGN_IDENTITY` to sign it with the project certificate instead (see [Code signing](#code-signing-self-signed-certificate)).

Verified on hardware (macOS 26.6.2, Apple Silicon, 2026-11-18): installed from the release DMG and driven from a phone over LAN, focus-following deck switching, the trackpad, the scroll strip, and keyboard-shortcut buttons all worked once Accessibility and Automation were granted to `deckd.app`, and none of them (except deck switching) did before.

#### Releasing a DMG

Pushing a `v*` tag runs [`.github/workflows/release-macos.yml`](../.github/workflows/release-macos.yml) on a `macos-15` runner: it builds the client, freezes the app, wraps it in a DMG (the same `just build-macos-dmg` recipe above), and attaches the DMG to the GitHub release for that tag. A manual **Run workflow** can attach to an existing tag, or — with **publish** unticked — just build the DMG and upload it as a workflow artifact, for trying a build without making a release.

Before anything is published, a `test-app` job installs the DMG on a second, fresh runner and clicks through the real menu-bar item ([`packaging/macos/test/test-app.sh`](../packaging/macos/test/test-app.sh)). It checks the menu's items, that **Allow LAN access** starts on, closes and reopens the LAN port, toggles its ✓, and that "off" survives a relaunch, **Restart server**, **Open decks folder** (a Finder window), **Open deckd surface** (Safari loads it), **Quit**, and that an in-place upgrade keeps the password and decks. It uploads screenshots (`deckd-macos-test-app` artifact) of the open menu, the decks folder, the surface in Safari, and the first-run *"deckd wants access to control System Events"* prompt. Pull requests that touch the app run build + test (never publish).

This works on GitHub's free hosted runners because they have a real logged-in desktop, and the image grants Accessibility and Screen Recording to `bash`/`osascript`. The script's `--pregrant` writes deckd's own TCC grants before launch (CI only: it needs Full Disk Access) — otherwise its System Events consent prompt sits on screen and blocks every System Events call. What CI can't cover: grants surviving an upgrade (they're pre-written), and Gatekeeper quarantine on a browser download (`spctl` output is logged, informational).

#### Code signing (self-signed certificate)

Release builds are signed with a self-signed code-signing certificate that never changes, so users' permission grants survive upgrades (see *Permission grants and upgrades* above). It's free, unlike a Developer ID, but it does **not** clear Gatekeeper's "unidentified developer" warning; that still needs Developer ID + notarization ($99/yr), a later step.

The certificate is generated **once** for the project. A new certificate is a new identity to macOS, so every user would have to re-grant; `make-cert.sh` refuses to overwrite an existing one for that reason.

```sh
packaging/macos/signing/make-cert.sh ~/deckd-signing     # needs only openssl; prints the SHA-1 identity
base64 < ~/deckd-signing/deckd-codesign.p12 | gh secret set DECKD_CODESIGN_P12_BASE64
gh secret set DECKD_CODESIGN_P12_PASSWORD < ~/deckd-signing/deckd-codesign.p12.password
```

Keep `deckd-codesign.p12` and its password somewhere durable, such as a password manager: the GitHub secrets can't be read back, and these files are the only way to sign a release by hand. To do that on a Mac, import the certificate into your login keychain once and name its identity when building:

```sh
security import ~/deckd-signing/deckd-codesign.p12 -k ~/Library/Keychains/login.keychain-db -T /usr/bin/codesign
DECKD_CODESIGN_IDENTITY=<sha1 from make-cert> just build-macos-dmg
```

How the pieces fit ([`packaging/macos/signing/`](../packaging/macos/signing/)):

- `release-macos.yml` runs `import-cert.sh`, which decodes the secret into a throwaway keychain and exports `DECKD_CODESIGN_IDENTITY`. Without the secrets (forks, fork PRs) it warns and the build stays ad-hoc.
- `just build-macos-app` freezes the app ad-hoc with PyInstaller, then `sign-app.sh` re-signs the bundle with the identity. It doesn't use PyInstaller's own `codesign_identity`, which would force hardened runtime (its library validation rejects a self-signed, Team-ID-less bundle) and a network timestamp.
- `check-dr.sh` asserts the result: the designated requirement must be `identifier "com.deckd.daemon" and certificate leaf = H"…"`, not `cdhash`. `sign-app.sh` runs it after signing, and `test-app.sh --expect-signed` runs it again on the installed DMG in CI.
- `tests/test_macos_signing.py` covers the scripts. Its end-to-end case signs a real bundle in a temporary keychain; it runs on macOS CI, or locally with `DECKD_TEST_CODESIGN=1`.

What CI can't show is a grant actually surviving an upgrade, because the runner's grants are pre-written. That needs a human: grant Accessibility to build N, install build N+1 over it, and confirm the trackpad still works without re-adding the app.

To run the same test on your own Mac (it replaces `/Applications/deckd.app`; your terminal needs Accessibility + Screen Recording):

```sh
just test-macos-app                       # newest dist/deckd-*.dmg
just test-macos-app path/to/deckd.dmg     # or a downloaded one
```

The tag (minus a leading `v`) is the version for that release: it names the DMG (`deckd-<version>.dmg`), its volume, and the app's `CFBundleShortVersionString`, so `v20261114.0` yields `deckd-20261114.0.dmg`. See [Versioning and cutting a release](#versioning-and-cutting-a-release). A local build without `DECKD_VERSION` is named by `just version` (from git).

The DMG is **arm64 only** (Apple Silicon): `macos-15` runners are Apple Silicon. An Intel / `universal2` build is a follow-up ([#165](https://github.com/jonocodes/deckd/issues/165), "Open questions").

### Linux AppImage (experimental, [#168](https://github.com/jonocodes/deckd/issues/168))

Beyond the source-checkout + systemd user unit path above, deckd can be built as a self-contained AppImage: a private Python runtime, the built client, and the decks in one file. The target machine needs no Python, Node, or checkout. Release builds run on any distro with **glibc 2.28 or newer** — Debian 10+, Ubuntu 20.04+, RHEL/Alma/Rocky 8+, current Fedora and Arch (x86_64 and aarch64; not musl distros such as Alpine). Build it **on Linux** (appimagetool wraps a PyInstaller tree in a squashfs):

```sh
just build-linux-appimage   # -> dist/deckd-<version>-<arch>.AppImage
```

The AppImage is **unsigned** and deliberately **not sandboxed**: a sandbox cannot write the udev rule, see `/dev/uinput`, reach the session bus, or install the compositor plugin (see [ADR-0012](adr/0012-linux-distribution-appimage.md), which rules out Flatpak/Snap). Download it, make it executable, and run it:

```sh
chmod +x deckd-<version>-x86_64.AppImage
./deckd-<version>-x86_64.AppImage
```

It seeds decks into `~/.local/share/deckd/decks` on first run and logs to `~/.local/share/deckd/deckd.log`. It stays localhost-only until you add `--bind 0.0.0.0`, exactly like the daemon.

deckd has no window of its own — the daemon serves the surface and you use it in a browser. So how you launch the AppImage decides what you see:

- **From the GUI** (double-click in a file manager, or the app-menu entry the install helper adds): it starts the daemon and opens `http://127.0.0.1:8765/` in your default browser once the daemon answers. If deckd is **already running** (autostarted at login, or a second click), it just opens the browser and exits instead of failing on the busy port.
- **From a terminal**: it runs in the foreground like the plain daemon and opens nothing. The log says where it is listening.

`--open` / `--no-open` override the guess either way (the autostart entry passes `--no-open`, so logging in never pops a browser). The guess is "no terminal on stdin and a graphical session (`WAYLAND_DISPLAY`/`DISPLAY`) present". The browser opens the loopback URL, so it is skipped when you bind only to a LAN address or interface (`--bind 192.168.1.5`, `--bind iface:wlan0`) — open the LAN URL yourself. Like the macOS menu-bar app, the first visit shows the password gate; the password is in `~/.config/deckd/password`.

If `libfuse2` is missing (Ubuntu 22.04+/Debian 12 no longer ship it), run with `--appimage-extract-and-run` or set `APPIMAGE_EXTRACT_AND_RUN=1`.

#### uinput, the focus watcher, and autostart

Two things the AppImage can't do by itself. `/dev/uinput` needs a udev rule (a root action), and the focus watcher is desktop-specific. The AppImage carries both — the rule and the GNOME/KWin sources sit under `usr/share/deckd/integration` — and a `deckd-install-system-integration.sh` is attached next to every release. Run it once, pointing at the AppImage: `pkexec` on a desktop gives the native password dialog, `sudo` is the headless/SSH fallback.

```sh
chmod +x deckd-install-system-integration.sh
pkexec ./deckd-install-system-integration.sh ./deckd-<version>-x86_64.AppImage
# headless: sudo ./deckd-install-system-integration.sh ./deckd-<version>-x86_64.AppImage
```

> **NixOS:** `pkexec` resets `PATH` to a distro default that has no system profile, so use `sudo`, or name the interpreter explicitly: `pkexec /run/current-system/sw/bin/bash ./deckd-install-system-integration.sh ./deckd-<version>-x86_64.AppImage` (the helper appends the profile to `PATH` for its own tools). Better yet, use the flake — see the [NixOS note](#nix-flake-nixos-and-home-manager) below.

It installs the udev rule, the GNOME Shell extension or KWin script for the detected desktop (override with `--desktop gnome|kde`), the deckd mark into `~/.local/share/icons/hicolor` (`Icon=deckd` on the menu and autostart entries resolves to it), an app-menu entry at `~/.local/share/applications/deckd.desktop` (launches with `--open`; skip it with `--no-menu`), and `~/.config/autostart/deckd.desktop` so deckd starts with your session (launches with `--no-open`). The rule carries `TAG+="uaccess"`, so the active session user gets `/dev/uinput` access — **no relogin needed**. For a linger/headless setup (a service that runs with no active session), pass `--add-group` to also add the user to `input`; that one does need a logout. The menu and autostart entries point at the AppImage's path, so keep it where it is (or re-run the helper after moving it).

Re-run with `--uninstall` to undo the install. It removes exactly what the helper created — recorded per user in `/var/lib/deckd/system-integration.<user>.state` — so a pre-existing `input` membership or focus extension (say, from a NixOS/home-manager install) is left alone. If the AppImage runtime never sees `--appimage-extract` (a binfmt wrapper such as NixOS's `programs.appimage` runs the payload directly), the helper falls back to the bundled launcher's `--extract-integration` and still works.

From a source checkout the same helper is `just install-system-integration` (it stages the assets and calls the script with `sudo`; pass `--desktop gnome`, `--uninstall`, etc. as extra args).

### Linux tarball

The same frozen payload as the AppImage, as a plain directory: no FUSE, nothing mounted, and a fixed install path. Pick it over the AppImage for a headless or always-on deck host, on a distro without `libfuse2`, or if you'd rather deckd run as a systemd user service than an XDG autostart entry. Build it on Linux:

```sh
just build-linux-tarball   # -> dist/deckd-<version>-<arch>.tar.gz
just build-linux           # both the AppImage and the tarball, one freeze
```

Install it with the helper that sits at the top of the extracted directory — no arguments needed, it installs the tree it is in:

```sh
tar xzf deckd-<version>-x86_64.tar.gz
sudo ./deckd-<version>-x86_64/install-system-integration.sh
# desktop password dialog: pkexec "$PWD/deckd-<version>-x86_64/install-system-integration.sh"
```

It does everything the AppImage install does (udev rule, focus watcher, icon, app-menu entry) with two differences:

- The tree is **copied to `~/.local/opt/deckd`**, and everything points there, so the download can be deleted. Re-running the helper from a newer tarball swaps the tree in place and restarts the service — that is the upgrade.
- Autostart is a **systemd user service**, `~/.config/systemd/user/deckd.service` (wanted by `graphical-session.target`, `Restart=on-failure`, `--no-open`), instead of an XDG entry. It is started immediately when the helper can reach your user session, otherwise at next login. Logs: `journalctl --user -u deckd -f`. To add flags such as `--bind 0.0.0.0`, use `systemctl --user edit deckd` (a drop-in with `ExecStart=` cleared, then your own `ExecStart=%h/.local/opt/deckd/bin/deckd --no-open --bind 0.0.0.0`); upgrades rewrite the unit but leave drop-ins alone.

Switching between the AppImage and the tarball is safe: the helper removes the other channel's autostart so two daemons never race for the port. Uninstall with `sudo ~/.local/opt/deckd/install-system-integration.sh --uninstall`. To try it without installing, run `./deckd-<version>-x86_64/bin/deckd` (localhost-only, foreground).

The helper's logic is tested without root: `DECKD_HELPER_TEST_ROOT=DIR` sandboxes its system paths and the user's home under `DIR` (sudo and pkexec scrub it from the environment, so a real install never sees it) — see `tests/test_install_helper.py`.

#### Releasing the Linux artifacts

A local `just build-linux` freezes against **your** system's glibc, so its artifacts only run on distros at least as new as your machine — fine for trying things, wrong for a release. The release build freezes inside a `manylinux_2_28` container (AlmaLinux 8, glibc 2.28) instead, with Python from python-build-standalone (manylinux's own Pythons are static, and PyInstaller needs a shared libpython):

```sh
just build-linux-portable   # needs podman or docker; same script CI runs (scripts/build_linux_manylinux.sh)
just test-linux-floor       # boots the newest tarball on debian:10, ubuntu:22.04, debian:12, fedora:latest
```

`test-linux-floor` is the proof: a tarball frozen on the GitHub runner's Ubuntu 24.04 (glibc 2.39) fails there with `GLIBC_2.38 not found (required by libpython3.12.so.1.0)` on all but Fedora; the manylinux build passes all four.

Pushing a `v*` tag runs [`.github/workflows/release-linux.yml`](../.github/workflows/release-linux.yml): it runs `just build-linux-portable` and `just test-linux-floor` for **x86_64** on `ubuntu-24.04` and **aarch64** on `ubuntu-24.04-arm`, smoke-tests each AppImage (`--help`, integration extraction, the GUI open/attach path) and each tarball (boot, integration extraction, the helper installing the shipped tree in its sandbox), and — only once both architectures pass — attaches both AppImages, both tarballs, and `deckd-install-system-integration.sh` to the GitHub release for that tag. A manual **Run workflow** can attach to an existing tag, or — with **publish** unticked — just build and upload workflow artifacts. Pull requests that touch Linux packaging run the build, floor test, and smoke tests too (never publish), so a packaging break shows on the PR rather than at release time. aarch64 source-builds `python-evdev` (there is no `evdev-binary` wheel for it).

The tag minus its leading `v` names the artifacts, so `v20261114.0` yields `deckd-20261114.0-x86_64.AppImage`, `deckd-20261114.0-x86_64.tar.gz`, and their `aarch64` twins; the frozen app's own `deckd --version` reports the same (the release job checks). A local build without `DECKD_VERSION` is named by `just version` (from git).

### Versioning and cutting a release

Releases use CalVer, **`vYYYYMMDD.N`** ([ADR-0013](adr/0013-calver-versioning.md)): the UTC date as one number, then a counter from `0` for releases made that day — `v20261114.0`, a same-day fix `v20261114.1`, then `v20261115.0`. A release candidate takes a suffix (`v20261201.0-rc1`) and publishes as a GitHub prerelease without using up its number.

The git tag is the only place a version lives. `setuptools-scm` derives the package version from it at install time — exactly `20261114.0` on the tag, `20261114.0.post1.dev3+g<sha>` after it — so there are no version files to bump. Ask any running daemon which release it is: `deckd --version`, `deckctl status`, `curl -s localhost:8765/health | jq .version`, or the client's **settings** diagnostics.

To cut a release from an up-to-date, clean `main`:

```sh
just release   # shows the next tag + commit, asks, then tags and pushes
```

The pushed tag runs both release workflows; each publishes only after its builds and tests pass, and both attach to the same GitHub release. `just version` prints the current version (live from git when `setuptools-scm` is installed, which the `dev` extra provides).

**NixOS** users can skip all of the above — the flake's home-manager module owns the same user service, and the NixOS module owns the udev rule and `input` group. See [Nix flake, NixOS, and home-manager](#nix-flake-nixos-and-home-manager).

## Nix flake, NixOS, and home-manager

The flake at the repo root builds the daemon and the client, and ships
modules for both halves of a NixOS install. The split mirrors how deckd
runs: prerequisites are system-wide, the daemon is a per-user session
service.

| Output | What it is |
|---|---|
| `packages.deckd` | daemon + built client + bundled decks + the udev rule |
| `packages.deckd-focus-gnome` / `-kwin` | the focus watcher bundles |
| `nixosModules.deckd` | system prerequisites: `uinput` module, udev rule, `input` group, `openFirewall` |
| `homeModules.deckd` | the user service: ExecStart, decks dir, password file |
| `homeModules.deckd-gnome` / `-kde` | `homeModules.deckd` plus the desktop's focus watcher |

Try it without installing anything (`nix run` serves the bundled client
and decks; auth is on by default and the password lands in
`~/.config/deckd/password`):

```sh
nix run github:jonocodes/deckd
```

A NixOS + home-manager install looks like this:

```nix
# flake.nix of your own config
inputs.deckd.url = "github:jonocodes/deckd";

# configuration.nix
imports = [ inputs.deckd.nixosModules.deckd ];
services.deckd = {
  enable = true;
  users = [ "jono" ];    # optional: add to the `input` group (uaccess usually covers it)
  openFirewall = true;   # only needed when binding beyond localhost
};

# home.nix
imports = [ inputs.deckd.homeModules.deckd-gnome ];   # or deckd-kde
services.deckd = {
  enable = true;
  bind = [ "0.0.0.0" ];  # default is localhost-only
};
```

`homeModules.deckd` owns:

- a **user** service (`systemd.user.services.deckd`,
  `WantedBy=graphical-session.target`) running `packages.deckd` with the
  built client and your writable decks dir;
- **decks seeding**: the bundled decks are copied into
  `~/.config/deckd/decks` on first activation and never overwritten after
  (`seedDecks = false` opts out, e.g. when the directory is in a dotfiles
  repo);
- the **password file** default (`~/.config/deckd/password`, generated on
  first start). Point `passwordFile` at a secret if you'd rather manage it.

The full option set is documented inline in the modules
(`nix/modules/home.nix`, `nix/modules/nixos.nix`); the example above
covers the ones that matter for install.

**Desktop flavours.** `homeModules.deckd-gnome` installs the
`deckd-focus@local` Shell extension via `programs.gnome-shell.extensions`;
it appears after a relogin and needs the dconf database (NixOS GNOME
enables this). `homeModules.deckd-kde` installs and enables the KWin
script on every home-manager switch, and hot-starts it when a Plasma
session is running.

**NixOS without home-manager.** `nixosModules.deckd` covers the system
half; run the daemon and watcher the classic way above
(`just install-service`, `just install-focus-extension` /
`just install-focus-kwin`), or add home-manager.

**Caveats.**

- The package builds against Python 3.12 (nixos-unstable's 3.11 package
  set has test-only deps that no longer build). The declared floor stays
  3.11: CI runs the main ladder on 3.11 and a pytest + smoke job on 3.12,
  so both the floor and the interpreter Nix ships are covered.
- Other Wayland compositors have no focus watcher yet, so only GNOME and
  KDE flavours exist — see [Platform parity](PLATFORM-PARITY.md).
- Verify the install with `just nix-check` (or `nix flake check`): both
  build the packages, evaluate the modules, and boot the packaged daemon
  on loopback.

## Security model

deckd is remote control of your desktop. This section says plainly what protects it and what doesn't, so you can choose where to expose it.

**The password is the whole gate.** Anyone who has it can do everything a client can:

- inject keystrokes, text, pointer, and scroll into the focused window — with a terminal focused, that is command execution;
- press any deck button, including `shell` and `dbus` actions;
- write decks through the editor's write API (`PUT /decks/{id}`, `POST /decks`) — so they can author a `shell` action and then press it.

Treat the password like an SSH key to your user account. A `confirm: true` prompt and the screen-lock input gate are guards against accidents, not against someone holding the password.

**The password does not encrypt anything.** The daemon speaks plain HTTP and `ws://`. On a LAN, the password (in the WebSocket `hello` frame, or the `X-Deckd-Password` header) and everything you send — including text typed in [manual control mode](#manual-control-mode) — cross the network in cleartext. Whoever can read that traffic can read your input and reuse the password: on WPA2-Personal Wi-Fi, anyone who knows the Wi-Fi password; on open Wi-Fi, anyone nearby; and on any network, an attacker who can redirect traffic (ARP spoofing).

**A few read-only endpoints answer without the password:** `/health`, `/diag`, `/metrics`, `/actions/recent`, `/mpris/players`, `GET /decks` (summary only), the album-art proxies, and `source: desktop` app icons (`/desktop-apps/<id>/icon`; the app *list* needs the password). They never carry the password or action payloads (no shell strings, no typed text), but they do reveal the host's identity, the focused app **including its window title**, and what's playing, to anyone who can reach the port.

### Choosing where to expose it

| Phone/tablet is on… | Bind with | Encrypted on the wire? |
|---|---|---|
| The same machine | the default (`127.0.0.1` + `::1`) | n/a — traffic never leaves the host |
| Your tailnet | `--bind iface:tailscale0` → `http://100.x.y.z:8765` | **Yes.** Tailscale is WireGuard; the link is encrypted end to end even though the URL says `http://` |
| A home LAN you trust | `--bind iface:wlan0` (see [Bind scope](#bind-scope-issue-66)) | **No** |
| A network you don't control (café, hotel, conference, shared office) | don't bind to it — use Tailscale | — |

### HTTPS is a separate question

Over Tailscale the link is already encrypted; HTTPS on top adds a browser **secure context**, which is what unlocks PWA install, Screen Wake Lock, and the clipboard. It isn't what keeps your input private. Today the daemon doesn't terminate TLS itself — put `tailscale serve` (or another TLS proxy) in front of it, or use the dev recipe in [PWA install over HTTPS](#pwa-install-over-https-tailscale). Native `--tls-cert` / `--tls-key` flags, a `--tls self-signed` mode for connecting by LAN IP, a production Tailscale HTTPS recipe, and a startup warning for plaintext LAN binds are tracked in [#181](https://github.com/jonocodes/deckd/issues/181); warning-free HTTPS on a plain LAN with your own domain name is [#184](https://github.com/jonocodes/deckd/issues/184).

A bare LAN IP (`https://192.168.x.y`) can never get a publicly trusted certificate — certificate authorities don't issue them for private addresses — so connecting by IP means self-signed. Measured on desktop Chrome: after clicking through the warning, the page *is* a secure context (wake lock and clipboard work, unlike plain HTTP) but is **not installable** as a PWA. A self-signed certificate stops sniffing; it only stops an active attacker if you compare its fingerprint on first connect.

### Deliberately not done

- **No pairing / QR codes.** The shared password stays the only credential, so a brand-new phone can connect from another room by typing it — no trip to the desktop to scan or approve anything.
- **No in-browser encryption over `ws://`.** The client's JavaScript is itself served over plain HTTP, so an attacker who can tamper with traffic could replace it; encrypting inside the page would only stop passive sniffing. Real protection comes from an encrypted link (Tailscale) or HTTPS with a certificate the phone trusts.
- **No deckd certificate authority to install on phones.** Installing a root CA is unusual, and fetching one over plain HTTP risks trusting an attacker's CA for all your browsing.
- **Why native apps (KDE Connect, Linksy) don't have this problem:** they pin each other's keys at pairing time. A web page can't — the browser's certificate store is its only source of trust. That's the price of "any browser, nothing to install on the phone".

## Configuration

A directory of YAML files in `decks/` — one per app, plus a `default.yaml` fallback. Shipped decks today: `default`, `firefox`, terminals (`org.gnome.Console`, `foot`, `kitty`, `gnome-terminal`, `konsole`, `alacritty`), `com.gexperts.Tilix`, `vlc`, `gimp` (the whole toolbox, following GIMP's own tool slots on Linux — see [Buttons that follow the app](#buttons-that-follow-the-app-control--variants) — plus brush size, undo/redo, zoom, export; GIMP's own default shortcuts, native, Flatpak or Mac), plus the [web-app decks](#web-app-decks). Each widget has an `id`, `kind` (`button` or `jogstrip` — the trackpad is a chrome mode, not a widget kind), an optional `size: [w, h]` span (default `[1, 1]`; for non-square widgets like wide meters), an optional `label`, an optional `icon:` (a `{source, name}` pair — `source` names an icon set, `lucide` or `simple-icons` (bundled in the client) or `desktop` (an installed app's own icon, served by the daemon; see [App icons](#app-icons-source-desktop)), and `name` is the icon within it; the daemon relays it opaquely), an optional `color:` (any CSS colour string — hex, `hsl(...)`, named — applied as the button background; buttons only, ignored on jogstrips), and an optional `action`. Widgets pack in list order (ADR-0010); there are no grid coordinates. The special `kind: blank` skips a cell slot for visual gaps. A deck's top-level `match:` list says which apps it covers (matched by `app_id` or `wm_class`); the deck with `match: [default]` is the fallback. A deck may set `jogstrip: false` at the top level to suppress the client's persistent right-side chrome jogstrip (defaults to `true`); the daemon echoes this to the client as `jogstrip_enabled` on every `DeckMessage`. A deck may also set three optional top-level chrome-identity fields the daemon relays verbatim — `display_name` (human-readable app name shown in the bottom badge), `theme` (a CSS colour the badge + chrome accent is tinted with), and `icon` (a `{source, name}` pair rendered next to the app name) — see the [Chrome app badge](#chrome-app-badge) section and ADR-0007. Action primitives:

- `shell: "..."` — launch a command, fire-and-forget. The child is detached (its own session) and runs independently; stdin/stdout/stderr are discarded and the daemon does not wait for it or observe its exit code. This is the way to launch a program (`shell: firefox`, `shell: code`, `shell: "xdg-open https://…"`), including a specific terminal (`shell: tilix`).
- `terminal: true` — open the auto-detected terminal emulator, resolved via `$TERMINAL` then a candidate list (`foot`, `kitty`, `gnome-terminal`, `konsole`, `alacritty`). This is the only accepted form: `terminal` takes no command string — for a specific program (terminal or otherwise) use `shell:`. A string value is rejected at deck-load time with a message pointing you at `shell:`.
- `key: "ctrl+t"` — fire the keystroke through uinput as a single combo. Modifiers are `ctrl`, `shift`, `alt` and `super` (Cmd on macOS), plus `primary`, which sends Ctrl on Linux and Cmd on macOS, like GTK's `<Primary>`. Most apps use Ctrl on Linux for the same shortcut they put on Cmd on a Mac, so write `key: "primary+z"` and one deck works on both.
- `dbus: "service:path org.Interface.Method arg1 arg2"` — call a D-Bus method via `dbus-fast` (the Linux-only `[dbus]` extra; on an install without it the action logs a warning and no-ops — issue #27). The bus is inferred from the interface name (`org.freedesktop.login1.*`, `systemd1.*`, `timedate1.*`, `locale1.*`, etc. → system bus; everything else → session bus). Errors are logged, not surfaced to the client. With the `service:path` prefix omitted, the daemon derives them from the first two / three segments of the interface name.
- `applescript: tell application "Music" to playpause` — macOS's counterpart to `dbus:`: run an AppleScript with `osascript`. The script is passed as `-e` arguments, never through a shell, so its quotes need no escaping; use a YAML block string (`applescript: |`) for a multi-line script. The daemon waits up to 10 s for it, then stops it, so a hung app can't hold the press. Errors and output go to the daemon log (output at debug). The first time a script talks to an app, macOS asks whether deckd may control it; if you allow it within the 10 s window the press goes through, otherwise press again once allowed. If macOS refuses (Automation for that app is off, or a System Events `keystroke` lacks Accessibility), the phone toasts which permission is missing — turn it on under System Settings → Privacy & Security → Automation → deckd (or your terminal, from a checkout). On Linux the deck still loads and the button logs a warning and does nothing, like `dbus:` without `dbus-fast`, so one deck can carry both. Also a macro step: `type: applescript`.
- `raise: "firefox"` — bring a running app to the front. On GNOME and KDE it raises the most recently focused window whose `wm_class`, GTK application id, or sandboxed application id matches the identity (GNOME needs the updated focus extension; relogin after installing it). On macOS it activates the running app whose name, bundle id, or executable name matches, case-insensitively, with a bare name also covering a bundle id's last segment (`thunderbird`, `Thunderbird`, and `org.mozilla.thunderbird` all find Thunderbird). No Accessibility grant is needed; the whole app comes forward (not one window), a hidden app is unhidden, and an app whose windows are all minimized comes forward with none showing. X11 logs and ignores it.
- `url: "https://…"` — open a URL in the user's default browser (`xdg-open` on Linux, `open` on macOS). Accepts `http:`, `https:`, and `file:` schemes; other schemes are rejected at load time with guidance to use `shell:` instead. The URL is passed directly to the opener binary (no shell quoting), so query strings, fragments, and percent-encoded paths survive unchanged.
- `text: "hello world"` — inject a string into the focused window. Two modes: **simulate** (default) emits each character as a synthetic key event through the existing keyboard injection path; **paste** (`text_mode: paste`) writes the string to the clipboard, emits `primary+v` (Ctrl+V, or Cmd+V on macOS), and restores the previous clipboard contents after one second (set `restore_clipboard: false` to skip restoration). When a string contains characters not mappable to keycodes (multi-byte emoji, control chars) and the mode isn't explicitly forced to `simulate`, it automatically falls back to paste with a warning.

#### Confirming dangerous actions (`confirm: true`)

Mark a button (or a macro widget) as dangerous by adding `confirm: true`. On press the daemon **withholds** the action, mints a short token, and pushes a confirmation prompt to the client; the action runs only when the client confirms. The client also carries a persistent red border + ⚠ badge on the widget in its resting state so danger reads at a glance before any press.

```yaml
- id: rm-all
  kind: button
  label: Remove all
  confirm: true                # require a confirmation before running
  action:
    shell: "rm -rf ~/Downloads/tmp"

# A macro is gated as a whole — one confirm covers every step.
- id: full-reset
  kind: button
  label: Full reset
  confirm: true
  macro:
    steps:
      - type: key
        value: "ctrl+alt+Delete"
      - type: shell
        value: "systemctl --user restart deckd"
```

Rules:

- `confirm` is a plain boolean (default `false`). Opt-in only — the daemon never auto-classifies an action as dangerous.
- Valid only on a widget that has an `action` or a `macro`. Rejected at load on `blank`, `meter`, `stats`, `media`, and `nowplaying` (media sub-actions are intentionally ungated; nothing dangerous runs there).
- Gates the main press only. The same widget's transport / sub-actions still fire without a prompt.
- The confirmation round-trip is **daemon-authoritative**: silence = no dangerous action. The daemon never runs the action until the client confirms. A ~30 s backstop discards the pending action if the client doesn't reply (silently, no-op) and the client modal auto-dismisses in lockstep so a visible prompt is always a live one.
- Outcomes are recorded in the diagnostic surfaces: a `confirm` diagnostic event carries the lifecycle (`requested` / `confirmed` / `cancelled` / `expired`), and `cancelled` / `expired` land as distinct recent-action ring records. `confirmed` is the normal execution record (no double-counting).

The keyboard contract for the modal is `Enter` = Confirm, `Esc` = Cancel.

### Client auth

Every client authenticates with a single shared password. There is **no** source-address exemption — a same-machine browser is treated exactly like a phone on the LAN. The check only looks at the password carried in the WebSocket `hello` frame (or the `X-Deckd-Password` header for the HTTP control endpoints), never at the peer IP, so it stays correct behind a proxy (a TLS terminator, or the Vite dev proxy) without any forwarded-header trust. `--no-auth` turns it off entirely — the right choice for frictionless local development.

- **Where it lives.** `~/.config/deckd/password` (`$XDG_CONFIG_HOME/deckd/password` if set), plaintext, mode `0640`. Override the location with `--password-file <path>`, or disable auth entirely with `--no-auth`.
- **First start.** If the file is absent, the daemon generates a random 32-char password, writes it (mode `0640`), and logs it **once** at WARN with a `SAVE THIS — it won't be shown again` header. It's never logged again.
- **Pre-existing file.** Respected verbatim. Set your own before first start with `pwgen 32 | tee ~/.config/deckd/password && chmod 640 ~/.config/deckd/password`. The daemon **refuses to start** if the file exists but is unreadable or more permissive than `0640`, logging the path and reason.
- **On the client.** A client that connects without (or with the wrong) password lands on a password screen; entering the password connects and the browser remembers it (localStorage). There's no QR, token file, or URL query param.
- `/health` **stays open** even with auth on — it's a read-only diagnostic the Settings panel fetches, and `deckctl status` relies on it.
- **Rotation** is out of scope: edit the file and restart the daemon.

The password is a shared secret over a plaintext WebSocket — it gates access, it does not encrypt the link. Keep the daemon on a trusted network or a tailnet — see [Security model](#security-model).

### Bind scope (issue #66)

By default the daemon binds to **localhost only** (`127.0.0.1` + `::1`) — a fresh install is reachable from the host machine but invisible on the LAN even before the password gate is configured. To expose it to a phone, a tailnet, or another host, repeat `--bind` with the addresses you want it to listen on:

```sh
# LAN opt-in: bind to every interface on the IPv4 stack. The password
# gate still has to be passed by every non-localhost client.
deckd --bind 0.0.0.0

# Tailnet only: bind to a single Tailscale IP, not the whole LAN.
deckd --bind 100.64.0.1

# Bind to every IP on a specific interface (handles DHCP
# re-assignments without editing the command). The name must exist.
deckd --bind iface:wlan0

# Mixed: localhost + a tailnet address, repeated --bind.
deckd --bind 127.0.0.1 --bind ::1 --bind 100.64.0.1
```

Each spec is either a literal IPv4/IPv6 address or `iface:<name>` (every usable IP on that interface). The CLI rejects typos and unknown interfaces at startup — no silent fallback. All bound sockets share one port (`--port 8765` by default; `0` asks the kernel for an ephemeral one).

The active bind surface is exposed for tooling:

- `GET /health` returns `bind`, `addresses`, and `url` (the preferred pairing URL — IPv4 wins, IPv6 only when nothing else is bound; a `0.0.0.0` bind is reported as the host's LAN IPv4, e.g. `http://192.168.1.20:8765/`, and a bare `::` as its LAN IPv6 — never the wildcard).
- `GET /diag` mirrors the same fields for AI-assisted debugging.
- `deckctl status` prints the pairing URL above the JSON.

The home-manager module takes the same list as `services.deckd.bind` and translates each entry into a `--bind` flag; the default is `[ ]`, which leaves the daemon's localhost-only default in place. The NixOS module keeps only `port` and `openFirewall` for the system firewall. See [Nix flake, NixOS, and home-manager](#nix-flake-nixos-and-home-manager) and ADR-0009.

### Per-platform overlay

The daemon also loads a sibling directory next to `--decks-dir` whose name is suffixed with the current platform: `decks.macos/` on macOS, `decks.linux/` on Linux. A missing overlay is fine (the most common case). Overlay entries load first and **replace** any base entry with the same `id` — so `decks.macos/firefox.yaml` overrides `decks/firefox.yaml` on Mac without you touching the shared base. The watcher also watches the overlay dir, so edits reload live. Pass `--no-overlay` to skip the overlay even when it exists (debugging, cross-platform checkout debugging, etc.).

Most decks don't need one: a shortcut that is Ctrl on Linux and Cmd on macOS is written `primary+…` and works on both (the GIMP deck is one file for this reason). Use an overlay only when the keys really differ. `decks.macos/firefox.yaml` exists for back/forward, which are `alt+Left` / `alt+Right` on Linux but `super+[` / `super+]` on the Mac. Since an overlay replaces the whole deck, a test (`test_macos_firefox_deck_differs_only_in_back_and_forward`) keeps the rest of the two copies identical.

### Buttons that follow the app (`control` / `variants`)

On Linux a button can mirror one of the focused app's own toggle buttons ([ADR-0015](adr/0015-app-state-from-accessibility.md)). The shipped GIMP deck does this for the whole toolbox: the button for a tool slot lights up while that tool is active. When you switch the slot to another tool in GIMP (hold the toolbox button and pick one, or press the tool's key), the deck's button switches to that tool's label, icon and shortcut.

```yaml
- id: paintbrush
  kind: button
  label: Paintbrush
  icon: {source: lucide, name: paintbrush}
  action: {key: p}
  control: "Paintbrush Tool*"            # lit while this app toggle is checked
  variants:                              # other tools that share the slot
    - {control: "Pencil Tool*", label: Pencil, icon: {source: lucide, name: pencil}, action: {key: n}}
    - {control: "Airbrush Tool*", label: Airbrush, icon: {source: lucide, name: spray-can}, action: {key: a}}
```

- **`control`** is a case-insensitive glob matched against the labels of the app's toggle buttons, as the app publishes them on the desktop's accessibility bus (the one screen readers use). A toggle's label is its accessible name, else its description, else its parent's description. In GIMP that last one is "Pencil Tool: Hard edge painting…", hence `"Pencil Tool*"`.
- **`variants`** are other **faces** for the same slot. Each has its own `control` and `action`, plus an optional `label`, `icon` and `color`. A face is complete: fields it leaves out render blank, not borrowed from the default face. The daemon shows the face whose `control` is on screen (a checked one wins) and lights it if checked. A press runs the action of the face on screen, so tapping the paint slot while GIMP shows Pencil selects Pencil.
- Button-only, and not combined with a `macro`. A button with `variants` needs its own `control` too.
- **No plug-in, nothing to install.** The daemon reads the accessibility bus with `dbus-fast` (the same `[dbus]` extra as `dbus:` actions). It does this only while a deck with such buttons is on screen. It finds the app through the deck's own `match` tokens: `org.gimp.GIMP` (Flatpak) matches a `gimp` deck.
- **Linux only.** On macOS, and with any app that publishes nothing, the buttons stay static: their own face, never lit.
- **Finding labels for a new deck:** run the app, then `python scripts/probe_app_state.py <app>` to list its toggles (`*` = checked), or `--deck decks/<app>.yaml --watch` to see the faces deckd would push update live as you click around. `--list` shows every app on the bus.

The daemon sends faces to the client as a `widget_state` frame: `{deck, widgets: [{id, face, active}]}`, where face 0 is the button itself and `n` is `variants[n-1]`. It sends one right after each deck push and another on every change.

### Live widgets (the `meter` kind)

A deck can include widgets that display values pushed by the daemon in real time. Today the only kind is `meter` (a numeric readout with a horizontal bar). It looks like a button in the grid, doesn't react to taps, and renders the value the daemon keeps pushing on the bound sensor source.

```yaml
- id: cpu_percent
  kind: meter
  label: CPU
  icon:
    source: lucide
    name: cpu
  source: cpu_percent  # daemon-side sensor name
  min: 0               # bar's left edge (default 0)
  max: 100             # bar's right edge (default 100)
```

The daemon polls the bound sensor on a timer and pushes a `widget_update` WebSocket frame every time the value changes (or the source flips stale). Polling covers every deck on screen, including a `?deck=` or chrome-view pinned client's, and a client gets the latest reading as soon as its deck is pushed. The bar fills proportionally between `min` and `max` and is color-graded cool→hot so a glance tells you whether the number is OK before you read it.

Built-in sensors (all psutil-backed — see "Why no CPU temperature?" below for the rationale):

| Source         | What it shows                  | How                                              | Poll   |
|----------------|--------------------------------|--------------------------------------------------|--------|
| `cpu_percent`  | Whole-system CPU utilisation   | `psutil.cpu_percent(interval=None)` — delta since the last call. The first reading is `0.0` (no baseline); subsequent readings land in `[0, 100]`. | 1s     |
| `mem_percent`  | Memory used / total            | `psutil.virtual_memory().percent`                 | 1s     |
| `swap_percent` | Swap used / total (`0` with no swap) | `psutil.swap_memory().percent`              | 1s     |
| `disk_percent` | Root filesystem (`/`) used / total | `psutil.disk_usage("/").percent`             | 1s     |
| *(more TBD)*   | CPU frequency, battery         | `psutil.cpu_freq()`, `psutil.sensors_battery()` — all the same API. Open to contributions. | varies |

#### Why no CPU temperature?

We deliberately don't ship a `cpu_temp` source. The short version is that **Apple Silicon doesn't expose a stable, unprivileged CPU temperature API**:

- `psutil.sensors_temperatures()` has **no macOS backend at all** (verified against the upstream source — there's no IOKit call, no SMC probe, no entitlement handling).
- `osx-cpu-temp` (Homebrew, ~100 lines of C) and `istats` (the `iStats` Ruby gem) both read classic Intel SMC keys (`TC0P`, `TC0D`, `TC0E`). Apple Silicon uses a completely different sensor namespace that Apple doesn't document and that changes per SoC generation; the brew arm64 bottle exists because the binary compiles and runs, not because it returns valid temperature data.
- The only reliable M-series source is Apple's own `sudo powermetrics`, which requires root, an undocumented/unstable output format, and either a privileged helper or interactive sudo prompts.

Net result: a cross-platform `cpu_temp` source would either silently fail on most Apple Silicon Macs (deceptive) or require a deployment story heavier than the rest of deckd put together (overkill). `cpu_percent` and `mem_percent` cover the same "is the box healthy" use case and work on every Linux + every macOS without any per-OS install step. Users who really want CPU temp on Linux specifically can keep a custom deck pointing at `/sys/class/thermal` (we removed the in-tree reader because nothing on macOS could share the code path; bringing it back is a small PR).

The meter rendering is a regular cell in the grid (it picks up `--content-scale` and the user's Button-size preference like every other widget). When the daemon hasn't pushed a value yet, the cell renders "—" with the bar at 0% and a dashed border so you can see at a glance it's waiting.

Try it without sensors: `?demo=meter` loads a backend-free demo with seeded CPU%/MEM% values so you can see the meter without a running daemon.

## Under the hood

> **Canonical reference:** the component diagram and the nine end-to-end flows behind the features above (deck push, button press, scroll strip, manual control, MPRIS/VLC media, live meters, hot-reload, diagnostic events) live in **[ARCHITECTURE.md](ARCHITECTURE.md)** ([system diagram](ARCHITECTURE.md#system-diagram) · [key flows](ARCHITECTURE.md#key-flows)). The authoritative wire-protocol shape is `daemon/deckd/protocol.py` (with the generated TypeScript mirror `client/src/protocol.generated.ts`); see [REFERENCE.md § Deck wire protocol](REFERENCE.md#deck-wire-protocol). This guide does not restate them.

## Why a venv, not a Nix shell?

The daemon is normal Python — `pip install -e .` is the contract, and the per-day edit/run loop should not need a sandbox. The flake is the clean-machine install story ([Nix flake, NixOS, and home-manager](#nix-flake-nixos-and-home-manager)): it builds the same source and wires up the udev rule, `input` group, and user service declaratively.
### VLC media widgets

The `media` kind is a single responsive composite widget. It uses configured keyboard actions by default, so basic play/pause remains available without extra VLC configuration. Add `media_http` to receive live playback state, timestamps, volume, and text metadata from VLC's local HTTP interface:

```yaml
- id: vlc-media
  kind: media
  size: [4, 2]
  controls: [play, volume, position]
  action: {key: space}
  volume_down_action: {key: volumedown}
  volume_up_action: {key: volumeup}
  media_http:
    host: 127.0.0.1
    port: 8080
    password_ref: VLC_HTTP_PASSWORD
```

#### Configure VLC HTTP

In VLC, open **Tools → Preferences → Interface** and select **Web** under **Main interfaces**. Under **Interface → Main interfaces → Lua**, set the **Lua HTTP password**, save, and restart VLC. VLC's HTTP interface listens on port `8080` by default.

For a Flatpak VLC installation, starting it explicitly is useful for testing:

```sh
flatpak run org.videolan.VLC \
  --extraintf=http \
  --http-host=127.0.0.1 \
  --http-port=8080 \
  --http-password=dummy
```

Keep the HTTP interface bound to localhost unless remote access is specifically required. Export the same password before starting deckd:

```sh
export VLC_HTTP_PASSWORD=dummy
```

Verify VLC independently before debugging deckd:

```sh
curl -u ':$VLC_HTTP_PASSWORD' \
  http://127.0.0.1:8080/requests/status.json
```

A successful response is JSON with fields such as `state`, `time`, `length`, `volume`, and `information.meta`. A `401 Unauthorized` response means VLC is running but the supplied password does not match the active Lua HTTP password. If the endpoint cannot connect, enable the Web interface, confirm VLC was restarted, and check that port `8080` is listening.

The daemon polls this endpoint once per second and forwards changed values to the client over its WebSocket. Volume and seek commands use the same HTTP interface; play/pause remains the configured keyboard action. Without `media_http`, a media widget renders keyboard-only `−`/`+` controls backed by `volume_down_action` and `volume_up_action`; with HTTP configured, it preserves the live volume slider. If VLC HTTP becomes unavailable, live values are explicitly shown as unavailable. The password is never stored directly in deck YAML, and `password_ref` must name a non-empty environment variable.

#### Album art

The media cell shows cover art in its centre, falling back to the VLC logo when none is available. Because the phone can't read the daemon host's local art cache or hold VLC's password, the daemon proxies the image: the client requests `/media/<widget-id>/art` (unauthenticated — album art is low-value and an `<img>` tag can't carry the password header) and the daemon streams back the current item's art. The URL is cache-busted per track, so the browser fetches each cover only once.

Art sources are chosen with `art_source` (default `[vlc]`):

```yaml
  art_source: [vlc, itunes]
```

- `vlc` — VLC's own art (embedded tags or its art cache; enable VLC's *album-art download policy* if you want VLC itself to fetch online art).
- `itunes` — when VLC has no art, the daemon looks the cover up via Apple's public iTunes Search API using the track's artist/album/title. This is opt-in because it **sends that metadata to a third party**; drop `itunes` to keep all metadata local. Results (including misses) are cached in memory, so a track is looked up at most once.

> On some setups (e.g. NixOS) Python's TLS can't find a CA bundle, which makes the HTTPS lookup fail silently (art just falls back to the logo). If that happens, set `SSL_CERT_FILE` / `NIX_SSL_CERT_FILE` for the daemon.

### Now playing

Now playing is a global media-control surface that works
independently of the focused app: it lists every media player the
system exposes over the session D-Bus (VLC, mpv, Spotify, Firefox
audio, …) and gives each row a prev / play-pause / next transport.
Tapping a row opens a full-screen player for it, with back 10 s /
forward 10 s skips and, for players that support it (VLC, mpv),
playback-speed chips. With only one player, the view opens straight
onto its full-screen player.
It's a *chrome view* — a full-bleed panel that replaces the deck
area — reached from the bottom chrome. It's deliberately separate
from the VLC `media` widget (see [VLC media widgets](#vlc-media-widgets)):
the VLC widget is per-VLC, the browser is per-host. A user with both
sees the VLC widget in the VLC deck and the browser in the chrome
view, side by side and not interfering.

#### Enable it

Drop a deck that declares the `nowplaying` widget kind into your
`decks/` directory. The shipped `mpris.yaml` is exactly this:

```yaml
match: [mpris]
display_name: Now playing
widgets:
  - id: browser
    kind: nowplaying
    size: [4, 2]
```

The `match: [mpris]` token is a *synthetic* view name — no real
application reports `app_id == "mpris"` to the focus watcher. It
exists so the server can address the chrome view by name; you don't
need a focus match for any real app.

Once the deck is on disk, restart the daemon (or just wait — YAML
changes are hot-reloaded). The bottom chrome gains a **music-note
icon** between the manual-control and settings buttons — the chrome
media icon, the entry point to the view. Tapping it pins this
client to the MPRIS chrome view (sends `select_view: "mpris"` over
the WebSocket). Tapping it again reverts to the focused-app deck
(`clear_view`). The pin is per-client: a phone parked on the view
doesn't lock a second phone out of its own focus-driven deck.

The *bus connection* is opt-in: a daemon that has no `nowplaying`
deck never opens the session D-Bus and never pays the bus-connect
cost (`connect_mpris_backend`). The **button itself is always in the
chrome** — it is rendered unconditionally alongside manual-control and
settings (`App.tsx`), like every other chrome control, so the strip
looks the same on every device a user pairs.

#### Passive playback indicator

The media icon doubles as a glance affordance for the host's
playback state (issue #47): a small green dot pulses in its
top-right corner whenever at least one media player is `Playing`,
and disappears otherwise. The dot reads as the same "live signal"
affordance chat apps use for recording indicators, and crucially
doesn't compete with the cyan accent the icon takes on when the
view is open — the two states stack cleanly when both are true.
The icon stays useful whether or not the now-playing view is open —
the indicator reflects global reality, so a phone on the desk
reads "something is playing" at a glance without the user having
to tap the icon and pin the view.

The daemon pushes a `chrome_media` frame over the WebSocket on the
two event types that change the indicator's meaning:

- **Registration transitions** — every `org.mpris.MediaPlayer2.<suffix>`
  appearing, disappearing, or being handed off fires one frame.
  `available` flips in step with the owned-names set.
- **`PlaybackStatus` boundary crossings** — a transition into or
  out of `Playing` fires one frame. `playing` flips accordingly.

Position and Metadata updates are filtered out at the backend, so
a 1Hz position poll (or a track skip) doesn't flood the icon with
redundant frames. The wire is debounce-by-event-type, not
time-window — the indicator fires precisely when the meaning
changes, no sooner, no later.

A fresh session receives a snapshot frame on connect (right after
the deck + per-row `media_state` frames), so a phone that joins
while a track is already playing tints immediately rather than
waiting for the next boundary transition. On platforms without an
`MprisBackend` (macOS today, or any install without the `[dbus]`
extra) what happens depends on the loaded decks. If one uses
`nowplaying`, the connect snapshot still arrives, carrying
`available: false, supported: false`, so the chrome `now playing`
button is **hidden** (it could never do anything here); a session
already on the `/now-playing` route reads "now playing: unsupported on
this platform" (see below). If no deck uses `nowplaying`, no frame is
sent and the button stays in the default outlined state.

#### What the view shows

The chrome view is the same `mpris.yaml` deck, rendered with the
deck area replaced by the `nowplaying` widget. One row per
discovered player; a player that quits drops out of the list within
about a second. Each row is topped by an **app-name header** — the
player's human-readable name from the MPRIS root interface's `Identity`
(e.g. "Firefox", "VLC media player"), matching GNOME's media control —
and omitted entirely when the player publishes no `Identity`. Below the
header are three slots:

- **Art slot** (left) — the row's cover art when the daemon has
  `mpris:artUrl` to point at; the daemon proxies the image at
  `GET /mpris/<row-suffix>/art` (unauthenticated, same rationale as
  the VLC media widget's `/media/<id>/art`), so the phone never
  reads the host's cache or carries upstream credentials. A
  `file://` / `http(s)://` / `data:` URL is resolved server-side
  (other shapes / no URL fall back through the `DesktopEntry`
  brand icon to the generic Lucide `Disc` glyph). The cover is
  cache-busted per track, so the client fetches each new cover
  exactly once.
- **Title / subtitle** (centre) — `xesam:title` and `xesam:artist`
  from MPRIS `Metadata`. Unknown fields render as an em-dash.
- **Transport** (right) — previous / play-pause / next buttons. The
  play-pause icon follows `PlaybackStatus`; previous and next are
  present but become non-reactive when the underlying player reports
  `CanGoPrevious == false` / `CanGoNext == false`. Play-pause becomes
  non-reactive only when the action it would take isn't allowed:
  `CanPause == false` while playing, `CanPlay == false` while paused or
  stopped. A paused or stopped player that can play but not pause (a
  live stream) is sent `Play` rather than `PlayPause`, since the MPRIS
  spec has `PlayPause` fail when `CanPause` is false. The row's buttons
  act in place.
- **Progress line** (along the row's bottom edge) — a thin, passive
  bar showing how far into the track the player is. It appears only
  when the player reports a track length (`mpris:length > 0`), so a
  live stream gets no line. While playing, the phone moves it forward
  on its own between updates (`position + elapsed × rate`, capped at
  the track length) and snaps to each new update from the daemon.
  Some players forget the length for a moment: Firefox on YouTube, after
  any seek, sends the same track's metadata again without the length and
  reports position 0 until the next pause / play. When the length goes
  missing right after a seek (within a second of the player's `Seeked`
  signal), the daemon keeps the track's last length while the track (its
  MPRIS trackid, title and URL) stays the same, and ignores a position of
  0 meanwhile: the line keeps moving on from the last good position (the
  `Seeked` signal), so it doesn't vanish or jump to the start. A new
  track, the player sending a length again, or the line reaching the end
  of the kept length ends this. A live stream never had a length, so it
  still gets no line, and a length that goes missing with no seek (an ad
  before a live stream on the same page) is believed. The daemon only
  remembers a length it saw: if it starts (or restarts) while a Firefox
  tab is already past a seek, that row looks live (no line, LIVE, no
  ±10 s) until you pause and play it once in the browser.

The list shows when there are two or more players. With only one, the
view opens straight onto its [expanded player](#expanded-player), which
has its own play-pause, so a paused player can still be started from it.

A player that reports `CanControl == false` is **view-only**: its row
shows a small "view only" tag after the app name and every transport
button is non-reactive. It still opens the expanded player, which shows a
"view-only" banner with every control disabled. As with the other
capability flags, a player that doesn't report a flag keeps its controls
live. Nearly every player hard-codes these flags to true (see
[`docs/research/mpris-capabilities.md`](research/mpris-capabilities.md)),
so in practice this rarely changes what you see.

#### Expanded player

Tapping a row's app name, art or title opens a **full-screen player**
for that row (the bottom chrome stays). When there is only one player,
the now-playing view opens straight onto it. It shows a `‹ Players` back
button (left out when there is only one player: there's no list to go
back to) and the app name, big cover art (same proxy as the row), the
title and artist, an `Album · Track 3` line, a position scrubber, and a
larger transport: previous / back 10 s / play-pause / forward 10 s /
next. The two 10 s skips are **hidden** when the player reports no track
length (a live stream, or a page that doesn't say, like Disney+ in
Firefox), the same test as the scrubber's **● LIVE** tag below: without a
length the daemon can't aim the skip, and a live stream ignores it or
jumps to the live edge. A live player's transport is then just previous /
play-pause / next. With a length, the skips become non-reactive when the
player reports `CanSeek == false`; a player that doesn't report `CanSeek`
keeps them live. A skip is an absolute MPRIS `SetPosition` (current
position ± 10 s, kept inside the track), because YouTube's handler for a
relative `Seek` moves 5 s whatever it's asked; it falls back to `Seek`
only when the daemon doesn't know the position or length. If a page
doesn't react to the skips at all (Disney+ in Firefox handles no MPRIS
seeks), use its deck's keyboard shortcuts. The transport follows the same `CanControl` /
`CanPlay` / `CanPause` rules as the row, and a view-only player gets a
banner under the header.

- **Scrubber** — a slider with the elapsed time under its left end and
  the time remaining (`−1:04`) under its right. Drag it and let go: the
  phone sends **one** seek when you lift your finger, not a stream
  while you drag, and updates from the player don't move the thumb
  while your finger is on it. After you let go, the thumb stays where
  you dropped it until the player reports a position near it (or 3 s
  pass, in case the seek didn't take). Keyboard arrows seek one step
  per press. Between updates the thumb moves on its own, like the
  row's progress line.
- It appears only when the player reports a track length
  (`mpris:length > 0`). With no length — a live stream, or a player
  that doesn't say — the view shows a red **● LIVE** tag instead. This
  goes by the length, not `CanSeek`, because Firefox and mpv report
  `CanSeek == true` even for live streams. A player that reports
  `CanSeek == false` for a track with a length, or a view-only player
  (`CanControl == false`), gets the scrubber disabled: it still shows
  the position.

- The album / track line drops whichever part the player didn't
  publish, and disappears when it published neither. The album is
  MPRIS `xesam:album`; an empty one (Firefox and VLC send `""`) counts
  as none. The track number is `xesam:trackNumber`, or VLC's lower-case
  string `xesam:tracknumber` (`"3"` or `"3/12"`, both shown as
  `Track 3`); 0 (Rhythmbox's "unknown") or anything unparsable is
  hidden. Browsers and mpv never send a track number. The list rows
  don't show either.

Below the transport is a **volume slider** for that player's own
volume (MPRIS `Volume`), not the system volume. It shows only when the
player reports `Volume`, and never for browser players (Firefox, and
Chrome / Chromium and the other Chromium browsers): Chrome's value is a
constant and it ignores writes, and Firefox can't report a page's
volume and un-mutes the tab on a write. So a YouTube tab has no slider;
use the page's own control or the system volume. The slider follows
volume changes made in the player itself. On a view-only player
(`CanControl == false`) the slider is shown but disabled.

- The player follows its row by id, so track changes and play/pause
  update it live. If the player quits while open, the view drops back
  to the list within about a second, or to the other player's
  full-screen view if only one is left. The daemon notices the player
  leave the bus and sends one `media_state` for its row with
  `available: false`, and the client drops that row.
- `‹ Players` returns to the list. So does the **browser back button
  or Android's back gesture**: opening the player adds a history entry
  (same URL), so back closes the player first and a second back leaves
  the now-playing view. A lone player adds no entry, so one back leaves
  the view.
- Players coming and going don't pull the player out from under you.
  If a second player appears while the only one is on screen, it stays
  on screen and gains `‹ Players` (and a history entry), as if you had
  tapped it. If the player you opened is left as the only one, it
  loses `‹ Players` and its history entry.
- Leaving the now-playing view (chrome icon, `Escape`, another chrome
  view) and coming back shows the list (or the lone player), whether
  you return with the chrome icon or the back gesture.

**Speed.** Under the transport, a row of chips — `0.75×` `1×` `1.25×`
`1.5×` `2×` — sets the playback speed. The chip for the current speed
is highlighted, and it moves only when the player reports the new
speed back, so a player that ignores the change doesn't look changed.
The row shows only when the player publishes a real speed range (MPRIS
`MinimumRate` < `MaximumRate`), and only the chips inside that range.
In practice that means VLC and mpv. Firefox publishes no range, and
Chrome and Rhythmbox report a fixed 1×, so they get no chips. For web
apps, use the deck's own speed shortcuts instead. On a view-only
player the chips are shown but disabled.

**Bring to front.** The app name in the player's header is a button
(a pill with a monitor icon) that shows the player on the desktop. The
daemon tries two ways, in order:

1. **deckd's own window raise** — the same one the
   [running programs list](#running-programs-list-stage-2-of-the-switcher-design)
   uses (GNOME extension or KWin script). The daemon looks for the
   player's window in the open-windows list: by process id first (the
   MPRIS bus name's owner, when the extension reports window pids),
   then by the player's `DesktopEntry`, then by its bus name without
   the `.instance…` tail (`vlc.instance1234` → `vlc`), then by its
   `Identity` against the window's app name. Matching ignores case and
   a `.desktop` suffix. When several windows match, the one used most
   recently wins.
2. **MPRIS `Raise`** — only when no window matched (or the window raise
   failed) and the player reports `CanRaise`.

With neither, the app name stays plain text: the button only appears
while the daemon says it can raise the player (`can_raise` on the row's
`media_state`, re-checked every second, so it follows the window
opening and closing). On a view-only player the button is shown but
disabled, like the rest of its controls. Things to know:

- **Locked screen.** Like every other window raise, it is refused
  while the desktop is locked (the phone shows the lock view; the
  daemon answers `screen_locked`). `--allow-while-locked` lifts it.
- **Browsers** come forward as a whole: Firefox or Chrome raises its
  most recently used window, which may not be the window or tab that
  is playing.
- **MPRIS `Raise` is unreliable**, which is why it is only the
  fallback: Chrome, Spotify and mpv answer success and do nothing; on
  Wayland a compositor may only highlight the window, because MPRIS has
  no way to pass an activation token. VLC reports `CanRaise = false`,
  so without its window in the list it gets no button.
- **Window pids** need the GNOME extension at version 7 or later (or
  the current KWin script). An older one still works; matching just
  skips the pid step.
- **Which window when several match.** The extension lists windows
  focused first, then by last use (the same order as GNOME's alt-tab);
  the KWin script lists them focused first, then topmost first. Before
  GNOME extension version 7 and KWin script 1.1, only the focused
  window was in order and the rest came in stacking or creation order,
  so a browser could bring forward a window buried at the back.

The view's design is in
[docs/mockups/nowplaying-expanded.html](mockups/nowplaying-expanded.html)
(epic #225).

Tapping a transport button sends a typed `media_command` over the
existing WebSocket — `play-pause` / `next` / `previous` /
`seek-back` / `seek-forward` keyed by `mpris.<row-suffix>`. The daemon
routes the message to the right MPRIS bus name
(`org.mpris.MediaPlayer2.<suffix>`) and the right Player-interface
method (`PlayPause` / `Next` / `Previous`). The ±10 s skips are a
fixed step the daemon owns, so the wire commands stay value-less. The
daemon reads the player's current `Position` and sends an absolute
`SetPosition` clamped to the track, because MPRIS `Seek(offset)` isn't
delivered faithfully: YouTube steps 5 s whatever the offset, Chromium
drops it, and Firefox caps it at 10 s. When the player reports no
position or length (a live stream), it falls back to `Seek(∓10 s)`.

The scrubber reuses the VLC widget's value-bearing `media_command`:
`seek` with `value` = absolute seconds. For an `mpris.*` id the daemon
reads the player's properties fresh and sends one
`SetPosition(trackid, seconds × 10⁶)`, clamped to `[0, length]` (the
same rule as the 10 s skips: Rhythmbox turns a negative position into a
huge seek). Rhythmbox and Spotify publish `mpris:trackid` as a string
rather than an object path; deckd sends it as an object path either
way. A player with a position but no usable trackid (old Spotify builds
send a `spotify:track:` URI) gets `Seek` by the difference instead; if
that difference is zero the daemon sends nothing and shows no error.
Those same old Spotify builds report `Position` 0 wherever they are, so
the daemon never takes a difference from a zero position: a `Seek` from
a bogus 0 would land in the wrong place. A player with no usable
trackid and a zero or missing position gets a "can't jump to a
position" error toast with no Retry. If the daemon can't read the
player's properties at all (a busy player, a D-Bus timeout) the toast
says "couldn't read the player's position" and offers Retry. See
[docs/research/mpris-capabilities.md](research/mpris-capabilities.md)
for what each player supports.

A speed chip sends the VLC widget's value-bearing command —
`media_command` `rate` with a `value` — keyed by the row's id. The
daemon writes the Player's `Rate` property, clamped into the player's
`MinimumRate`..`MaximumRate` (read fresh, or from the last known state
if that read fails), so it never writes 0, which MPRIS treats as Pause.
A player without a usable range is never written to: the phone gets a
"can't change speed" notice (no Retry) instead. `media_state` carries
the range as `minimum_rate` / `maximum_rate`, and `GET /mpris/players`
shows them too.

**How per-player volume works.** The row's `media_state` carries
`volume` 0–100, the same field the VLC widget uses: MPRIS `Volume`
(1.0 = full) × 100, rounded. VLC reports its stream volume, which can go
above 1.0; that shows as 100. Dragging the slider sends the existing
`media_command` `volume` with a `value` (at most ~10 a second while the
finger moves, and always the last value). The daemon writes
`Volume = value / 100`, clamped to 0–1 (mpv silently ignores a value
outside that range), then reads `Volume` back and sends what the player
actually did. Several players reply OK and change nothing, so the reply
is not trusted. The slider holds the value you picked until the daemon
confirms it, or for 1.5 s, then shows the daemon's value. A change made
in the player arrives as a `PropertiesChanged` signal and moves the
slider. The daemon decides the browser rule from the bus name
(`org.mpris.MediaPlayer2.firefox.*` / `.chromium.*`): those rows never
carry a `volume`, and a `volume` command for one is dropped without
touching D-Bus. `GET /mpris/players` shows each row's `volume` for
checking a player by hand.

**Where the progress line comes from.** Each row's `media_state` carries
`position` and `duration` in seconds (MPRIS `Position` and
`mpris:length`, both microseconds) and `rate` (`Rate`). A missing,
zero or negative length means "unknown" (mpv omits it, VLC sends −1 and
Rhythmbox 0 for streams, and Chromium sends a huge sentinel for live
media). A rate of 0 is ignored too, since Firefox reports it while
paused; `PlaybackStatus` alone decides paused vs playing. MPRIS never
announces `Position` changes, so the daemon re-reads it on every
play/pause, track or rate change, takes the microsecond position a
`Seeked` signal carries (browsers send one on play/pause and rate
changes as well as real seeks), and re-reads it every 5 s while a player
is playing, because Spotify's `Seeked` is unconfirmed. Each re-read
gives up after 1 s, so a player that is frozen but still on the bus
loses its progress line (until the next try) instead of stalling the
other rows. Firefox and
Rhythmbox round `Position` to whole seconds, so their line can lag by up
to a second until the next `Seeked`. Every frame leaves the daemon with
the position as of the moment it is sent, and `GET /mpris/players` shows
the same `position` / `duration` / `rate` for checking a player by hand.

The view persists across focus changes until cleared — a user who
tapped the icon wants the now-playing view to stay put even if they
alt-tab to a different app. `clear_view` (the second tap on the chrome
icon, or the session ending) is the only way out.

#### Configuration knobs

The `nowplaying` widget has one optional knob:

```yaml
- id: browser
  kind: nowplaying
  size: [4, 2]
  empty_state: show         # or "hide"
```

- `empty_state: show` (default) — when no players exist, render a
  single "Nothing playing" row so the chrome icon is still
  reachable. `hide` collapses the cell so a deck that depends on
  the surface can drop the cell entirely.

The knob governs the *transient* empty state — "nothing is playing
right now," which the user can change. It does not apply when the host
can't run MPRIS at all: there the daemon sends `supported: false` on
the `chrome_media` frame and the view says **"now playing: unsupported
on this platform"** regardless of `empty_state`, because collapsing to
a blank screen would answer the user's question with silence. The same
frame carries `available: false`, so the chrome `now playing` button is
hidden; the message is what a session already on `/now-playing` (a
bookmark, or a reload) sees. macOS is
the case today (no session bus, and no `[dbus]` extra —
[#56](https://github.com/jonocodes/deckd/issues/56)); so is Linux
without the `[dbus]` extra.

Row order is the order the session bus's `org.freedesktop.DBus.ListNames`
reply reports the players — the same order GNOME Shell's quick-settings
media widget surfaces, so the two surfaces line up on the same desktop
session. There is no per-widget ordering knob (issue #58).

#### Player discovery

The daemon enumerates every bus name matching
`org.mpris.MediaPlayer2.*` on the session D-Bus at startup, gated on
the deck actually containing a `nowplaying` widget — users who
don't enable the feature don't pay the bus-connect cost. Two
exclusions:

- `org.mpris.MediaPlayer2.playerctld` — the MPRIS multiplexer
  forwards commands to other players but exposes itself on the bus
  too. Including it would create a duplicate row the user has no
  way to remove. It's filtered out by suffix.
- Malformed suffixes (empty, non-ASCII, control characters) are
  silently dropped at the bus-name parser so a misbehaving player
  doesn't poison the row set.

The bus is monitored live: `NameOwnerChanged` signals add / remove
rows as players come and go (a bus-name handoff is treated as
remove-then-add so the new owner's metadata is rebuilt cleanly),
and `PropertiesChanged` signals update each row's cached state
without a fresh `Properties.GetAll` round-trip. The view reflects
the bus, not a snapshot.

The forwarded state subset is the documented one: `PlaybackStatus`,
`xesam:title`, `xesam:artist`, `xesam:album` and the track number
(`album` / `track_number`, see [Expanded player](#expanded-player)),
`mpris:artUrl` (hashed into a stable
`art_token` the client stamps on the cover-art proxy, see [Album
art](#album-art)), `DesktopEntry`, `CanGoNext`, `CanGoPrevious`,
`CanSeek`, `CanControl`, `CanPlay`, `CanPause` from
the Player interface, plus `Identity` (the `app_name` header) from
the root `org.mpris.MediaPlayer2` interface — a separate `GetAll`
fetched once per player and cached, since the name is stable for a
bus name. Other Player-interface properties the daemon sees are
ignored so a future contributor adding new state slots knows the
subset is intentional.

`a{sv}` bodies (both the `GetAll` reply and the live `PropertiesChanged`
`changed` dict) arrive with every value boxed in a `dbus_fast` `Variant`
— and `Metadata` is a `Variant` wrapping a nested `a{sv}` — so the
backend unwraps them recursively before the property mappers run.
Skipping this silently drops every field (the `isinstance` checks fail)
and crashes the signal path on the unhashable `Variant`.

The media pump broadcasts a row only when its state *changes*, against a
single `last` cache shared by all sessions. That's fine for the VLC
`media` widget — its `position` ticks every second, so every poll is a
change and late-joining clients catch up within a second — but MPRIS
state is static while a track plays the same, so a session that connects
after the last change would never receive the existing players. The
daemon closes that gap by replaying a per-session **snapshot** of the
current MPRIS rows on connect and on `select_view` (see
`Server.push_media_snapshot`), so a reload or a second client shows the
players immediately instead of "no players detected".

#### Album art

The view shows a real cover in the row's art slot when the
player's `Metadata.mpris:artUrl` is set, and falls back to the
`DesktopEntry`-mapped brand icon or the `Disc` glyph otherwise.
Because the phone can't reach the host's local art cache and has
no way to carry upstream credentials, the daemon proxies the image
at `GET /mpris/<row-suffix>/art` — unauthenticated, same rationale
as the VLC media widget's `/media/<id>/art` (art is low-value, an
`<img>` tag can't carry the password header, and the URL the proxy
serves is always the exact one the row's current metadata reported,
so the endpoint can't be redirected to an arbitrary path). The URL
is cache-busted per track (`?token=<art_token>`), so the browser
fetches each cover exactly once.

The proxy supports the three `mpris:artUrl` shapes real players
publish:

- `file://…` — a local cache file (Firefox, Chromium, Spotify
  write cover art to `~/.cache` or `/tmp`; the daemon reads it).
- `http://…` / `https://…` — a remote cover URL (some players
  point at a CDN); the daemon fetches it server-side so the phone
  needs no outbound network or credentials.
- `data:image/…;base64,…` — an inline cover (rare, but it sidesteps
  the cache-file race); the daemon decodes the base64 payload.

Anything else (a non-ASCII scheme like `smb://`, a malformed `data:`
URL, no artUrl at all) leaves `art_token` null and the row falls
back to the brand icon / `Disc` glyph. Downscaling / thumbnailing
is out of scope for v1; the daemon streams the image as-is.

#### Coexistence with the VLC media widget

The two are independent features. The VLC `media` widget is per-VLC:
it lives in the VLC deck, polls VLC's local HTTP interface for
playback state, and routes commands through VLC's HTTP API. The
MPRIS browser is per-host: it lives in the chrome view, watches the
session D-Bus for every media player, and routes commands through
the standard MPRIS Player-interface methods. The shared wire message
is the `media_command` you already saw in the previous section; the
daemon's dispatch routes `mpris.*` ids to the MPRIS backend and
everything else to the VLC handler. Adding one feature doesn't
affect the other.

A user who has both sees the VLC `media` widget in the VLC deck
(with VLC's keyboard or HTTP-based transport) and the MPRIS
now-playing surface in the chrome view (with per-player MPRIS
transport), side by side and not interfering.

#### Future follow-ups

- **Raise from the list** — the GNOME 50 media widget calls MPRIS
  `Raise` when a card is tapped. In deckd a row tap opens the expanded
  player, whose header app name does the raise (#233, above).

See ADR-0008 for the chrome-view carve-out (the `select_view` /
`clear_view` mechanism, the `view` field on `DeckMessage`, and how
the new general mechanism positions future chrome-shaped views).

### Running programs list (stage 2 of the switcher design)

A second chrome view lists the host's currently-open windows. Tap
the new deck-grid icon in the bottom chrome strip and the focused
app's deck is replaced with a list of every window the platform
backend can enumerate — labeled by the deck the window would match
against (`firefox.yaml` → row reads "Firefox", with the Simple Icons
firefox glyph), and falling back to the raw `wm_class` (or
`gtk_application_id`, then `title` last resort) on a default-fallback
row. Default-fallback rows render with a placeholder glyph rather
than a brand icon: a generic "terminal" Lucide glyph on every xterm
would imply every xterm is the same xterm, and the list is
per-window precisely so they're not.

Stage 2 ships display-only — tapping a row is wired but ignored;
stage 3 (a follow-up ticket) raises the window. The list reflects
global reality regardless of which view a session has pinned, so
switching into the view is instant (no spinner, no
`select_view` round-trip).

#### How to enable it

The shipped `decks/windows.yaml` is the deck the chrome view
pins to:

```yaml
match: [windows]
display_name: Windows
jogstrip: false
widgets: []
```

The platform backend advertises `watch_windows` in its
`capabilities()`; today's GNOME Shell extension ships a
`ListWindows()` method on the `org.deckd.Focus` interface that the
daemon polls at ~100ms, and macOS ships the same surface via Quartz
`CGWindowList` (#135), keeping only windows whose app is a regular
(Dock) app or a non-Apple menu-bar app, so macOS's own agents never
show up as rows. Backends that can't enumerate (X11, headless)
don't advertise the capability — the chrome icon stays rendered (the
affordance is discoverable for users on a platform that ships it
later) but tapping it shows the "running programs: unsupported on
this platform" empty state, mirroring the now-playing surface's
"Nothing playing" placeholder.

#### What the view shows

- **No `running_windows` frame yet**: the unsupported empty state.
- **Empty snapshot**: "no running programs" — distinguishes "the
  platform can enumerate but the desktop is idle" from "the platform
  can't enumerate".
- **Non-empty snapshot**: one row per window. The label is the
  matched deck's `display_name` (or the deck id when
  `display_name` is absent). The icon rides from the matched deck
  when present and is `null` on the default-fallback path.

The `icon_for_window` helper re-derives on every push (no cache), so
a deck reload (`POST /reload`) takes effect on the next snapshot
with no invalidation logic.

