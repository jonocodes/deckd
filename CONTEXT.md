# deckd

An app-aware touch control surface for the desktop (Linux and macOS). A daemon watches the focused application and pushes decks to a browser-based client that renders touch controls and sends back semantic events.

## Language

### UI structure

**Deck**:
The per-app configuration of what to show on the client surface: an ordered list of widgets plus the chrome identity (ADR-0007). Defined in a YAML file and shown when its match patterns fit the focused app or site; one deck is the default fallback.

**Deck id**:
A deck's stable name: the name of its file without the extension (`apple-tv`). Independent of what the deck shows for (ADR-0016).
_Avoid_: primary match token, match[0]

**Match pattern**:
One entry in a deck's `match:` list: an app identity (`firefox`) or a website title glob (`title:*YouTube*`). A deck shows when any of its patterns fits.
_Avoid_: match token

**Widget**:
A single interactive element in a deck. The kinds are the `Widget.kind` values in `daemon/deckd/decks.py`. A media widget is a composite surface with internal playback, position, volume, and metadata controls.
_Avoid_: control, element, tile

**Reflow**:
How the client turns a deck's ordered widget list into a grid (ADR-0011). Recomputed live from the measured area on every resize and orientation change. Three stages: **capacity** (how many cells are visible at the user's minimum button size), **shape** (the row count that makes cells largest, which fixes the column count and cell size), and **distribution** (rows fill to the column count, the remainder landing in the bottom row). There are no authored coordinates and no transpose.
_Avoid_: layout pass, packing, tiling

**Cell**:
One square slot in the reflowed grid. A widget occupies one cell by default, or `size: [w, h]` cells. Cell size is *derived* from the viewport — never authored in deck YAML, and not set directly by any setting.
_Avoid_: tile, square, grid item

**Capacity**:
How many whole cells the current area holds at the user's minimum button size. Under `clip` the deck is trimmed to it, so trailing widgets can be hidden; under `shrink-to-fit` it is never consulted.
_Avoid_: budget, limit, max widgets

**Chrome**:
The persistent UI shell that surrounds every deck. Consists of a bottom strip (app badge, connection indicator, and buttons that switch the main area to other views such as manual control, now playing and running programs) and a right-side jogstrip. Chrome is always visible; decks render in the remaining space. The right-side jogstrip can be disabled per-deck with `jogstrip: false`. The bottom strip's app badge optionally carries a `display_name`, a `theme` colour, and an `icon` (ADR-0007) the daemon relays opaquely from the active deck.
_Avoid_: global bar, status bar, toolbar

**Chrome view**:
A full-bleed panel that replaces the deck area when a client opens it from the bottom chrome: manual control, now playing, running programs, settings, the deck editor. The pin is per client — other clients keep following focus — and lasts until the client leaves the view. Views the daemon serves are backed by a synthetic deck addressed by name (`mpris`, `windows`) rather than by a focused app (ADR-0008).
_Avoid_: mode, page, overlay, screen

**Now playing**:
The chrome view listing every media player the host exposes over MPRIS, with per-player transport, and a full-screen player for one. Host-wide and independent of focus; enabled by a deck containing a `nowplaying` widget; Linux only. Not the VLC **media widget**, which is per-VLC and lives in the VLC deck.
_Avoid_: MPRIS browser, media browser, media view

**Running programs**:
The chrome view listing the host's open windows, each labelled by the deck it would match; tapping a row raises that window. Needs a backend that can enumerate windows (`watch_windows`).
_Avoid_: switcher, window list, task list

**App badge**:
The branded app-identity pill in the bottom chrome: optional icon + human-readable display name, optionally tinted by a theme colour. Built from the deck's `display_name` / `theme` / `icon` top-level fields, relayed verbatim by the daemon (ADR-0007). Falls back to the raw match token (`app`) and an un-tinted pill when the deck omits them.
_Avoid_: app label, app indicator, brand strip

