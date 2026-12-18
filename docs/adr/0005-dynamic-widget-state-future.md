# Future: dynamic widget state for MPRIS and runtime content

> **Built by [ADR-0015](0015-app-state-from-accessibility.md)**: per-widget state now exists as a per-deck `widget_state` snapshot (face + lit), first driven by an app's own toggles read over AT-SPI. MPRIS state went to the separate now-playing surface instead.

The current protocol is stateless per widget — the daemon pushes a full deck and the client renders it unchanged until the next deck push. This is intentional for v1 simplicity.

A planned future extension is runtime widget state updates: the daemon pushes delta updates to individual widget properties (label, icon, value) without replacing the whole deck. The primary driver is MPRIS (`org.mpris.MediaPlayer2` on D-Bus) — showing currently playing track, artist, volume, and play/pause state on dedicated widgets.

## Protocol constraint

When extending the `deck` message or adding new message types for this feature, do not design in a way that forecloses per-widget state pushes. A likely shape:

```json
{ "type": "widget_state", "id": "now-playing", "label": "Bohemian Rhapsody", "icon": "pause" }
```

## Implementation notes (for when this is built)

- MPRIS2 interface: `org.mpris.MediaPlayer2.Player` on session D-Bus. Relevant properties: `PlaybackStatus`, `Metadata` (title, artist, album art URL), `Volume`.
- `dbus-fast` (already in the stack) supports property-change subscriptions via `PropertiesChanged` signals.
- Simple playback control (`play-pause`, `next`, `previous`) already works today via `action: { shell: "playerctl ..." }` — no daemon changes needed for that subset.
