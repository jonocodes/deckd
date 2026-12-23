# Platform feature parity

deckd runs one daemon against several desktop platforms, each with a different
focus/enumeration mechanism and input-injection path. This doc is the single
reconciled view of **what works where** — the source of truth is the code
(`PlatformBackend.capabilities()` in `daemon/deckd/platform.py` and the
injection sinks in `daemon/deckd/input.py` / `daemon/deckd/platform_macos.py`);
this table exists to make drift between backends visible at a glance.

> Keep this in sync when a backend gains or loses a capability. If a row here
> disagrees with `capabilities()`, the code wins — and that disagreement is a
> bug (it's how #133 was found). `tests/test_platform_parity.py` enforces
> the rows for the flags it gates (its `_GATED_CAPABILITIES`): today the
> four compositor-axis rows (`watch_active_app`, `watch_windows`,
> `raise_window`, `raise_app`) and the session-state pair (`session_lock`,
> `session_blank`, #160). It parses this table and asserts each of those
> rows matches every backend's `capabilities()` — so drift fails CI
> (#136). A row is checked when its label names a gated flag in
> backticks; every other row is informational.

## Capability matrix

| Capability | GNOME (Wayland) | KDE Plasma (Wayland) | X11 (generic) | macOS |
|---|---|---|---|---|
| Focus detection (`watch_active_app`) | ✓ GNOME Shell extension over `org.deckd.Focus` | ✓ KWin script pushes into daemon-owned cache (#31) | ✓ `xdotool` poll | ✓ `osascript` + System Events |
| Window enumeration (`watch_windows`) | ✓ extension `ListWindows` | ✓ KWin script pushes `UpdateWindowList` → daemon `ListWindows` (#133) | ✗ | ✓ Quartz `CGWindowList` — on-screen windows only (none minimised or on another Space), topmost-first stacking order, carries the owner `pid`; system agent windows (TCC prompts, Control Center, …) are filtered out; rows label by app name (titles need Screen Recording) |
| Raise window (`raise_window`) | ✓ extension `RaiseWindow` (#127) | ✓ daemon enqueues → KWin script `QTimer`-polls `DrainPendingRaises`, sets `workspace.activeWindow` (#133) | ✗ | ✓ AppKit + Accessibility (AX half needs the grant) |
| Window row → deck match (icon / display name) | ✓ `wm_class` matches the deck token | ✓ `resourceClass` → `wm_class`, `desktopFileName` → `sandboxed_app_id` (#133) | n/a | ✓ identity matching is case-insensitive (#140), so `CGWindowList`'s `Firefox` matches the `firefox` token |
| Raise app (`raise_app`, the `raise:` action) | ✓ extension `RaiseApp` (#137) | ✓ daemon matches identity in its cached list, enqueues the winner (#133) | ✗ | ✓ matches localized name / bundle id / executable among regular apps, `NSRunningApplication` activate — no Accessibility needed; whole app comes forward, not a specific window |
| Session lock awareness (`session_lock`) | ✓ `login1` session `LockedHint` (system bus, cross-DE signal) | ✗ follow-up — plugs into the `watch_session_state` seam | ✗ | ✓ Quartz `CGSessionCopyCurrentDictionary` poll: `CGSSessionScreenIsLocked`, or another user at the console (fast user switch) — no permission grant ([#161](https://github.com/jonocodes/deckd/issues/161)). Read live on a locked Mac 2026-12-20 (macOS 26.6.2); the unlock transition is unverified |
| Session blank awareness (`session_blank`) | ✓ `org.gnome.ScreenSaver.GetActive` poll | ✗ (`org.freedesktop.ScreenSaver` would be the source — follow-up) | ✗ | ✓ display sleep: every online display `CGDisplayIsAsleep` (#161, #26). A screensaver over an awake display isn't detected. Read live 2026-12-20 (display asleep); the wake transition is unverified |
| MPRIS media (chrome media icon + `nowplaying`) | ✓ session-bus MPRIS | ✓ | ✓ | ✗ — no session bus, and `setup-macos` skips the `[dbus]` extra; with a `nowplaying` deck loaded the daemon sends `chrome_media {available: false, supported: false}`, so the chrome `now playing` button is hidden and the `/now-playing` route says "unsupported on this platform". A MediaRemote-based equivalent is [#56](https://github.com/jonocodes/deckd/issues/56) |
| App state on buttons (`control:` / `variants:`, ADR-0015) | ✓ AT-SPI accessibility bus | ✓ AT-SPI (same bus; unverified on hardware) | ✓ AT-SPI (needs an a11y bus in the session; unverified) | ✗ — GTK apps such as GIMP don't expose widgets to the macOS accessibility API; the deck is static |
| `media` widget (VLC HTTP backend) | ✓ | ✓ | ✓ | ◑ unverified — plain HTTP to VLC's web interface, no platform-specific path |
| `dbus:` action | ✓ | ✓ | ✓ | ✗ — a Mac has no GNOME/KDE services to call |
| Typed text (`text:`, #81) | ✓ simulate via `uinput`; paste via `wl-copy` / `xclip` / `xsel` + Ctrl+V | ✓ same | ✓ same | ◑ unverified on hardware — simulate is one `osascript keystroke` per character; paste is `pbcopy` + Cmd+V |
| Run AppleScript (`applescript:`) | ✗ | ✗ | ✗ | ✓ `osascript`; a refused Automation grant toasts on the phone |
| Open a URL (`url:`) | ✓ `xdg-open` (or `gio open`) | ✓ `xdg-open` (or `gio open`) | ✓ `xdg-open` (or `gio open`) | ✓ `open` |
| Open a terminal (`terminal: true`) | ✓ `$TERMINAL`, else the first of `foot` / `kitty` / `gnome-terminal` / `konsole` / `alacritty` on `PATH` | ✓ same | ✓ same | ◑ only when `$TERMINAL` resolves on `PATH` or one of the Linux candidates (in practice `kitty` / `alacritty`) is on `PATH`; Terminal.app and iTerm aren't candidates |
| App icons from the host (`icon: {source: desktop}`, #187) | ✓ XDG `.desktop` entries + `hicolor` theme | ✓ same | ✓ same | ✓ bundle id → `.app` → `.icns`, plus any XDG `.desktop` entries |
| Key injection — printable | ✓ `uinput` (evdev) | ✓ `uinput` | ✓ `uinput` | ✓ `osascript keystroke` |
| Key injection — non-printable / special | ✓ `uinput` | ✓ `uinput` | ✓ `uinput` | ◑ partial — `osascript key code` map |
| Combo modifiers | ✓ `uinput`; `primary` = Ctrl (#251) | ✓ `uinput`; `primary` = Ctrl (#251) | ✓ `uinput`; `primary` = Ctrl (#251) | ✓ `using {command down}`; `super` = Cmd, `alt` = Option, `primary` = Cmd (#251) |
| Pointer relative motion | ✓ `uinput` | ✓ `uinput` | ✓ `uinput` | ✓ Quartz CG event |
| Mouse click (left/right) | ✓ `uinput` | ✓ `uinput` | ✓ `uinput` | ✓ Quartz CG event |
| Mouse drag (held button) | ✓ `uinput` | ✓ `uinput` | ✓ `uinput` | ✓ Quartz `LeftMouseDragged` |
| Scroll (jogstrip) | ✓ `uinput` | ✓ `uinput` | ✓ `uinput` | ◑ Quartz scroll-wheel event — drag scrolls, momentum is quantised away ([#143](https://github.com/jonocodes/deckd/issues/143)) |
| OS-permission health banner (#195 / #196) | ✗ — an unusable `/dev/uinput` isn't reported yet ([#197](https://github.com/jonocodes/deckd/issues/197)) | ✗ (#197) | ✗ (#197) | ✓ banner while Accessibility or Automation (System Events) is missing; a refused key press toasts `action_error` |
| Packaged install | ✓ AppImage + tarball ([#168](https://github.com/jonocodes/deckd/issues/168)) | ✓ AppImage + tarball (#168) | ✓ AppImage + tarball (#168) | ✓ self-contained `deckd.app` in a DMG ([#165](https://github.com/jonocodes/deckd/issues/165)) |

Legend: ✓ works · ◑ partial · ✗ not available.

The X11 column covers any X11 session, GNOME on Xorg included:
`default_backend()` picks `X11FocusBackend` whenever
`XDG_SESSION_TYPE=x11`, before it checks for KDE or GNOME. The GNOME and
KDE columns are Wayland sessions only.

## Verification status

A ✓ in the matrix means *the code advertises and implements it*. That is not
the same as *someone watched it work*, and the difference is where the bugs
live (#133 and the GNOME `ListWindows` bug both passed every test). Rows carry
one of three evidence levels:

- **machine-verified** — driven end-to-end against a live daemon and asserted
  programmatically.
- **human-observed** — a human used it on a real desktop and reported what
  they saw. Weaker than machine-verified, stronger than nothing.
- **unverified** — implemented, typechecked, unit-tested; nobody has watched
  it on hardware.

**macOS, hand-tested 2026-12-22 (macOS 26.6.2, Apple Silicon; unlocked,
source daemon with Accessibility and Automation granted, phone over the LAN):**

| row | evidence | note |
|---|---|---|
| Session lock (`session_lock`, #269) | human-observed | Ctrl+Cmd+Q flipped the phone to "Screen locked" immediately; unlocking brought the deck back immediately. Display sleep without a lock (`session_blank`) not checked |
| Window row → deck match | human-observed | both Firefox rows in the switcher showed the Firefox icon; apps without a deck showed none ([#140](https://github.com/jonocodes/deckd/issues/140), closed) |
| Raise window | human-observed + machine-verified | with two Firefox windows, tapping either row brought that exact window forward; no `raise_window declined` across five switcher sessions. Before [#275](https://github.com/jonocodes/deckd/pull/275) every raise was declined (the app came forward, never the tapped window) |
| Raise app (`raise:`, #271) | human-observed | `raise: thunderbird` and `raise: Firefox` brought each app forward; `raise: calculator` with Calculator not running did nothing |
| `applescript:` action (#268) | human-observed | `display notification`, `tell application "Finder"` and `tell application "Music" to playpause` all ran from the phone, each after the one-time Automation prompt. A source daemon's prompt names the app that launched it (here Paseo), not deckd |
| `icon: {source: desktop}` (#267) | human-observed | Thunderbird, Firefox, Calculator and Music bundle-id icons rendered on the phone; the editor's Apps tab picked the native Thunderbird icon. Finder (in `/System/Library/CoreServices`) isn't scanned |
| Now playing (#270) | human-observed | with Apple Music playing, the bottom bar showed no now-playing button: the designed unsupported state ([#56](https://github.com/jonocodes/deckd/issues/56)) |
| Pinned deck presses (`?deck=`, #276) | human-observed | buttons on a `?deck=` pinned deck ran their actions; before #276 every press logged `press for unknown widget` |

**macOS, checked 2026-12-20 (macOS 26.6.2, Apple Silicon; screen locked,
daemon run from a process tree without Accessibility):**

| row | evidence | note |
|---|---|---|
| Focus detection | machine-verified, app name only | the window title needs Accessibility, so it was `None` here (see the grant table below) |
| Window enumeration | machine-verified | a 7-row `running_windows` frame over a live daemon WebSocket |
| Window row → deck match | machine-verified over a live daemon WebSocket | row `{"window_id":"9755","label":"Firefox","icon":{"source":"simple-icons","name":"firefox"}}`: the `Firefox` row now resolves to the `firefox` deck. A human still has to look at the switcher UI ([#140](https://github.com/jonocodes/deckd/issues/140)) |
| Raise window | not re-verified | locked screen: `activateWithOptions_` returned `True` but focus didn't move, and the AX half failed `-25211` without the grant |

The input rows were not re-run; they still date from 2026-08-06 on macOS
15.6.1 (below).

**macOS, last checked 2026-08-06 (macOS 15.6.1, Apple Silicon):**

| row | evidence | note |
|---|---|---|
| Focus detection | machine-verified | `/diag` reports app + title |
| Window enumeration | machine + human | 8 windows over a live `running_windows` frame; human confirms the switcher list renders |
| Window row → deck match | unit-tested; **unverified on hardware** ([#140](https://github.com/jonocodes/deckd/issues/140)) | was broken (`Firefox` row never matched the `firefox` token; `icon: null` seen live 2026-08-06); matcher is now case-insensitive but nobody has re-read a `running_windows` frame on a Mac to confirm the row carries the icon (superseded 2026-12-20, see above) |
| Raise window | machine-verified | raised Firefox, confirmed focus moved, restored. Matching the *specific* window was broken until 2026-12-22: `kAXWindowNumberAttribute` doesn't exist, so every raise was declined after the app came forward. It now uses `_AXUIElementGetWindow`, machine-verified on macOS 26.6.2 |
| Pointer / drag | machine-verified | exact deltas read back off the cursor; drag lock produced 1 `mousedown`, 5 held moves, 1 `mouseup` in a browser echo page |
| Click (left / right) | machine-verified | `click` / `contextmenu` fired at the exact injected coordinates (#141) |
| Scroll (jogstrip) — drag phase | machine-verified | `scrollTop` moved on the element under the cursor; 120 hi-res units = one detent, symmetric both directions |
| Scroll (jogstrip) — momentum | **broken** ([#143](https://github.com/jonocodes/deckd/issues/143)) | daemon decay runs, but a flick's travel (~66 units) is under one line detent, so nothing reaches the app |
| Key injection (printable / combos / special) | machine-verified | `type` → textarea; `super+t`/`super+w` opened and closed a tab; `super+[`/`super+]` navigated back/forward; Esc, arrows, Enter, F-key, Tab all delivered (#141) |
| Manual control (phone IME round-trip) | **unverified** ([#141](https://github.com/jonocodes/deckd/issues/141)) | the wire-level `type` / `key` paths pass; typing on the phone's own IME still needs a human |
| Now playing (MPRIS) | machine-verified unsupported (2026-12-20, macOS 26.6.2) | no session bus on macOS ([#56](https://github.com/jonocodes/deckd/issues/56) tracks a native replacement). 2026-12-20: a live daemon sent **no** `chrome_media` frame, so the view said "Nothing playing" — a regression from [#27](https://github.com/jonocodes/deckd/issues/27) (no `dbus-fast`, so no backend was built and the unsupported path never ran). Fixed 2026-12-20 (the server marks now playing unsupported when no MPRIS backend can be built); re-verified live: the connect frames carry `{"supported": false, …}` |
| `media` widget (VLC HTTP) | **unverified** | nobody has pointed it at a VLC on a Mac |

**Packaged app ([#165](https://github.com/jonocodes/deckd/issues/165)), checked 2026-09-23 (macOS 26.6.2, Apple Silicon):** the self-contained `deckd.app` builds, launches as a menu-bar app, and serves the surface on loopback — see `docs/GUIDE.md` § "macOS app bundle" for the run and its caveats. The rows above apply to it unchanged: the same TCC grants gate the same features, and an ad-hoc-signed bundle's grant keys on its content hash, so a rebuild needs re-granting. Builds signed with the project's self-signed certificate keep their grants across upgrades ([#194](https://github.com/jonocodes/deckd/issues/194), closed): verified 2026-11-19 on macOS 26.6.2 by upgrading 20261118.1 → 20261118.2, where the grants survived and `/diag` reported `health.issues: []`. Moving from an ad-hoc build to a signed one needs a one-time `tccutil reset Accessibility com.deckd.daemon` **and** `tccutil reset AppleEvents com.deckd.daemon`, then a fresh grant. The app asks for Accessibility at launch and has a **Grant Accessibility permission…** menu item while it's missing ([#222](https://github.com/jonocodes/deckd/pull/222)). **Allow LAN access** is on by default.

Checked again 2026-12-20: the installed `/Applications/deckd.app` is 20261119.0, older than the v20261217.0 and v20261218.0 releases. It launches, serves `/health`, is signed with the project certificate (Authority `deckd self-signed code signing`), and passes `codesign --verify --deep --strict`. Whether the menu-bar icon shows ([#200](https://github.com/jonocodes/deckd/issues/200)) couldn't be checked with the screen locked.

The Linux columns are code-and-CI truth. No dated hardware run backs them, and
the GNOME rows in particular have a history of passing tests while broken on a
live session — treat them as *unverified* until someone repeats the exercise
above on a GNOME box and dates it here.

## Reading the matrix

**Focus vs. input are two independent axes.** Focus/enumeration/raise depend on
the *compositor* (each needs a different integration: a Shell extension, a KWin
script, `xdotool`, osascript). Input injection depends on the *OS*, not the
compositor: all Linux desktops share the kernel `uinput`/evdev path
(`UinputSink`), so GNOME/KDE/X11 are identical for the whole bottom block;
macOS uses PyObjC Quartz + osascript instead. This is why the testing plan
(`docs/TESTING.md`) calls the input echo-loop (#132) compositor-agnostic while
the enumeration/raise tests (#129–#131) are GNOME-first.

**Absence is a designed empty state, not a crash.** A backend that lacks a
capability simply never produces the corresponding wire frame; the client
surfaces the "unsupported on this platform" empty state (issue #120, decision
8). The daemon gates each optional surface on `capabilities()` — so the honest
move for a backend that can't do something is to *not advertise it*. #133 was a
case where KDE advertised two capabilities it couldn't fulfil; the short-term
fix dropped them to focus-only, and the follow-up (this doc's current KDE
column) taught the KWin script + daemon cache to honour enumeration and raise,
so KDE could honestly re-advertise them.

## Backend notes

- **GNOME** — the `deckd-focus@local` Shell extension owns `org.deckd.Focus`
  and answers `GetActiveWindow` / `ListWindows` / `RaiseWindow` / `RaiseApp`
  directly (pull model — the daemon gdbus-calls the extension).
- **KDE Plasma** — reaches GNOME parity on all four compositor-axis surfaces
  ([#133](https://github.com/jonocodes/deckd/issues/133) follow-up), but by the
  opposite plumbing: the **daemon** owns `org.deckd.Focus` and the KWin script
  feeds it, because KWin scripts can only `callDBus` *outbound* — they cannot
  own a bus name or receive inbound methods (spike #30).
  - *Focus + enumeration* invert to **push**: the KWin script pushes the active
    window (`UpdateActiveWindow`) and the full window list (`UpdateWindowList`)
    into the daemon cache; the daemon serves `GetActiveWindow` / `ListWindows`
    from it, so `KdeFocusBackend` reuses the inherited GNOME gdbus **poll** path
    unchanged (byte-identical wire shape).
  - *Raise* inverts to **enqueue-and-poll**: since the daemon can't call into
    KWin, `raise_window` / `raise_app` resolve the id against the daemon's own
    cached window list and enqueue it; the persistent KWin script drains the
    queue on a `QTimer` tick (`DrainPendingRaises`) and sets
    `workspace.activeWindow`. Raise is fire-and-forget on this model — a retired
    id is caught daemon-side (it's absent from the cached list → `raise_failed`
    / `declined`), but a live enqueue's ultimate success isn't observable.
  - Per-window identity maps `resourceClass` → `wm_class` and `desktopFileName`
    → `sandboxed_app_id` (KWin's desktop-file id is the closest analogue to the
    GNOME extension's `Meta.App` id), so the deck matcher has both an X11-class
    and a desktop-file token to compare, matching GNOME behaviour. Wayland-native
    windows report the full reverse-DNS id as their class (`org.kde.konsole`,
    `org.telegram.desktop`); `Deck.matches_identity` matches a bare deck
    token (`konsole`) against the last dotted segment, so a `match: [konsole]`
    deck covers KDE's class and GNOME's `get_wm_class` alike. The running-
    windows label humanizer drops a trailing `.desktop`/`.app` packaging
    segment before taking the last dotted segment (`org.telegram.desktop` →
    `Telegram`, not `Desktop`).
- **X11** — `xdotool`-based focus polling; no enumeration/raise. Input via
  `uinput` like every Linux path.
- **macOS** — `osascript` + System Events focus detection; Quartz supplies
  input (mouse, scroll, held-button drag) and on-screen window enumeration;
  AppKit + Accessibility activate and raise the selected window. osascript
  handles keystrokes (special keys are a partial `key code` map). Window
  numbers are stable for a window's lifetime and are used as opaque ids. No
  D-Bus. A macOS focus-integration test harness would be entirely separate
  from the Linux one.

  **The macOS column is really "✓ *given the TCC grants*".** Permissions are
  attributed to the responsible process — the terminal or launchd agent that
  started the daemon — so the same code is fully working in one process tree
  and silently inert in another. Three independent grants:

  | grant | gates | failure mode without it |
  |---|---|---|
  | Accessibility | Quartz `CGEventPost` (pointer, click, drag, scroll); the `AXRaise` half of `raise_window`; osascript `keystroke` / `key code`; the focused window's title (System Events `name of front window`) | injected pointer events are still **silently dropped**, but the client now shows an `accessibility_missing` health banner (#195). Raise activates the app then fails `kAXErrorAPIDisabled` (-25211). A key press is refused with error `1002` and toasts `action_error` (#196). The title read fails `-1719`; `_FOCUS_SCRIPT` swallows that, so `title` is `None` and `title:` match tokens (the web-app decks) can't match (verified live 2026-12-20) |
  | Automation → System Events | focus detection (the front app's name) and every osascript key | osascript fails `-1743`; the client shows an `automation_system_events_missing` health banner (probed with `AEDeterminePermissionToAutomateTarget`, so it shows before the first refusal), and a refused key press toasts `action_error` (#196) |
  | Screen Recording | `kCGWindowName` in `CGWindowList` | every enumerated `title` is `None`; rows label by app name |

  This is why "it doesn't work on my Mac" is usually a *process-tree*
  question, not a code question — verify against the daemon the user
  actually runs (`/diag`, or drive `raise_window` / `pad` over its
  WebSocket), never from a fresh shell in some other app's tree.

  **Enumerated rows resolve to decks case-insensitively
  ([#140](https://github.com/jonocodes/deckd/issues/140)).** `CGWindowList`
  reports the owner name (`Firefox`, `Slack`); deck `match` tokens are
  lowercase process names (`firefox`) because the *focus* path gets its
  identity from osascript, which reports the process name.
  `Deck.matches_identity` casefolds both sides, so the `Firefox` row picks
  up the `firefox` deck's icon and `display_name`. The trade-off: two decks
  whose tokens differ only in case now collide.

  **Enumeration differs from Linux in two ways.** macOS lists on-screen
  windows only, so minimised windows and windows on another Space are
  missing. The order is topmost-first stacking order, like KDE; GNOME
  orders by most recent use (3f3718a). Rows carry the owner `pid` like
  GNOME and KDE (68862bb). Windows owned by background-only apps or by
  Accessory apps that ship with macOS (the TCC prompt
  `universalAccessAuthWarn`, Control Center, …) are filtered out.

  **`text:` on macOS.** Simulate mode runs one `osascript keystroke` per
  character. Paste mode writes the text with `pbcopy` (saving the old
  clipboard with `pbpaste`) and presses `primary+v`, which is Cmd+V here
  ([#251](https://github.com/jonocodes/deckd/issues/251); before that it
  sent Ctrl+V and pasted nothing). If the paste key press is refused, the
  clipboard is put back before the `action_error` toast (#196).

## Related docs

- `docs/TESTING.md` — testing layers and the desktop-integration plan that would
  automate verification of these rows.
- `daemon/deckd/platform.py` — `capabilities()` and the focus backends.
- `daemon/deckd/platform_macos.py` — the macOS injection sink and its own
  capability docstring.
- `docs/spike-kde-wayland-focus.md` — why KDE inverts to a push model.