**Manual control mode**:
A global chrome mode that replaces the deck area with a single combined surface — a trackpad for cursor movement plus a keyboard passthrough for typing into the currently-focused desktop app via the phone's own IME. Both live at the same time: dragging on the trackpad moves the cursor while the IME is open, and tapping the strip's keyboard-icon toggle raises/dismisses the soft keyboard. The strip at the top of the surface also hosts the few keys mobile IMEs can't produce (Esc, Tab, arrows). Literal glyphs travel as `type` messages, named keys as `key` messages. Injection is ASCII-only under a US-layout assumption, lands on whatever window holds desktop focus, and the daemon drops it while its own client window is focused (feedback-loop guard). Not app-specific.
_Avoid_: cursor mode, mouse mode, virtual keyboard, on-screen keyboard, IME forwarding

### Widget kinds

**Button**:
A widget that fires a single action on tap.

**Control** (of a button):
The app toggle a button mirrors, named by a glob over the labels the app publishes on the accessibility bus (`control: "Pencil Tool*"`). The button is **lit** while that toggle is checked (ADR-0015).
_Avoid_: binding, sync target

**Face**:
What a button shows and does: label, icon, colour and action. A button with **variants** has several faces for one app slot; the daemon picks the one the app has on screen and sends it in a `widget_state` frame.
_Avoid_: mode, skin, alternate

**JogStrip**:
A widget for high-resolution relative scroll input. The user drags a finger; the daemon emits `REL_WHEEL_HI_RES` deltas via uinput. Release with velocity triggers momentum (daemon-side decay).
_Avoid_: scroll strip, slider

**Trackpad**:
The relative-pointer surface in manual control mode. Finger movement maps to `REL_X`/`REL_Y` deltas. Supports tap (left click), two-finger tap (right click), and tap-and-a-half drag lock.
_Avoid_: touchpad, pad widget

### Actions

**Action**:
What the daemon does when a widget is activated: a keystroke, a subprocess, a D-Bus call, an AppleScript, opening a URL, typing text, and so on. Each kind of action (the primitive recorded when it runs) is an entry in `ACTION_KINDS` in `daemon/deckd/actions.py`; its YAML key is a field of `Action` in `daemon/deckd/decks.py`. Nothing app-specific is ever hard-coded; all behavior lives in config.
_Avoid_: command, handler, binding

**Macro**:
An ordered list of action steps (plus `delay` steps) that one press runs in sequence. Stops at the first failing step unless `continue_on_error` is set.
_Avoid_: script, sequence, chain

**Confirm**:
`confirm: true` on a button or macro: the daemon withholds the press and runs it only once the client confirms; an unanswered prompt expires and the action is dropped. Opt-in, and a guard against accidental taps — not access control.
_Avoid_: dangerous mode, safety lock, guard

### App identity

**AppInfo**:
The identity of the currently focused application as reported by the platform backend: `app_id` (Wayland-native), `wm_class` (XWayland), `title`, `pid`. Used to select the matching deck.
_Avoid_: window info, focus info, app context

**Match**:
The list of identity strings (`app_id` / `wm_class`, or `title:` globs for web apps) in a deck's YAML that determine which focused app activates that deck. The daemon falls back to the `default` deck when no match is found.
_Avoid_: trigger, selector, rule

### System boundary

**Platform backend**:
The OS-specific implementation of focus watching, window listing and raising, and session state (`PlatformBackend` in `daemon/deckd/platform.py`; one `platform_*.py` per desktop). Input injection is separate, in the input sinks (`daemon/deckd/input.py`, `input_macos.py`). New platforms slot in without touching the rest of the daemon.
_Avoid_: OS adapter, backend driver

**Client**:
Any process that connects to the daemon over WebSocket and renders a deck. Currently: the web app (phone/tablet browser). Future: ESP32 hardware client. The daemon is agnostic to which client type is connected.
_Avoid_: frontend, app, device

