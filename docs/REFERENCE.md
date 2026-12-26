# Reference

Operational reference: environment variables, the diagnostic endpoints and what each is for, and a debug workflow. Flags, subcommands and recipes are self-documenting, so they aren't copied here:

- `deckd --help` — daemon flags.
- `deckctl --help` — the control CLI (`status`, `diag`, `decks`, `metrics`, `reload`, `deck <id>`).
- `just --list` — every development recipe.

Wire messages are defined in `daemon/deckd/protocol.py`, routes in `daemon/deckd/server.py`, and the deck schema in `daemon/deckd/decks.py`.

## Flags worth knowing about

Most `deckd` flags explain themselves in `--help`. A few have consequences beyond their one-line help:

- `--bind` defaults to localhost only; anything wider exposes remote control of your desktop. Read the [Security model](GUIDE.md#security-model) first.
- `--no-auth` turns off the password entirely. Fine on loopback for development, never with a LAN bind.
- `--allow-origin` lets a browser page served from another origin call the daemon. Browser requests from any origin but the daemon's own are refused otherwise; see [Cross-site requests](GUIDE.md#cross-site-requests).
- `--allow-while-locked` lifts the lock gate: by default, while the desktop session is locked the daemon refuses presses, typing, trackpad and scroll input, and window raising, and the phone shows the lock screen.
- `--no-focus` serves only the default deck, with no platform backend at all. Tests use it so the daemon doesn't follow the developer's real desktop; it also means no permission health banner.
- `--client-dist` serves a built client at `/`. Without it the daemon serves only the API and WebSocket, and you use the Vite dev server.

`deckctl` never reads the daemon's password file: give it `--password` or set `DECKD_PASSWORD` for the commands that change state (`reload`, `deck`). The read-only ones need no password.

## Environment variables

### Runtime

| Variable | Purpose |
|---|---|
| `TERMINAL` | Terminal emulator for `terminal: true` actions, ahead of the built-in candidate list. |
| `DECKD_PASSWORD` | Password `deckctl` sends; the daemon itself doesn't read it. |
| `VLC_HTTP_PASSWORD` | Conventional name for the VLC HTTP password a `media` widget's `password_ref` points at (any variable name works). |
| `XDG_CONFIG_HOME` | Base of the default password file, `$XDG_CONFIG_HOME/deckd/password`. |
| `XDG_DATA_HOME` | Packaged Linux builds (AppImage, tarball) keep their decks and log under `$XDG_DATA_HOME/deckd` (default `~/.local/share/deckd`). Also searched for `source: desktop` app icons. |
| `XDG_CURRENT_DESKTOP`, `XDG_SESSION_TYPE` | Pick the focus backend (GNOME, KDE, or X11 via `xdotool`); also reported on `/health`. |
| `DECKD_LIBXKBCOMMON` | Path to `libxkbcommon.so.0` when the loader can't find it on its own. The Nix package sets it; the keymap tests use it on a Mac with libxkbcommon from nix (with `XKB_CONFIG_ROOT`, which libxkbcommon reads, pointing at xkeyboard-config). See [Keyboard layouts](GUIDE.md#keyboard-layouts). |
| `SSL_CERT_FILE` / `NIX_SSL_CERT_FILE` | CA bundle for the optional iTunes album-art lookup, where Python can't find one (e.g. NixOS). Read by OpenSSL, not deckd. |

### Testing

| Variable | Purpose |
|---|---|
| `DECKD_FAKE_INPUT` | Any value: input is logged, never injected, on every platform. The e2e suite sets it so tests can't type into the developer's desktop; also handy for trying a deck safely. |
| `DECKD_FAKE_MPRIS` | Path to a JSON file of fake players; the daemon uses them instead of the session bus. Test-only (the Playwright e2e suite seeds now playing with it). |

### Building and releasing

| Variable | Purpose |
|---|---|
| `DECKD_VERSION` | Version stamped on packaged artifacts and the macOS bundle. Release CI sets it from the tag; otherwise `just version` decides. See [RELEASING.md](RELEASING.md). |
| `DECKD_CODESIGN_IDENTITY` | Sign the macOS app with this certificate instead of ad-hoc. See [RELEASING.md](RELEASING.md#code-signing). |

### Client and dev server

| Variable | Purpose |
|---|---|
| `VITE_DECKD_WS` | Build-time override for the WebSocket URL the client connects to. Rarely needed: by default the client talks to the origin it was loaded from. An off-origin daemon must be started with `--allow-origin <client origin>`. |
| `VITE_BASE_PATH` | Base URL when deploying the client under a sub-path (GitHub Pages). |
| `DECKD_UPSTREAM` | Daemon origin the Vite dev server proxies to (default `http://127.0.0.1:8865`). |

### Development ports

`DECKD_PORT` (8865), `VITE_PORT` (5173), `DECKD_E2E_PORT` (8975) and `DECKD_SMOKE_PORT` (18765) move the dev daemon, the Vite server, the Playwright fixture daemons (one per worker, see `client/e2e/daemons.ts`) and the smoke-test server. `just worktree-adopt` writes them per worktree; see [ONBOARDING.md](ONBOARDING.md#ports).

## Diagnostic endpoints

All read-only, and open without the password (see the [Security model](GUIDE.md#security-model) for what that exposes). Routes are in `daemon/deckd/server.py`; field-level detail is in the responses themselves.

| Endpoint | What it's for |
|---|---|
| `GET /health` | Is it up, which version, which host and desktop, and the pairing URL. What `deckctl status` and the client's settings page show. |
| `GET /diag` | Everything the daemon believes about itself: focus watcher health, input sink, loaded decks, permission health issues, sessions, tasks, now playing. Built for pasting into a bug report or an AI-assisted debug session. |
| `GET /metrics` | Prometheus counters: actions and their outcomes, D-Bus call timings, deck reloads, sessions, now playing. |
| `GET /decks` | Loaded decks with safe widget summaries; action bodies only for an authenticated caller. |
| `GET /actions/recent` | The last few action attempts and their outcomes (no command text). |
| `GET /mpris/players` | Now playing's view of each player: playback, capabilities, position, volume, speed range, and how bring-to-front would reach it. For checking a player by hand. |
| `GET /mpris/events/recent` | Recent now-playing (MPRIS) events. |

The remaining routes serve the client: the WebSocket, the deck editor's save API and its key names and **Try it** (`GET /keys`, `POST /actions/try`), media commands, album art, and app icons.

## Debug workflow

```sh
deckctl status                    # is the daemon up, which app has focus, which URL to pair with?
deckctl diag                      # what does the daemon believe about its own state?
deckctl decks                     # which decks loaded?
curl -s localhost:8765/metrics | grep -E 'deckd_(action_outcome_total|mpris_)'   # failing actions? media trouble?
curl -s localhost:8765/actions/recent | jq                                        # what was pressed last?
just kill && just run-daemon      # restart a checkout's daemon cleanly (it serves on 8865)
```

Installed deckd listens on 8765 and a checkout on 8865; pass `--port` to `deckctl` (the `just status` / `just diag` recipes do this for you). For common symptoms, start with the guide's [Troubleshooting](GUIDE.md#troubleshooting).
