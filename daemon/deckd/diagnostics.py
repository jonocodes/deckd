"""Diagnostic snapshots, recent-event rings and Prometheus metrics.

HTTP-free so tests can inspect the plain dicts directly. Nothing here may
carry the password or injected input.
"""
from __future__ import annotations

import asyncio
import collections
import dataclasses
import logging
import socket
import time
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from . import __version__
from .media import position_at

if TYPE_CHECKING:
    from .decks import Deck, DeckStore
    from .media import MediaState
    from .mpris import ChromeMediaState, MprisBackend
    from .platform import AppInfo, PlatformBackend
    from .sensors import SensorManager

log = logging.getLogger("deckd.diagnostics")

DBCALL_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0)


@dataclasses.dataclass(frozen=True)
class ActionRecord:
    """``command_text`` can be literal typed text, so it and ``error`` stay off the wire."""

    ts: float
    deck_id: str
    widget_id: str
    primitive: str
    outcome: str
    command_text: str | None
    error: str | None

    def to_wire(self) -> dict[str, Any]:
        return {
            "ts": self.ts,
            "deck_id": self.deck_id,
            "widget_id": self.widget_id,
            "primitive": self.primitive,
            "outcome": self.outcome,
        }


@dataclasses.dataclass(frozen=True)
class MprisEventRecord:
    """``data`` never carries the password, raw input or URL payloads."""

    ts: float
    kind: str
    row_id: str | None
    data: dict[str, Any]

    def to_wire(self) -> dict[str, Any]:
        return {
            "ts": self.ts,
            "kind": self.kind,
            "row_id": self.row_id,
            "data": self.data,
        }


