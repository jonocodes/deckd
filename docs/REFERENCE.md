# Reference

Canonical operational reference — daemon flags, `deckctl` commands, environment variables, authentication, diagnostic workflows, and project status. This is the single source of truth; other documentation links here rather than duplicating command tables.

## Daemon (`deckd`)

```
deckd [--bind ADDR] [--port PORT] [--decks-dir PATH] [--no-overlay]
      [--no-focus] [--allow-while-locked] [--client-dist PATH]
      [--password-file PATH] [--no-auth]
      [--scroll-momentum-friction F] [--scroll-momentum-cutoff C]
      [--log-format {text,json}] [--log-file PATH] [-v]
```

### Flags

| Flag | Default | Description |
|------|---------|-------------|
| `--bind ADDR` | `127.0.0.1` + `::1` | Repeatable. Literal IP or `iface:<name>`. `0.0.0.0` opens to the LAN. |
| `--port PORT` | `8765` | `0` asks the kernel for an ephemeral port. |
| `--decks-dir PATH` | (required) | Directory of per-app YAML decks. |
| `--no-overlay` | off | Skip platform overlay (`decks.linux/`, `decks.macos/`). |
| `--no-focus` | off | Disable the focus watcher; serve only the default deck. |
| `--allow-while-locked` | off | Keep presses / key / type / trackpad / raise working while the desktop session is locked (issue #160). Default: a locked session refuses those surfaces — the client shows the lock takeover, `shell:`+ friends get a `screen_locked` error, and the refusal is recorded as a `lock_dropped` outcome. |
| `--client-dist PATH` | none | Serve a built client at `/`. |
| `--password-file PATH` | `$XDG_CONFIG_HOME/deckd/password` | Shared password file. Generated on first start if absent. |
| `--no-auth` | off | Disable password auth entirely. |
| `--scroll-momentum-friction F` | `0.90` | Momentum decay per 60 Hz frame. |
| `--scroll-momentum-cutoff C` | `20` | Min absolute velocity before momentum stops. |
| `--log-format {text,json}` | `text` | `json` emits structured JSON-per-record. |
| `--log-file PATH` | stderr only | Append structured logs to file (also writes stderr). |
| `-v`, `--verbose` | off | Increase log level to DEBUG. |

### Dev supervisor (`deckd-dev`)

```
deckd-dev [--port PORT] [-- <forwarded deckd args>]
```

Restarts the daemon in-process when any `daemon/**/*.py` file changes. Deck YAML hot-reload is built into the daemon itself; this supervisor is only needed when editing Python.

## Control CLI (`deckctl`)

```
deckctl [--host HOST] [--port PORT] [--password PASSWORD] <command>
```

### Global flags

| Flag | Default | Description |
|------|---------|-------------|
| `--host HOST` | `127.0.0.1` | Daemon address. Set to a LAN IP or Tailscale name for remote daemons. |
| `--port PORT` | `8765` | Daemon port. |
| `--password PASSWORD` | `$DECKD_PASSWORD` | Shared password (required when auth is on; not needed with `--no-auth`). |

### Commands

| Command | Auth? | Description |
|---------|-------|-------------|
| `deckctl status` | no | Hit `/health` — sessions, app, bind surface, pairing URL. |
| `deckctl diag` | no | Hit `/diag` — full diagnostic snapshot (focus, input, decks, sessions, MPRIS). |
| `deckctl metrics` | no | Hit `/metrics` — Prometheus text-format counters. |
| `deckctl decks` | no | Hit `/decks` — loaded deck enumeration with safe widget summaries. |
| `deckctl reload` | yes | Hit `/reload` — reload all decks on disk and push to clients. |
| `deckctl deck <id>` | yes | Hit `/deck/<id>` — force-switch all clients to the named deck. |

## Environment variables

### Daemon

| Variable | Used by | Purpose |
|----------|---------|---------|
| `TERMINAL` | `actions.py` | Override auto-detected terminal emulator. |
| `DECKD_PASSWORD` | (user supply) | Typical name for passing the password to `deckctl`. Not read by the daemon itself. |
| `VLC_HTTP_PASSWORD` | (user supply) | Named in deck `password_ref` for VLC HTTP auth. |
| `XDG_CONFIG_HOME` | `auth.py` | Base for the default password-file path (`$XDG_CONFIG_HOME/deckd/password`). |
| `XDG_CURRENT_DESKTOP` | `platform.py`, `diagnostics.py` | Desktop-env identification for focus-backend selection and `/health`. |
| `XDG_SESSION_TYPE` | `platform.py` | Wayland vs X11 detection. |
| `SSL_CERT_FILE` / `NIX_SSL_CERT_FILE` | (OpenSSL) | CA bundle for the iTunes art HTTPS lookup on NixOS; read by OpenSSL, not deckd. |

### Client

| Variable | Purpose |
|----------|---------|
| `DECKD_PASSWORD` | Password `deckctl` sends to an authenticated daemon. |
| `VITE_BASE_PATH` | Base URL when deploying to a subdirectory (e.g. GitHub Pages). |
| `DECKD_UPSTREAM` | Daemon origin the Vite dev-server proxy forwards the daemon's routes to (default `http://127.0.0.1:8865`, the dev daemon port). |

### Development ports

Read by the Justfile, and written per-worktree into a gitignored `./.env` by `just worktree-adopt` (see [ONBOARDING.md](ONBOARDING.md#worktrees-git-worktree)). An explicit variable overrides the `.env`. The primary checkout also gets a `.env` if its defaults are already taken — e.g. by an installed deckd service.

| Variable | Default | Purpose |
|----------|---------|---------|
| `DECKD_PORT` | `8865` | Daemon port for every `dev-*` / `run-*` recipe, `deckctl` in `status` / `diag` / `decks` / `metrics`, and the pair `just kill` frees. |
| `VITE_PORT` | `5173` | Vite dev-server port. When overridden, `--strictPort` is dropped so Vite can fall through. |
| `DECKD_E2E_PORT` | `8975` | Playwright fixture daemon, so two worktrees can run `just test-all` at once. |
| `DECKD_SMOKE_PORT` | `18765` | In-process `just smoke` server, so two worktrees can smoke-test at once. |

## Authentication

The daemon uses a single shared password for all clients:

- **File:** `~/.config/deckd/password` (mode `0640`). First start generates a random 32-char password and logs it once at WARN.
- **WebSocket:** Client sends `{"type": "hello", "password": "..."}` in the first frame. Invalid/auth-missing frames get `{"type": "error", "reason": "unauthorized"}` followed by a close (code `4401`).
- **HTTP:** Endpoints that change state require the `X-Deckd-Password` header. Read-only diagnostics and the art proxies are open; `GET /decks` returns action bodies only to an authenticated caller.
- **Bypass:** `--no-auth` disables all checks.
- **Rotation:** Edit the password file and restart the daemon.

See [the guide's Client auth section](GUIDE.md#client-auth) for the full flow.

## Diagnostic HTTP endpoints

All are read-only and unauthenticated unless noted.

| Endpoint | Description |
|----------|-------------|
| `GET /health` | Host identity (`hostname`, `os`, `desktop`), sessions, current app, bind surface (`bind`, `addresses`, `url`). For a wildcard bind `url` uses a LAN address of the same family (default-route source address, else the hostname's addresses): `0.0.0.0` → LAN IPv4 or `127.0.0.1`, `::` (IPv6-only socket) → LAN IPv6 or `[::1]`. `addresses` keeps the raw wildcard. Used by `deckctl status` and the client Settings panel. |
| `GET /diag` | Full snapshot: focus watcher status (`focus.healthy` = context switching is working right now; `focus.query_error` = current poll failure), input sink, deck store, active health issues (`health.issues`, the same list the client banner shows, #195), sessions, tasks, MPRIS state (if active). Machine-readable for AI-assisted debugging. |
| `GET /metrics` | Prometheus text-format scrape target. Counters: `deckd_action_total{primitive}`, `deckd_action_outcome_total{primitive,outcome}`, `deckd_dbcall_seconds*`, `deckd_deck_reload_total{status}`, `deckd_sessions_active`, `deckd_mpris_*`, etc. |
| `GET /decks` | Enumeration of every loaded deck with safe widget summaries (id, kind, label, grid, `has_action`). Action bodies are included only for an authenticated caller. |
| `GET /actions/recent?limit=N` | Bounded ring buffer of recent action attempts (id, outcome, timestamp; no command text). Default 64. |
| `GET /mpris/players` | Redacted MPRIS player snapshot: playback and capability flags, plus `position` (seconds, as of the request), `duration`, `rate` and its `minimum_rate` / `maximum_rate` range, `volume` (0–100; `null` when unreported or for a browser player), and `raise` — how the bring-to-front command would reach the player right now (`"window"`, `"mpris"` or `null`). |
| `GET /mpris/events/recent?limit=N` | Bounded ring buffer of MPRIS subsystem events. Default 64. |
| `POST /reload` | **Auth.** Reload all decks on disk, push to clients. |
| `POST /deck/<id>` | **Auth.** Force-switch all clients to the named deck (runtime override, not sticky; singular `/deck` to distinguish from the write API below). |
| `PUT /decks/<id>` | **Auth.** Idempotent full-snapshot save of an existing deck (issue #84). URL `<id>` must equal `match[0]`; `409` on a `match[0]` change (rename). `400` sanitized structured Pydantic errors (`loc`/`msg`/`type` only); `404` unknown id. `200` echoes the canonical re-read (`{ok, deck}`); atomic temp-write + `os.replace`, natural `watchfiles` reload. |
| `POST /decks` | **Auth.** Create-on-first-save (issue #99). Body = a full deck snapshot; id/filename derived from slugified `match[0]`; `409` if the id (or slugified filename) already exists; `400` on validation failure / empty `match`; `200` echoes the canonical re-read. |
| `POST /mpris/<row>/command` | **Auth.** Dispatch a `play-pause` / `next` / `previous` / `seek-back` / `seek-forward` (±10 s: MPRIS `SetPosition` from the current position, else `Seek`) command to the named MPRIS row, or `rate` with a `value` (the playback speed: writes `Rate`, clamped to the player's `MinimumRate`..`MaximumRate`). Body `{"command": "…"}` or `{"command": "rate", "value": 1.5}`; `404` if the player vanished, `502` if it rejected the method or did not answer within 2 s, `422` for `rate` on a player with no usable speed range. `raise` brings the player to the front (#233): deckd's window raise when its window is open, else MPRIS `Raise` when it reports `CanRaise`; answers `{"ok": true, "via": "window" \| "mpris"}`, `409` when neither can reach it, `423` while the screen is locked. |
| `GET /media/<widget_id>/art` | Proxy VLC album art. |
| `GET /mpris/<row_id>/art` | Proxy MPRIS album art. |
| `GET /desktop-apps` | **Auth.** Installed host apps with a resolvable icon (`{ok, apps: [{id, name}]}`), for the editor's icon picker (issue #187). On macOS the ids are bundle ids from installed `.app`s. Empty on Windows. |
| `GET /desktop-apps/<id>/icon` | A `source: desktop` icon: the app's own SVG/PNG from the host's `hicolor` theme or `pixmaps/` (on macOS, a 256 px PNG converted from the app bundle's icon and cached in `~/Library/Caches/deckd/app-icons/`). Serves only ids the resolver indexed (unknown → `404`). Sent with a sandboxing CSP + `nosniff`. |

### Diagnostic workflow

```
# Is the daemon running and which app has focus?
deckctl status

# What does the daemon believe about its own state?
deckctl diag

# Any action failures? MPRIS issues?
curl -s localhost:8765/metrics | grep -E 'deckd_(action_outcome_total|mpris_)'

# What decks are currently loaded?
deckctl decks

# What was the last thing pressed?
curl -s localhost:8765/actions/recent | jq

# Find the stale process and restart cleanly (a checkout serves on 8865)
just kill
just run-daemon
```

## Just recipes

Primary development operations. Run `just` (no args) to list all available recipes.

| Recipe | What it does |
|--------|-------------|
| `just setup` | Install dependencies (uv + npm). Auto-picks `setup-linux` or `setup-macos`. |
| `just run-daemon` | Start the daemon serving a built client. |
| `just run-daemon-lan` | Start the daemon bound to `0.0.0.0` (LAN-visible). |
| `just dev` | Dev stack: daemon (LAN, restart-on-edit) + Vite client (Tailscale HTTPS). |
| `just dev-lan` | Dev stack: daemon + Vite client on plain HTTP LAN. |
| `just kill` | Kill whatever is on `:8865` and `:5173` (or this checkout's `DECKD_PORT` / `VITE_PORT`). |
| `just build-client` | Build the client to `client/dist/`. |
| `just test` | Run the Python test suite (`pytest`). |
| `just test-client` | Run the client tests (Vitest unit + Playwright e2e). |
| `just smoke` | End-to-end smoke test (boots daemon in-process, fires every action primitive). |
| `just status` | Run `deckctl status`. |
| `just diag` | Run `deckctl diag`. |
| `just decks` | Run `deckctl decks`. |
| `just metrics` | Run `deckctl metrics`. |
| `just watch-focus` | Print active-app changes in real time. |
| `just install-focus-extension` | Install the GNOME Shell focus extension. |
| `just install-focus-kwin` | Install the KDE Plasma KWin focus script. |
| `just worktree-adopt` | Make the current `git worktree` checkout dev-ready: ports, `.envrc`, shared gitignored files, `just setup`. Idempotent. |
| `just worktree-doctor` | Diagnose a worktree that is not working; every failure prints its fix. |
| `just worktree-list` | All worktrees with their assigned ports and readiness. |
| `just worktree-create BRANCH` | `git worktree add ../deckd-BRANCH` on a new branch, then adopt it. |

## Shipped behavior, limitations, and planned work

### Working today

- Automatic per-app decks driven by focus detection (GNOME Shell extension, KWin script, X11 `xdotool`).
- Button widgets with `shell:`, `terminal:`, `key:`, `dbus:`, `applescript:` (macOS), `url:`, and `text:` action primitives.
- Macros — chain multiple steps (`key`, `shell`, `dbus`, `applescript`, `delay`, `url`, `text`) with optional `continue_on_error`.
- Client chrome: app badge, connection indicator, manual-control toggle, media icon, settings.
- Scroll strip (persistent right-side jogstrip with release momentum, per-deck disable).
- Manual control mode: combined trackpad + keyboard passthrough (IME → evdev).
- Now playing (chrome view with per-player transport, a progress line per track, album art proxy, passive playback indicator; tap a player for a full-screen view with a position scrubber, ±10 s skips, per-player volume and, on VLC / mpv, speed chips).
- VLC media widget (HTTP-backed live state, album art proxy).
- Live `meter` / `stats` widgets (`cpu_percent`, `mem_percent`, `swap_percent`, `disk_percent` sensors).
- Deck hot-reload (watches `decks/` directory; bad YAML surfaces as diagnostic on client).
- Platform overlay (`decks.macos/`, `decks.linux/`).
- Bind-scope control (`--bind 127.0.0.1`, `--bind iface:wlan0`, `--bind 0.0.0.0`).
- Token-based auth (`--no-auth` to disable).
- Diagnostic surface (`/diag`, `/metrics`, `/decks`, `/actions/recent`, `/mpris/*`).
- Reconnecting WebSocket client with exponential backoff.

### Limitations

- Keystroke injection is **US-layout only** (`input.py` maps ASCII + shift-symbols to evdev keycodes). Non-US keyboard layouts will produce wrong characters.
- macOS has no equivalent media integration — the now-playing surface and chrome indicator are Linux-only.
- The `nowplaying` widget requires a per-deck YAML file; there is no auto-discovery without it.
- `deckctl` does not read the daemon's password file — supply `--password` or `$DECKD_PASSWORD` explicitly.
- `sudo` is required for the Tailscale TLS cert provisioning (`just dev`).
- Build output is static files only; there is no SSR or server-side rendering.

### Planned work (milestone issues)

| Issue | What |
|-------|------|
| #15 | Screensaver/suspend sync via `StateMessage` D-Bus |
| #38 | Multiple simultaneous clients with different resolutions |
| #25 | Multi-backend chooser (user-managed paired-daemon list) |
| #22 | GUI deck editor (exploration spike) |
| #20 | Raise/switch to already-running app from the controller |
| #27 | Make `dbus-fast` optional (no-op on macOS) |
| #26 | macOS power sync (screensaver/sleep) |
| #32 | Windows platform backend |
| #69 | Confirmation prompt before dangerous actions and macros |
| #67 | Long-press and double-tap gestures on deck widgets |
| #64 | Reconnect, locked, and error feedback |
| #61 | Touch target sizing and spacing for chrome and widgets |

See [GitHub Issues](https://github.com/jonocodes/deckd/issues) for the full, current list.

## Deck wire protocol

For the full wire shape, the authoritative source is `daemon/deckd/protocol.py` — its Pydantic models define every field, type, and constraint. The TypeScript mirror is generated by `scripts/codegen_protocol_ts.py` into `client/src/protocol.generated.ts` (drift guard: `tests/test_protocol_ts_drift.py` + `just check-protocol`, #76); `client/src/protocol.ts` re-exports it and adds the schema-layer types (`Widget`, `Icon`) imported by the rest of the client. The daemon never interprets action bodies.

### Health issues (`health`, #195)

When the daemon knows input will fail silently because an OS permission is missing, it tells the client instead of only logging it. The platform backend reports a list of `HealthIssue` objects (fields in `daemon/deckd/protocol.py`), and the server polls that list every few seconds (`Server.HEALTH_POLL_INTERVAL_S`):

- **On change**, every session gets `{"type": "health", "issues": [...]}` with the full list. An empty list clears the banner.
- **On connect**, the current list is replayed only when it isn't empty; the client resets to "no issues" on every new connection, so a healthy daemon needs no frame.
- `affects` names the primitives that won't work (`pointer`, `scroll`, `key`, `raise_window`, `focus`). Unknown values render as-is, so a newer daemon can add one without a client release.
- `GET /diag` carries the same list under `health.issues`.

Issues reported today:

| `id` | Platform | When | Clears |
|---|---|---|---|
| `accessibility_missing` | macOS | `AXIsProcessTrusted()` is false for the responsible app (`deckd.app` when packaged, else the launching terminal), or an osascript keystroke failed with `(1002)` | Within one poll of the grant, without a restart. If buttons still do nothing, quit and reopen the app. |
| `automation_system_events_missing` | macOS | `AEDeterminePermissionToAutomateTarget` (asked without prompting) says the app may not send Apple events to System Events, or a focus query or keystroke failed with `(-1743)` | Within one poll of the grant. |

The proactive checks can be unavailable or wrong, so the osascript calls also report what they see (#196). A refusal is held until a later call proves the grant: a focus query that succeeds clears the Automation issue; while either refusal is held, each poll re-checks with an empty keystroke, which clears both once it succeeds.

### Action errors (`action_error`, #196)

When the OS refuses an action for want of a permission (today: a macOS key press, `key:` / `text:` / macro key steps / manual-control keys and typing), the daemon sends the *requesting* session `{"type": "action_error", "id": <widget id or null>, "reason": "permission_denied", "issue_id": <health issue id>, "message": "Key press blocked: …"}` and re-polls health at once, so the toast and the banner with the fix steps arrive together. A macro stops at the refused step, even with `continue_on_error`. The attempt is recorded with `outcome="permission_denied"` in `/actions/recent` and `deckd_action_outcome_total` on `/metrics`. For a widget press it follows the usual `ok` (dispatched) record, the same pairing a failed macro gets (`ok` then `failed-at-step`). With `--no-focus` there is no platform backend to report health, so the toast still arrives but no banner does.

## Where to read next

| Document | For |
|----------|-----|
| [ONBOARDING.md](ONBOARDING.md) | Repository map, mandatory read order, dev modes. |
| [ARCHITECTURE.md](ARCHITECTURE.md) | System diagram and module index. |
| [CONTEXT.md](../CONTEXT.md) | Domain lexicon (ubiquitous language). |
| [GUIDE.md](GUIDE.md) | Install, per-platform setup, deck/configuration walkthrough, client features, dev loop. |
| [README.md](../README.md) | User-facing showcase: pitch, screenshots, status, comparison. |
| [docs/adr/](adr/) | Architectural decision records (ADR-0001 through ADR-0009+). |
| [docs/SPIKES.md](SPIKES.md) | Spike proposals and outcomes. |