**Bind**:
The set of network addresses the daemon's HTTP/WS surface listens on. Configured via the repeatable `--bind ADDR` CLI flag (or the `bind = [...]` home-manager option; the NixOS module only mirrors `port` for the firewall). Each entry is either a literal IPv4/IPv6 address or `iface:<name>`, which expands to every usable IP on the named interface. The default is `["127.0.0.1", "::1"]` — localhost only on both stacks, so a fresh install is reachable from the host machine but invisible on the LAN. The resolved bind list is exposed on `GET /health` and `GET /diag` as `bind`, `addresses`, and `url`. See ADR-0009.
_Avoid_: host, listen address, exposed interface

**Pairing URL**:
The single `http://<bind-host>:<port>/` URL a phone types into its browser to reach the daemon. Surfaced as the `url` field on `/health` and `/diag`, and prepended above the JSON body of `deckctl status`. Prefers IPv4 over IPv6 so a phone on a typical home LAN doesn't get a `http://[::1]:.../` link it can't resolve. A non-loopback bind beats a loopback one. A wildcard bind (`0.0.0.0` / `::`) is never shown as-is: the URL uses a LAN address of the same family (the default route's source address, else one the hostname resolves to), or that family's loopback if there isn't one. The password gate still has to be cleared by every non-localhost client; the pairing URL is a convenience, not a bypass.
_Avoid_: connection URL, daemon URL

**Health issue**:
Something the daemon knows is wrong on the host that makes input fail silently, today a missing OS permission (macOS Accessibility, or Automation of System Events). Reported by the platform backend (from proactive checks plus refusals seen at action time), pushed to every client as a `health` frame (full list on change; an empty list means healthy), shown as a banner above the grid, and listed under `/diag`'s `health` block. Not the same as `GET /health` (host identity) or `focus.healthy` (is context switching working). An action the OS refuses for the same cause also gets an **Action error**.
_Avoid_: warning, alert, permission error

**Action error**:
The daemon's reply to one session when the OS refused an action that session triggered, today a macOS key press blocked for want of Accessibility or Automation (`reason: "permission_denied"`). Sent as an `action_error` frame to the requesting session only, shown as a toast, recorded as `outcome="permission_denied"` in `/actions/recent` and `/metrics`. Its `issue_id` names the **Health issue** that carries the fix steps.
_Avoid_: permission error, failure toast

### Session screen state

**Screen locked**:
The desktop session requires credentials (GNOME lock, `loginctl lock-session` — detected via the `login1` session's `LockedHint`; on macOS the lock screen or another user at the console after a fast user switch — `CGSSessionScreenIsLocked` / `kCGSSessionOnConsoleKey` from `CGSessionCopyCurrentDictionary`). The client renders the full lock takeover over focus-targeting surfaces, the app badge reads "Screen locked", and the daemon **refuses** presses, key/type injection, jog/trackpad input, and window raising (with an `error` frame, reason `screen_locked`, recorded as `lock_dropped`). Now playing, settings, and the deck editor keep working. Not the same state as the deckd password gate.
_Avoid_: sign-in, login gate, password screen

**Sign-in needed**:
The deckd *client-auth* state: an `unauthorized` socket — the user has to type the deckd shared password. The connection status label and aria-live copy. Reserved wording: "locked" belongs to the session state below, never to the password gate.
_Avoid_: locked, screen locked, auth screen

**Screen blanked**:
The session isn't on the screen (GNOME screen blank; on macOS, every online display asleep — `CGDisplayIsAsleep`). Detection and *policy* are deliberately separate: blanking alone (`org.gnome.ScreenSaver.GetActive`) with Automatic Screen Lock off keeps input **enabled** — a press wakes the machine, exactly like poking a real keyboard. Only the soft "Screen asleep — press anything to wake" banner shows. Blanked **and** locked is the lock takeover.
_Avoid_: screen off, standby, sleep