@dataclasses.dataclass
class Metrics:
    """Owned by ``Server``, not module-global, so tests get a fresh instance."""

    daemon_up: int = 1  # gauge, always 1 in production
    sessions_active: int = 0  # gauge, mirrored from server.session_count
    uptime_started_at: float = dataclasses.field(default_factory=time.time)

    deck_reload_total: int = 0
    deck_error_total: int = 0
    deck_reload_ok_total: int = 0
    focus_events_total: int = 0
    focus_deckd_window_guard_total: int = 0

    ws_auth_failures_total: int = 0
    http_auth_failures_total: int = 0

    action_total: dict[str, int] = dataclasses.field(
        default_factory=lambda: collections.Counter()
    )
    action_outcome_total: dict[str, int] = dataclasses.field(
        default_factory=lambda: collections.Counter()
    )

    mpris_player_added_total: int = 0
    mpris_player_removed_total: int = 0
    mpris_command_total: dict[str, int] = dataclasses.field(
        default_factory=lambda: collections.Counter()
    )
    mpris_command_error_total: dict[str, int] = dataclasses.field(
        default_factory=lambda: collections.Counter()
    )
    mpris_dbus_error_total: int = 0
    mpris_metadata_changed_total: int = 0
    mpris_playback_changed_total: int = 0
    mpris_art_errors_total: int = 0

    sensor_stale_total: int = 0
    uinput_available: int = 0  # 1 when UinputSink wired, 0 on fallback

    dbcall_bucket_counts: list[int] = dataclasses.field(
        default_factory=lambda: [0] * len(DBCALL_BUCKETS)
    )
    dbcall_count: int = 0
    dbcall_sum: float = 0.0

    def record_action(self, primitive: str, outcome: str) -> None:
        self.action_total[primitive] = self.action_total.get(primitive, 0) + 1
        key = f"{primitive}/{outcome}"
        self.action_outcome_total[key] = self.action_outcome_total.get(key, 0) + 1

    def record_mpris_command(self, command: str, ok: bool) -> None:
        self.mpris_command_total[command] = self.mpris_command_total.get(command, 0) + 1
        if not ok:
            self.mpris_command_error_total[command] = (
                self.mpris_command_error_total.get(command, 0) + 1
            )

    def record_dbcall(self, seconds: float) -> None:
        for i, le in enumerate(DBCALL_BUCKETS):
            if seconds <= le:
                self.dbcall_bucket_counts[i] += 1
                break
        self.dbcall_count += 1
        self.dbcall_sum += seconds

    def render(self) -> str:
        """Prometheus text format 0.0.4."""
        out: list[str] = []
        out.append("# HELP deckd_up Daemon process liveness")
        out.append("# TYPE deckd_up gauge")
        out.append(f"deckd_up {self.daemon_up}")
        out.append("# HELP deckd_uptime_seconds Seconds since process start")
        out.append("# TYPE deckd_uptime_seconds gauge")
        out.append(f"deckd_uptime_seconds {time.time() - self.uptime_started_at:.3f}")
        out.append("# HELP deckd_sessions_active Connected WebSocket sessions")
        out.append("# TYPE deckd_sessions_active gauge")
        out.append(f"deckd_sessions_active {self.sessions_active}")

        out.append("# HELP deckd_deck_reload_total Deck reload attempts")
        out.append("# TYPE deckd_deck_reload_total counter")
        out.append(f"deckd_deck_reload_total{self._lbl('status', 'ok')} {self.deck_reload_ok_total}")
        out.append(f"deckd_deck_reload_total{self._lbl('status', 'error')} {self.deck_reload_total - self.deck_reload_ok_total}")
        out.append("# HELP deckd_deck_error_total Deck YAML validation errors")
        out.append("# TYPE deckd_deck_error_total counter")
        out.append(f"deckd_deck_error_total {self.deck_error_total}")

        out.append("# HELP deckd_focus_events_total Focus changes seen by daemon")
        out.append("# TYPE deckd_focus_events_total counter")
        out.append(f"deckd_focus_events_total {self.focus_events_total}")
        out.append("# HELP deckd_focus_deckd_window_guard_total Times the daemon's own browser window focused")
        out.append("# TYPE deckd_focus_deckd_window_guard_total counter")
        out.append(
            f"deckd_focus_deckd_window_guard_total {self.focus_deckd_window_guard_total}"
        )

        out.append("# HELP deckd_ws_auth_failures_total WebSocket auth rejections")
        out.append("# TYPE deckd_ws_auth_failures_total counter")
        out.append(f"deckd_ws_auth_failures_total {self.ws_auth_failures_total}")
        out.append("# HELP deckd_http_auth_failures_total HTTP auth rejections")
        out.append("# TYPE deckd_http_auth_failures_total counter")
        out.append(f"deckd_http_auth_failures_total {self.http_auth_failures_total}")

        out.append("# HELP deckd_action_total Action dispatches by primitive")
        out.append("# TYPE deckd_action_total counter")
        for primitive in sorted(self.action_total):
            out.append(
                f"deckd_action_total{self._lbl('primitive', primitive)} {self.action_total[primitive]}"
            )
        out.append("# HELP deckd_action_outcome_total Action outcomes by primitive+outcome")
        out.append("# TYPE deckd_action_outcome_total counter")
        for key in sorted(self.action_outcome_total):
            primitive, outcome = key.split("/", 1)
            out.append(
                f"deckd_action_outcome_total"
                f"{self._lbl_multi(('primitive', primitive), ('outcome', outcome))} "
                f"{self.action_outcome_total[key]}"
            )

        out.append("# HELP deckd_mpris_player_added_total MPRIS players registered")
        out.append("# TYPE deckd_mpris_player_added_total counter")
        out.append(f"deckd_mpris_player_added_total {self.mpris_player_added_total}")
        out.append("# HELP deckd_mpris_player_removed_total MPRIS players unregistered")
        out.append("# TYPE deckd_mpris_player_removed_total counter")
        out.append(f"deckd_mpris_player_removed_total {self.mpris_player_removed_total}")
        out.append("# HELP deckd_mpris_metadata_changed_total MPRIS Metadata updates")
        out.append("# TYPE deckd_mpris_metadata_changed_total counter")
        out.append(
            f"deckd_mpris_metadata_changed_total {self.mpris_metadata_changed_total}"
        )
        out.append("# HELP deckd_mpris_playback_changed_total MPRIS PlaybackStatus transitions")
        out.append("# TYPE deckd_mpris_playback_changed_total counter")
        out.append(
            f"deckd_mpris_playback_changed_total {self.mpris_playback_changed_total}"
        )
        out.append("# HELP deckd_mpris_command_total MPRIS commands dispatched")
        out.append("# TYPE deckd_mpris_command_total counter")
        for command in sorted(self.mpris_command_total):
            out.append(
                f"deckd_mpris_command_total{self._lbl('command', command)} {self.mpris_command_total[command]}"
            )
        out.append("# HELP deckd_mpris_command_error_total MPRIS command errors")
        out.append("# TYPE deckd_mpris_command_error_total counter")
        for command in sorted(self.mpris_command_error_total):
            out.append(
                f"deckd_mpris_command_error_total{self._lbl('command', command)} {self.mpris_command_error_total[command]}"
            )
        out.append("# HELP deckd_mpris_dbus_error_total MPRIS D-Bus errors")
        out.append("# TYPE deckd_mpris_dbus_error_total counter")
        out.append(f"deckd_mpris_dbus_error_total {self.mpris_dbus_error_total}")
        out.append("# HELP deckd_mpris_art_errors_total MPRIS art resolution failures")
        out.append("# TYPE deckd_mpris_art_errors_total counter")
        out.append(f"deckd_mpris_art_errors_total {self.mpris_art_errors_total}")

        out.append("# HELP deckd_sensor_stale_total Sensor stale-flag flips")
        out.append("# TYPE deckd_sensor_stale_total counter")
        out.append(f"deckd_sensor_stale_total {self.sensor_stale_total}")
        out.append("# HELP deckd_uinput_available UinputSink wired (1) or fallback (0)")
        out.append("# TYPE deckd_uinput_available gauge")
        out.append(f"deckd_uinput_available {self.uinput_available}")

        out.append("# HELP deckd_dbcall_seconds D-Bus action call latency")
        out.append("# TYPE deckd_dbcall_seconds histogram")
        # Prometheus histogram buckets are cumulative.
        running = 0
        for le, c in zip(DBCALL_BUCKETS, self.dbcall_bucket_counts):
            running += c
            out.append(f'deckd_dbcall_seconds_bucket{{le="{le}"}} {running}')
        out.append(f'deckd_dbcall_seconds_bucket{{le="+Inf"}} {self.dbcall_count}')
        out.append(f"deckd_dbcall_seconds_count {self.dbcall_count}")
        out.append(f"deckd_dbcall_seconds_sum {self.dbcall_sum:.6f}")
        return "\n".join(out) + "\n"

    @staticmethod
    def _lbl(name: str, value: str) -> str:
        # Escape \ and " inside label values per the text-format spec.
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'{{{name}="{escaped}"}}'

    @staticmethod
    def _lbl_multi(*pairs: tuple[str, str]) -> str:
        """The spec requires all labels inside one brace group."""
        if not pairs:
            return ""
        parts = []
        for name, value in pairs:
            escaped = value.replace("\\", "\\\\").replace('"', '\\"')
            parts.append(f'{name}="{escaped}"')
        return "{" + ",".join(parts) + "}"


