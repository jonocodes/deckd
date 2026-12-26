# Architecture

How the daemon, the client and the platform integrations fit together, and where the boundaries between them are. The diagram is a [Mermaid](https://mermaid.js.org/) block — text-based, version-controlled, and renderable by any Mermaid viewer (GitHub, `mermaid-cli`, browser extension).

For the repository map and contributor workflow see [ONBOARDING.md](ONBOARDING.md); the documentation index is the [README](../README.md#documentation).

## System diagram

<!--
  Render with:  npx -p @mermaid-js/mermaid-cli mmdc -i docs/ARCHITECTURE.md -o docs/architecture.png
  The --preview option shows it live in a browser tab.
-->

```mermaid
graph TB
    subgraph "Phone / Tablet (Client)"
        BROWSER["Browser<br/>React SPA"]
    end

    subgraph "Deckd Daemon (Python)"
        HTTP["HTTP Server<br/>aiohttp"]
        WS["WebSocket Server<br/>aiohttp"]
        DECKS["Deck Store<br/>decks.py"]
        WATCHER["File Watcher<br/>watchfiles (YAML hot-reload)"]
        EVENTS["Event Stream<br/>events.py"]
        SENSORS["Sensor Polling<br/>platform.py (psutil)"]
    end

    subgraph "Action Dispatch"
        ACTIONS["actions.py"]
    end

    subgraph "Input Injection"
        UINPUT["/dev/uinput<br/>evdev (REL/KEY)"]
    end

    subgraph "D-Bus Services"
        DBUS_SESSION["Session Bus"]
        MPRIS["MPRIS2 Players<br/>Firefox, VLC, Spotify"]
        KDE_FOCUS["org.deckd.Focus<br/>(KWin script)"]
        GNOME_FOCUS["org.deckd.Focus<br/>(GNOME extension)"]
    end

    subgraph "OS / Shell"
        SHELL["shell: (subprocess)"]
    end

    subgraph "Config"
        YAML["YAML Decks<br/>decks/*.yaml<br/>decks.macos/*.yaml"]
    end

    BROWSER <-->|"WebSocket<br/>(JSON)<br/>protocol.py"| WS
    BROWSER -->|"GET /health /diag /decks /metrics"| HTTP
    BROWSER -->|"GET /media/{id}/art /mpris/{row_id}/art"| HTTP

    WS <-->|"DeckMessage<br/>WidgetUpdateMessage<br/>MediaStateMessage<br/>ChromeMediaMessage<br/>EventMessage"| BROWSER
    WS <-->|"Hello, press, jog, pad, type, key,<br/>media_command, select_view, clear_view"| BROWSER

    WS -->|"focus-driven deck selection"| DECKS
    WS -->|"sensor subscriptions"| SENSORS
    WS -->|"diagnostic event push"| EVENTS

    YAML -->|"read on startup + hot-reload"| DECKS
    WATCHER -->|"watchfiles → reload"| DECKS

    ACTIONS -->|"key, scroll, pointer, click<br/>(input.py sinks)"| UINPUT

    ACTIONS -->|"subprocess.run"| SHELL
    ACTIONS -->|"dbus-send / dbus-fast call"| DBUS_SESSION

    DECKS -->|"resolve_deck(app)"| WS

    DBUS_SESSION -->|"Player registration<br/>PlaybackStatus<br/>Metadata"| MPRIS
    MPRIS -->|"D-Bus signals<br/>(mpris.py)"| WS
    MPRIS -->|"album art proxy"| HTTP

    KDE_FOCUS -->|"activeWindow push<br/>via callDBus"| DBUS_SESSION
    GNOME_FOCUS -->|"activeWindow push<br/>via exported interface"| DBUS_SESSION
    DBUS_SESSION -->|"focus watch<br/>(platform.py)"| WS

    SENSORS -->|"cpu_percent<br/>mem_percent<br/>etc."| WS
    EVENTS -->|"focus change, deck reload,<br/>action attempt, MPRIS transitions"| WS
```

## Key flows

1. **Deck push**: Client connects via WebSocket → daemon resolves focused app → pushes `DeckMessage` with widget grid, app badge, chrome settings. When focus changes (platform backend detects new `AppInfo`), daemon pushes a new `DeckMessage`.

2. **Button press**: Client sends `press {id}` → daemon looks up widget by id in active deck → dispatches its action via `actions.py`.

3. **Scroll strip**: Client sends `jog {id, delta}` on drag → daemon emits `REL_WHEEL_HI_RES` via `/dev/uinput`. On release, client sends `jog_end {id, velocity}` → daemon runs momentum decay loop.

4. **Manual control**: Client sends `pad`, `pad_tap`, `pad_drag` → daemon translates to `REL_X/Y`, `BTN_LEFT/RIGHT`. Client sends `type` / `key` → daemon injects keystrokes via `/dev/uinput`. Feedback-loop guard: daemon drops keyboard input while its own client window is focused.

5. **MPRIS media**: Daemon follows `org.mpris.MediaPlayer2` players on the session bus through `NameOwnerChanged` / `PropertiesChanged` signals → pushes `ChromeMediaMessage` (passive playback indicator) and `MediaStateMessage` (per-player state) to connected sessions. `Position` never signals, so it is re-read on playback / track / rate changes, taken from `Seeked`, and polled every 5 s while playing; each frame carries the position as of its send and the client extrapolates between frames. Album art is proxied through HTTP routes (`/mpris/{row_id}/art`).

6. **VLC media**: Daemon polls VLC's HTTP API (subpath of `/media/...`) → pushes `MediaStateMessage` with VLC-specific state. Art is proxied through `/media/{id}/art`.

7. **Live meters/stats**: Daemon polls `SensorSource` instances (e.g. `cpu_percent` via psutil) → pushes `WidgetUpdateMessage` to sessions that have meter/stats widgets in their active deck.

8. **Hot-reload**: `watchfiles` monitors the decks directory → on any `.yaml` write, re-loads all decks, resolves current focus → pushes new `DeckMessage` to every connected session. Invalid YAML pushes `DeckMessage` with `error` set (last-good decks stay live).

9. **Diagnostic events**: Client sends `enable_events` → daemon pushes `EventMessage` frames for focus changes, deck reloads, action outcomes, auth events, and MPRIS transitions. Event stream is per-session and opt-in.

## Boundaries

- **The daemon owns behaviour; the client renders.** The client never interprets an action: it sends semantic events (`press`, `jog`, `pad`, `type`, …) and draws what the daemon pushes. A different client (a future ESP32 panel) only has to speak the same protocol.
- **Decks are config.** Nothing app-specific is hard-coded; every app's buttons live in YAML ([CONTEXT.md](../CONTEXT.md) → Action).
- **Two platform axes.** Focus, window listing and raising depend on the *compositor* (a GNOME Shell extension, a KWin script, `xdotool`, macOS System Events), behind the platform backend in `daemon/deckd/platform.py`. Input injection depends on the *OS* (kernel `uinput` on every Linux desktop, Quartz/osascript on macOS), behind the input sinks. A new platform slots in at those seams; see [PLATFORM-PARITY.md](PLATFORM-PARITY.md).
- **Optional surfaces are capability-gated.** A backend that can't do something doesn't advertise it, and the client shows an "unsupported on this platform" state rather than failing.
- **One protocol source.** `daemon/deckd/protocol.py` defines every message; the TypeScript types are generated from it.
- **One way in for client state.** The client's three data sources, the WebSocket (`client/src/socket.ts`), the playground's in-browser mock daemon (`client/src/playground/`) and the `?demo=` fixtures (`client/src/demo.ts`), all produce `ServerMessage`s. A single pure reducer, `client/src/client-state.ts`, applies them, so a new server message is handled in one place and demo and playground mode exercise the same code as a live daemon.

## Code owns behavior

Prose documentation describes intent, vocabulary, and decisions. It does not duplicate:

- **Endpoint paths and parameters** — see `daemon/deckd/server.py` for routes.
- **Flag names and defaults** — see `daemon/deckd/__main__.py` for argparse definitions; the running daemon is self-documenting via `--help`.
- **Wire message shapes** — see `daemon/deckd/protocol.py` for the executable Pydantic models (`ServerMessage`, `ClientMessage`, and all their variants).
- **Deck field validation** — see `daemon/deckd/decks.py` for the Pydantic models (`Deck`, `Widget`, `Action`). Valid YAML is whatever passes `Deck.model_validate()`.
- **Action dispatch behavior** — see `ACTION_KINDS` in `daemon/deckd/actions.py`, which buttons and macro steps both run through.

Where a doc does name a code fact (a metric, an endpoint, a `just` recipe, an env var), `tests/test_docs_drift.py` fails once the code stops having it.

When in doubt, read the code. Tests (`tests/`) are the next best source — they exercise the public interfaces at the agreed seams.
