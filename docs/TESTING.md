# Testing strategy

This document captures deckd's testing layers and — more importantly — the
layer that is **not yet built**: end-to-end coverage of the "desktop" half of
this web-meets-desktop app. It exists because a whole class of bug (see
[the motivating case](#the-motivating-case)) passed every existing test and
only surfaced on a live session.

## The current ladder (what exists)

Bottom to top, fast to slow. Full commands live in the
[verification ladder](ONBOARDING.md#verification-ladder).

| Layer | Examples | What it covers | What it fakes |
|---|---|---|---|
| Unit / protocol | pydantic round-trips, reducers, label derivation | Pure logic and wire shapes | everything external |
| Daemon integration | `tests/test_*_websocket.py` | Real in-process daemon over a real WebSocket | the focus backend (`FakeFocusBackend`); xdotool monkeypatched to canned strings |
| Client e2e (Playwright) | `client/e2e/manual-control.spec.ts`, `client/e2e/now-playing.spec.ts` | Real daemon + real browser | input sinks forced to logging (`DECKD_FAKE_INPUT=1`, plus the `PYTHONPATH=scripts/no-evdev` uinput shadow on Linux); focus watcher off (`--no-focus`); the MPRIS backend is a seeded `FakeMprisBackend` (`DECKD_FAKE_MPRIS`) |
| Smoke | `scripts/smoke.py` | Boots daemon, fires every action primitive | uinput (log-only) |
| Private bus | `tests/test_dbus_action_bus.py`, `tests/test_platform_gnome_bus.py` | `dbus:` actions and the GNOME focus backend (signals, reconnects, raises, session state) over a real throwaway `dbus-daemon` | the services on the bus (a fake `org.deckd.Focus` extension, ScreenSaver, login1); skipped when `dbus-daemon` isn't on `PATH` |
| Live-bus smoke (opt-in) | `scripts/smoke_mpris_live.py` (`just smoke-mpris`), `scripts/smoke_focus_live.py` (`just smoke-focus`) | Real `DbusMprisBackend` picks up a real MPRIS player; real `GnomeShellFocusBackend` drives `org.deckd.Focus` (GetActiveWindow / ListWindows / RaiseWindow) over the real session bus (#129) | nothing — needs a desktop session bus (focus one needs the GNOME extension + a window open); skips (exit 0) when absent, so **not** in CI |
| Layout injection (CI) | `scripts/layout_e2e.py` (`just layout-e2e`, the `layout-e2e` CI job) | deckd's real uinput keyboard, adopted by a root Xorg through udev hotplug like real hardware, under German, French and US layouts: what X delivers for `primary+` combos, `text:` and manual-control typing, the emoji paste fallback, layout switches picked up without a restart, and `deckctl diag`'s detection from setxkbmap, GNOME's input sources and `--keyboard-layout`. A control run with the keymap pinned to US shows the checks can fail | the desktop: plain Xorg with no window manager, GNOME's settings in a keyfile with no GNOME Shell, and a Tk window instead of a GTK or Qt app. Needs sudo, so it isn't in `just test-all` |
| Browser MPRIS capture (opt-in) | `scripts/mpris-capture/` (`just capture-mpris`) | Real Firefox or Chromium in a Linux container plays a URL and prints the MPRIS metadata and art it exports. Works on macOS too. The source of the art fixtures in `client/e2e/fixtures/art/` | nothing. Needs podman or docker and the network, so **not** in CI |

> **Why the e2e daemon is doubly muzzled.** The evdev shadow is Linux-only —
> `MacKeySink` imports nothing shadowable, so on a Mac the suite used to type
> real keystrokes and move the real cursor on the developer's desktop. And
> macOS always has a working focus backend, so the daemon followed the
> developer's actual frontmost app and the editor specs opened on the wrong
> deck. `DECKD_FAKE_INPUT=1` and `--no-focus` make the suite
> platform-independent on both counts.

**Which Chromium e2e drives.** CI and a plain checkout use Playwright's
managed browser (`npx playwright install chromium`). On NixOS that binary
can't run, so `client/e2e/find-chromium.mjs` picks a nix store
`playwright-chromium` instead: the copy closest to the version the pinned
Playwright expects, with a warning when none is on that Chromium branch.
`CHROMIUM_PATH` forces a specific binary.

**The pattern to notice:** everything is verified right up to the OS boundary,
and nothing across it. Two boundaries are never exercised for real:

1. **Extension ↔ compositor** — does `ListWindows` actually enumerate? does
   `RaiseWindow` actually raise?
2. **uinput ↔ focused app** — does an injected key / click / scroll actually
   land where it was aimed?

Both are the desktop half of "web meets desktop," and both are currently
unmocked-untested.

## The motivating case

The GNOME extension's `ListWindows()` called a method that doesn't exist on the object it used, a guard swallowed the error, and the running programs list was silently empty on every real GNOME session — while every test stayed green, because every test mocked the extension's replies. A human found it on a live GNOME 50 session. The tiers below are the tests that would have caught it.

## The missing tier: desktop integration

Three tiers, cheapest first. A is done; B and C are open.

- **A — contract checks.** A live-bus smoke that `ListWindows` / `GetActiveWindow` / `RaiseWindow` answer well-formed over the real session bus (`just smoke-focus`, skips without a bus; [#129](https://github.com/jonocodes/deckd/issues/129)), and a pure check that the extension and the KWin script produce the window JSON the daemon parses (`scripts/test_focus_wire_shape.mjs`, `scripts/test_kwin_focus_bridge.mjs`, in the ladder; [#130](https://github.com/jonocodes/deckd/issues/130)).
- **B — nested/headless compositor.** Open real windows, assert they're enumerated, and close the loop on raise ([#131](https://github.com/jonocodes/deckd/issues/131)). Nightly / opt-in, not the PR gate.
- **C — input closed loop.** An echo app records injected events and the test asserts they match ([#132](https://github.com/jonocodes/deckd/issues/132)). Nightly / opt-in. The keyboard half exists for X11: the layout injection job above. Pointer, click and scroll, and a Wayland compositor, are still open.

### Rule: keep the desktop tier off the blocking PR gate

Coming from web testing, the instinct is "run everything on every commit." Don't,
for this tier. Desktop-integration tests trade determinism for realism — a nested
GNOME session has startup races, focus-timing quirks, and version-specific API
drift. Budget for occasional flakiness, run them as a separate nightly / opt-in
`desktop-integration` workflow, and treat them as *"catch the class of bug mocks
can't"* rather than a per-commit gate. The fast pytest / vitest suites stay the
gate; the desktop tier is the safety net.

The layout injection job is the exception and runs on every PR: it has no
compositor or session to race, only an X server and a window that holds focus.
If it starts to flake, move it out of the gate rather than retrying it.

## Are these GNOME-specific?

No — they sit on a spectrum:

- **C (input echo loop)** is the least compositor-tied. Injection is
  kernel-level `uinput` / evdev, identical under GNOME, KDE, and X11, with a
  separate Quartz path on macOS. It tests "did the event land," independent of
  the compositor.
- **A (bus smoke + shape contract)** is GNOME-*first* but
  compositor-*agnostic by design*. The `org.deckd.Focus` interface and the
  window-JSON shape are deliberately byte-identical between GNOME (the extension
  owns the bus name) and KDE (the daemon owns it, the KWin script pushes in), so
  the parser-side contract already covers both.
- **B (nested compositor)** would start with a GNOME path, with a
  sway / labwc / weston path later for the KWin / generic backend.

Enumeration and raise exist on GNOME, KDE and macOS but not X11; which rows have actually been seen working on hardware is tracked in [PLATFORM-PARITY.md](PLATFORM-PARITY.md#verification-status). macOS (osascript / Quartz, no D-Bus) would need a separate harness entirely.