_DEFAULT_ACTION_BUFFER = 64
_DEFAULT_MPRIS_BUFFER = 64


class RecentActions:
    def __init__(self, cap: int = _DEFAULT_ACTION_BUFFER) -> None:
        self._cap = cap
        self._buf: collections.deque[ActionRecord] = collections.deque(maxlen=cap)

    def add(self, record: ActionRecord) -> None:
        self._buf.append(record)

    def snapshot(self, limit: int | None = None) -> list[ActionRecord]:
        if limit is None or limit >= len(self._buf):
            return list(self._buf)
        return list(self._buf)[-limit:]


class MprisEvents:
    def __init__(self, cap: int = _DEFAULT_MPRIS_BUFFER) -> None:
        self._cap = cap
        self._buf: collections.deque[MprisEventRecord] = collections.deque(maxlen=cap)

    def add(self, record: MprisEventRecord) -> None:
        self._buf.append(record)

    def snapshot(self, limit: int | None = None) -> list[MprisEventRecord]:
        if limit is None or limit >= len(self._buf):
            return list(self._buf)
        return list(self._buf)[-limit:]


def safe_str(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return str(value)


async def build_diag_snapshot(
    *,
    server: "Any",  # Server, but typed structurally to avoid a cycle
    started_at: float,
    bound_port: int | None = None,
) -> dict[str, Any]:
    focus_task = getattr(server, "_focus_task", None)
    decks_task = getattr(server, "_decks_task", None)
    sensor_task = getattr(server, "_sensor_task", None)
    media_task = getattr(server, "_media_task", None)
    health_task = getattr(server, "_health_task", None)

    def task_state(t: asyncio.Task[None] | None) -> str:
        if t is None:
            return "not_started"
        if t.cancelled():
            return "cancelled"
        if t.done():
            return f"done:{t.exception() or 'no_exception'}"
        return "running"

    focus_backend = getattr(server, "focus_backend", None)
    focus_started_ok = getattr(server, "_focus_started_ok", None)
    focus_query_error = getattr(focus_backend, "_focus_query_error", None)
    # The one field for "is context switching working right now";
    # ``started_ok`` alone stays true after the task dies.
    focus_healthy: bool | None = None
    if focus_backend is not None:
        focus_healthy = (
            focus_started_ok is not False
            and focus_task is not None
            and not focus_task.done()
            and focus_query_error is None
        )
    focus_block: dict[str, Any] = {
        "backend": type(focus_backend).__name__ if focus_backend is not None else None,
        "platform": safe_str(getattr(server, "_focus_platform", None)),
        "last_app": _app_info_to_dict(getattr(server, "current_app", None)),
        "started_ok": focus_started_ok,
        "healthy": focus_healthy,
        "query_error": focus_query_error,
    }

    key_sink = getattr(server, "key_sink", None)
    sink_name = type(key_sink).__name__ if key_sink is not None else None
    input_block: dict[str, Any] = {
        "sink": sink_name,
        "uinput_devnode": _uinput_devnode(key_sink),
        "keyboard_layout": _keyboard_layout(),
    }

    store = getattr(server, "decks", None)
    decks_block: dict[str, Any] = {
        "dir": str(getattr(server, "decks_dir", "")),
        "overlay_dir": str(getattr(server, "overlay_dir", ""))
        if getattr(server, "overlay_dir", None) is not None
        else None,
        "ids": [deck.id for deck in store.decks] if store is not None else [],
        "current_app_id": getattr(server, "current_app_id", None),
        "current_deck_id": getattr(server, "current_deck", None)
        and getattr(server, "current_deck").id,
        "error": getattr(server, "current_error", None),
    }

    sessions = list(getattr(server, "sessions", ()))
    sessions_block = [
        {
            "remote": safe_str(getattr(s.ws, "remote", None)),
            "pinned_deck_id": s.pinned_deck_id,
            "view": s.view,
            "trace_id": s.trace_id,
        }
        for s in sessions
    ]

    meters = getattr(server, "meters", None)
    sensors: "SensorManager | None" = getattr(meters, "sensors", None)
    sensors_block = {
        "registered": sorted(sensors.sources) if sensors is not None else [],
        "subscribed": sorted(getattr(meters, "subscribed", ())),
    }

    mpris_block = await build_mpris_diag(getattr(server, "mpris", None))

    scroll = getattr(server, "scroll", None)
    scroll_block = {
        "friction": getattr(scroll, "_momentum_friction", None),
        "cutoff": getattr(scroll, "_momentum_cutoff", None),
        "active_momenta": len(getattr(scroll, "_momentum_tasks", {})),
    }

    # The same list the clients' banner shows, so "why is the banner up?" has one answer.
    health_block = {
        "issues": [
            issue.model_dump() for issue in getattr(server, "_health_issues", [])
        ],
    }

    auth_required = getattr(server, "password", None) is not None
    auth_block: dict[str, Any] = {"enabled": auth_required}

    return {
        "ok": True,
        "version": __version__,
        "uptime_s": round(time.time() - started_at, 3),
        "started_at": started_at,
        "pid": _safe_pid(),
        "hostname": _hostname(),
        "os": _os_pretty(),
        "desktop": _desktop_env(),
        "host": getattr(server, "host", None),
        "port": bound_port if bound_port is not None else getattr(server, "port", None),
        # ``bind`` is the configured specs; ``addresses`` is what's actually listening.
        "bind": list(getattr(server, "_bind_specs", ())),
        "addresses": [
            f"{host}:{port}"
            for host, port in _safe_bound_addresses(server, bound_port)
        ],
        "url": _pairing_url(server, bound_port or getattr(server, "port", 0)),
        "auth": auth_block,
        "focus": focus_block,
        "input": input_block,
        "scroll": scroll_block,
        "sensors": sensors_block,
        "media": mpris_block,
        "decks": decks_block,
        "health": health_block,
        "sessions": sessions_block,
        "tasks": {
            "focus_watcher": task_state(focus_task),
            "decks_watcher": task_state(decks_task),
            "sensor_pump": task_state(sensor_task),
            "media_pump": task_state(media_task),
            "health_watcher": task_state(health_task),
        },
    }


async def build_mpris_diag(backend: "MprisBackend | None") -> dict[str, Any]:
    if backend is None:
        return {"available": False, "backend": None, "players": [], "last_error": None}
    out: dict[str, Any] = {
        "available": True,
        "backend": type(backend).__name__,
        "started_ok": getattr(backend, "_started_ok", True),
        # ``None`` = start not attempted yet; ``False`` = ``start()`` raised.
        "dbus_connected": getattr(backend, "_started_ok", None),
        "last_error": getattr(backend, "_last_error", None),
        "players": [],
        "selected_player": None,
        "any_playing": False,
        "metadata_age_buckets": {"fresh": 0, "stale": 0, "unknown": 0},
    }
    try:
        row_ids = backend.row_ids()
    except Exception as exc:
        out["last_error"] = repr(exc)
        return out
    any_playing = False
    first_with_state: str | None = None
    fresh = stale = unknown = 0
    for row_id in row_ids:
        state = await backend.read_state(row_id)
        if state is None:
            unknown += 1
            out["players"].append(
                {
                    "row_id": row_id,
                    "state": "unknown",
                    "can_go_next": None,
                    "can_go_previous": None,
                    "can_seek": None,
                    "can_control": None,
                    "can_play": None,
                    "can_pause": None,
                    "playing": None,
                }
            )
            continue
        if state.stale:
            stale += 1
            age = "stale"
        else:
            fresh += 1
            age = "fresh"
        if state.playing:
            any_playing = True
        if first_with_state is None:
            first_with_state = row_id
        out["players"].append(
            {
                "row_id": row_id,
                "state": age,
                "playing": state.playing,
                "can_go_next": state.can_go_next,
                "can_go_previous": state.can_go_previous,
                "can_seek": state.can_seek,
                "can_control": state.can_control,
                "can_play": state.can_play,
                "can_pause": state.can_pause,
                "app_name": state.app_name,
            }
        )
    out["selected_player"] = first_with_state
    out["any_playing"] = any_playing
    out["metadata_age_buckets"] = {"fresh": fresh, "stale": stale, "unknown": unknown}
    return out


def build_decks_snapshot(store: "DeckStore", *, full: bool = False) -> dict[str, Any]:
    """Without ``full`` (the editor's view) no shell/dbus/key strings are included."""
    decks = []
    for deck in store.decks:
        decks.append(
            {
                "id": deck.id,
                "match": list(deck.match),
                "display_name": deck.display_name,
                "theme": deck.theme,
                "icon": deck.icon.model_dump() if deck.icon else None,
                "jogstrip": deck.jogstrip,
                "overflow": deck.overflow,
                "widgets": [_safe_widget(w, full=full) for w in deck.widgets],
            }
        )
    return {"ok": True, "decks": decks}


def _safe_widget(widget: Any, *, full: bool = False) -> dict[str, Any]:
    """Unset optional fields aren't materialised, so the editor's save
    round-trip stays faithful to the hand-written YAML."""
    w = widget.model_dump(exclude_defaults=True, exclude={"action", "macro"}, by_alias=True)
    w["has_action"] = widget.action is not None
    w["kind_specific"] = _widget_kind_specific(widget)
    if full:
        w["action"] = (
            widget.action.model_dump(exclude_unset=True, by_alias=True) if widget.action else None
        )
        w["macro"] = (
            widget.macro.model_dump(exclude_unset=True) if widget.macro else None
        )
    return w


def _widget_kind_specific(widget: Any) -> dict[str, Any]:
    """Per-kind summary that is safe to expose (no raw shell/dbus strings)."""
    info: dict[str, Any] = {}
    kind = widget.kind
    if kind == "meter":
        info["source"] = widget.source
    elif kind == "stats":
        info["metrics"] = [
            {"source": m.source, "label": m.label} for m in (widget.metrics or [])
        ]
    elif kind == "nowplaying":
        info["empty_state"] = widget.empty_state
    elif kind == "media":
        info["controls"] = list(widget.controls or [])
    return info


async def build_mpris_players_snapshot(
    backend: "MprisBackend | None",
    *,
    raise_via: "Callable[[str], Awaitable[str | None]] | None" = None,
) -> dict[str, Any]:
    """``art_url`` is deliberately omitted: it's server-only, served via the art proxy."""
    if backend is None:
        return {"ok": True, "available": False, "players": []}
    players: list[dict[str, Any]] = []
    try:
        row_ids = backend.row_ids()
    except Exception as exc:
        return {"ok": True, "available": True, "players": [], "error": repr(exc)}
    for row_id in row_ids:
        state = await backend.read_state(row_id)
        if state is None:
            players.append({"row_id": row_id, "available": False})
            continue
        players.append(
            {
                "row_id": row_id,
                "available": state.available,
                "stale": state.stale,
                "playing": state.playing,
                "app_name": state.app_name,
                "desktop_entry": state.desktop_entry,
                "can_go_next": state.can_go_next,
                "can_go_previous": state.can_go_previous,
                "can_seek": state.can_seek,
                "can_control": state.can_control,
                "can_play": state.can_play,
                "can_pause": state.can_pause,
                "position": position_at(state, time.monotonic()),
                "duration": state.duration,
                "rate": state.rate,
                "minimum_rate": state.minimum_rate,
                "maximum_rate": state.maximum_rate,
                # 0..100; deliberately ``None`` for browsers.
                "volume": state.volume,
                "has_art": state.art_url is not None,
            }
        )
        if raise_via is not None:
            players[-1]["raise"] = await raise_via(row_id)
    return {"ok": True, "available": True, "players": players}


def _app_info_to_dict(app: "AppInfo | None") -> dict[str, Any] | None:
    if app is None:
        return None
    return {
        "app_id": app.app_id,
        "wm_class": app.wm_class,
        "title": app.title,
        "pid": app.pid,
    }


def _keyboard_layout() -> dict[str, str | None] | None:
    from .input import keymap_provider

    describe = getattr(keymap_provider(), "describe", None)
    return describe() if describe is not None else None


def _uinput_devnode(sink: Any) -> str | None:
    device = getattr(sink, "_device", None)
    if device is None:
        return None
    return getattr(device, "devnode", None)


def _safe_pid() -> int | None:
    import os
    try:
        return os.getpid()
    except OSError:
        return None


def _hostname() -> str:
    try:
        return socket.gethostname()
    except OSError:
        return "unknown"


def _os_pretty() -> str:
    import platform
    try:
        info = platform.freedesktop_os_release()
        return info.get("PRETTY_NAME") or info.get("NAME") or platform.system()
    except (OSError, AttributeError):
        return f"{platform.system()} {platform.release()}".strip()


def _desktop_env() -> str:
    import os
    for var in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION"):
        val = os.environ.get(var)
        if val:
            return val
    return "unknown"


def _safe_bound_addresses(
    server: "Any", port_override: int | None = None
) -> list[tuple[str, int]]:
    """Best-effort: ``/diag`` must never raise. ``port_override`` is the real
    port while ``server.port`` is still the ``0`` sentinel."""
    getter = getattr(server, "_bound_addresses", None)
    if callable(getter):
        try:
            pairs: list[tuple[str, int]] = list(getter())  # type: ignore[arg-type]
        except Exception:
            pairs = []
        if pairs:
            if port_override is not None and port_override > 0:
                return [(host, port_override) for host, _ in pairs]
            return pairs
    host = getattr(server, "host", None)
    port = getattr(server, "port", None)
    if host and port:
        return [(host, port_override or port)]
    return []


def _pairing_url(server: "Any", port: int) -> str | None:
    from .bind import url_for as _bind_url_for

    if not port:
        return None
    try:
        binds = server._resolved_binds()
    except Exception:
        return None
    return _bind_url_for(binds, port) or None