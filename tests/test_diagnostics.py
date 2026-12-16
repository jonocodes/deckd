"""Unit tests for the diagnostics module (issue #70/71/72/73).

Covers the wire-format renderers, ring-buffer semantics, the
``build_*_snapshot`` helpers, and the JSON-logging formatter. Server-
integration tests live in ``test_diag_endpoints.py`` /
``test_event_stream.py``.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging

import pytest

from deckd.diagnostics import (
    ActionRecord,
    Metrics,
    MprisEventRecord,
    MprisEvents,
    RecentActions,
    build_diag_snapshot,
    build_decks_snapshot,
    build_mpris_players_snapshot,
)
from deckd.logging_setup import JsonFormatter, setup_logging
from deckd.media import MediaState


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def test_metrics_render_minimal() -> None:
    m = Metrics()
    out = m.render()
    # Sanity-check the format shape: every metric has a # HELP /
    # # TYPE preamble and at least one sample line.
    assert "# HELP deckd_up" in out
    assert "# TYPE deckd_up gauge" in out
    assert "deckd_up 1" in out
    assert "# TYPE deckd_sessions_active gauge" in out
    assert "deckd_sessions_active 0" in out
    # Counters that haven't fired are still rendered (zero value).
    assert "deckd_deck_reload_total{status=\"ok\"} 0" in out
    assert "deckd_deck_reload_total{status=\"error\"} 0" in out


def test_metrics_record_action_increments_counters() -> None:
    m = Metrics()
    m.record_action("shell", "ok")
    m.record_action("shell", "ok")
    m.record_action("key", "guard_dropped")
    out = m.render()
    assert "deckd_action_total{primitive=\"shell\"} 2" in out
    assert "deckd_action_total{primitive=\"key\"} 1" in out
    assert 'deckd_action_outcome_total{primitive="shell",outcome="ok"} 2' in out
    assert (
        'deckd_action_outcome_total{primitive="key",outcome="guard_dropped"} 1'
        in out
    )


def test_metrics_record_mpris_command_tracks_errors() -> None:
    m = Metrics()
    m.record_mpris_command("play-pause", ok=True)
    m.record_mpris_command("play-pause", ok=False)
    out = m.render()
    assert 'deckd_mpris_command_total{command="play-pause"} 2' in out
    assert 'deckd_mpris_command_error_total{command="play-pause"} 1' in out


def test_metrics_dbcall_histogram_buckets() -> None:
    m = Metrics()
    for s in (0.001, 0.02, 0.07, 0.3, 0.7):
        m.record_dbcall(s)
    out = m.render()
    # All five samples plus the +Inf bucket line.
    assert "deckd_dbcall_seconds_count 5" in out
    # Cumulative-bucket histogram semantics: at least one sample in
    # every bucket up to 1s.
    for le in ("0.005", "0.01", "0.025", "0.05", "0.1", "0.25", "0.5", "1.0"):
        assert f'deckd_dbcall_seconds_bucket{{le="{le}"}}' in out
    assert 'deckd_dbcall_seconds_bucket{le="+Inf"} 5' in out


def test_metrics_label_value_escaping() -> None:
    """Quotes / backslashes in label values are escaped per the text-format spec."""
    m = Metrics()
    m.record_action('weird"action\\name', "ok")
    out = m.render()
    assert 'primitive="weird\\"action\\\\name"' in out


# ---------------------------------------------------------------------------
# Ring buffers
# ---------------------------------------------------------------------------


def test_recent_actions_ring_overflow_drops_oldest() -> None:
    buf = RecentActions(cap=3)
    for i in range(5):
        buf.add(
            ActionRecord(
                ts=float(i),
                deck_id="default",
                widget_id=f"w{i}",
                primitive="shell",
                outcome="ok",
                command_text=f"cmd-{i}",
                error=None,
            )
        )
    snap = buf.snapshot()
    assert len(snap) == 3
    assert [r.widget_id for r in snap] == ["w2", "w3", "w4"]
    # Limit shrinks without breaking the cap.
    snap = buf.snapshot(limit=2)
    assert [r.widget_id for r in snap] == ["w3", "w4"]


def test_action_record_to_wire_redacts_command_text() -> None:
    rec = ActionRecord(
        ts=0.0,
        deck_id="default",
        widget_id="open-url",
        primitive="shell",
        outcome="ok",
        command_text='echo "secret"',
        error="boom",
    )
    wire = rec.to_wire()
    assert set(wire.keys()) == {"ts", "deck_id", "widget_id", "primitive", "outcome"}
    assert "command_text" not in wire
    assert "error" not in wire


def test_mpris_events_ring_overflow() -> None:
    buf = MprisEvents(cap=2)
    buf.add(MprisEventRecord(ts=0.0, kind="player_added", row_id="vlc", data={}))
    buf.add(MprisEventRecord(ts=1.0, kind="player_added", row_id="firefox", data={}))
    buf.add(MprisEventRecord(ts=2.0, kind="player_removed", row_id="vlc", data={}))
    snap = buf.snapshot()
    assert [r.row_id for r in snap] == ["firefox", "vlc"]
    assert [r.kind for r in snap] == ["player_added", "player_removed"]


# ---------------------------------------------------------------------------
# Snapshot builders
# ---------------------------------------------------------------------------


def test_build_decks_snapshot_hides_action_bodies() -> None:
    """``/decks`` widgets report ``has_action`` but never the action payload."""
    from deckd.decks import Action, Deck, Widget

    deck = Deck(
        id="test",
        match=["test"],
        widgets=[
            Widget(
                id="button-1",
                kind="button",
                action=Action(shell="xdg-open https://secret.example"),
            ),
            Widget(
                id="meter-1",
                kind="meter",
                source="cpu_percent",
            ),
        ],
    )

    class _Store:
        def __init__(self, decks: list[Deck]) -> None:
            self._decks = decks

        @property
        def decks(self) -> list[Deck]:
            return list(self._decks)

    snap = build_decks_snapshot(_Store([deck]))
    widgets = snap["decks"][0]["widgets"]
    assert widgets[0]["id"] == "button-1"
    assert widgets[0]["has_action"] is True
    # Crucially no "action" / "shell" / "dbus" / "key" field.
    assert "action" not in widgets[0]
    assert "shell" not in widgets[0]
    assert widgets[1]["kind_specific"]["source"] == "cpu_percent"


def test_build_decks_snapshot_omits_unset_widget_fields() -> None:
    """The widget summary uses ``exclude_defaults=True`` so optional fields
    the author never set (``label``, ``icon``, ``color``, ``size``,
    ``source``, ``min``, ``max``, ``metrics``) are not materialised. This
    is what makes the editor's opaque pass-through round-trip truly
    faithful — a bare button or a labelled button both round-trip
    cleanly without editor-save noise (#103 done-when)."""
    from deckd.decks import Action, Deck, Widget

    deck = Deck(
        id="test",
        match=["test"],
        widgets=[
            Widget(id="bare", kind="button"),
            Widget(id="labelled", kind="button", label="Hi", color="#ff0000"),
            Widget(
                id="meter-1",
                kind="meter",
                source="cpu_percent",
                min=0,
                max=100,
            ),
            Widget(
                id="stats-1",
                kind="stats",
                metrics=[{"source": "cpu_percent", "label": "CPU"}],
            ),
        ],
    )

    class _Store:
        def __init__(self, decks: list[Deck]) -> None:
            self._decks = decks

        @property
        def decks(self) -> list[Deck]:
            return list(self._decks)

    snap = build_decks_snapshot(_Store([deck]), full=True)
    widgets = {w["id"]: w for w in snap["decks"][0]["widgets"]}

    # Bare button: no optional fields at all.
    assert widgets["bare"] == {
        "id": "bare",
        "kind": "button",
        "has_action": False,
        "kind_specific": {},
        "action": None,
        "macro": None,
    }

    # Authored label/color ride through; icon/size still unset → omitted.
    assert widgets["labelled"]["label"] == "Hi"
    assert widgets["labelled"]["color"] == "#ff0000"
    assert "icon" not in widgets["labelled"]
    assert "size" not in widgets["labelled"]

    # Meter with authored source/min/max ride through.
    meter = widgets["meter-1"]
    assert meter["source"] == "cpu_percent"
    assert meter["min"] == 0
    assert meter["max"] == 100

    # Stats with authored metrics ride through (label included).
    stats = widgets["stats-1"]
    assert stats["metrics"] == [{"source": "cpu_percent", "label": "CPU"}]


def test_build_decks_snapshot_full_omits_unset_action_defaults() -> None:
    """Full dump uses ``model_dump(exclude_unset=True)`` so an authored
    action like ``shell: xdg-open ...`` echoes only ``shell`` — not the
    ``Action`` model's ``restore_clipboard`` / ``restore_clipboard_delay_ms``
    defaults. Otherwise every editor save materialises defaults into the
    human-owned YAML, violating #85 round-trip fidelity (#103 done-when:
    unrendered fields survive a save untouched)."""
    from deckd.decks import Action, Deck, Widget

    deck = Deck(
        id="test",
        match=["test"],
        widgets=[
            Widget(
                id="button-1",
                kind="button",
                action=Action(shell="xdg-open https://secret.example"),
            ),
        ],
    )

    class _Store:
        def __init__(self, decks: list[Deck]) -> None:
            self._decks = decks

        @property
        def decks(self) -> list[Deck]:
            return list(self._decks)

    snap = build_decks_snapshot(_Store([deck]), full=True)
    action = snap["decks"][0]["widgets"][0]["action"]
    assert action == {"shell": "xdg-open https://secret.example"}
    assert "restore_clipboard" not in action
    assert "restore_clipboard_delay_ms" not in action
    assert "key" not in action  # None + unset, excluded


def test_build_decks_snapshot_full_omits_unset_macro_default() -> None:
    """A macro authored with only ``steps`` echoes only ``steps`` — the
    ``continue_on_error: false`` default is not materialised."""
    from deckd.decks import Deck, Macro, MacroStep, Widget

    deck = Deck(
        id="test",
        match=["test"],
        widgets=[
            Widget(
                id="button-1",
                kind="button",
                macro=Macro(steps=[MacroStep(type="key", value="ctrl+a")]),
            ),
        ],
    )

    class _Store:
        def __init__(self, decks: list[Deck]) -> None:
            self._decks = decks

        @property
        def decks(self) -> list[Deck]:
            return list(self._decks)

    snap = build_decks_snapshot(_Store([deck]), full=True)
    macro = snap["decks"][0]["widgets"][0]["macro"]
    assert macro == {"steps": [{"type": "key", "value": "ctrl+a"}]}
    assert "continue_on_error" not in macro


def test_build_decks_snapshot_full_preserves_authored_default() -> None:
    """When the author DID set a default-valued field, ``exclude_unset``
    keeps it — the round-trip preserves intentional configuration."""
    from deckd.decks import Action, Deck, Widget

    deck = Deck(
        id="test",
        match=["test"],
        widgets=[
            Widget(
                id="button-1",
                kind="button",
                action=Action(shell="firefox", restore_clipboard=False),
            ),
        ],
    )

    class _Store:
        def __init__(self, decks: list[Deck]) -> None:
            self._decks = decks

        @property
        def decks(self) -> list[Deck]:
            return list(self._decks)

    snap = build_decks_snapshot(_Store([deck]), full=True)
    action = snap["decks"][0]["widgets"][0]["action"]
    assert action["restore_clipboard"] is False


def test_build_mpris_players_snapshot_handles_no_backend() -> None:
    snap = asyncio.run(build_mpris_players_snapshot(None))
    assert snap == {"ok": True, "available": False, "players": []}


def test_build_mpris_players_snapshot_redacts_art_url() -> None:
    from deckd.media import MediaState

    class FakeBackend:
        def __init__(self) -> None:
            self._rows = ["vlc", "spotify"]
            self._urls = {"vlc": "file:///secret/path.jpg", "spotify": None}

        def row_ids(self) -> list[str]:
            return list(self._rows)

        def art_url(self, row_id: str) -> str | None:
            return self._urls.get(row_id)

        async def read_state(self, row_id: str) -> MediaState | None:
            url = self._urls.get(row_id)
            return MediaState(
                available=True,
                stale=False,
                playing=(row_id == "vlc"),
                app_name=row_id,
                desktop_entry=f"{row_id}.desktop",
                art_url=url,
                can_go_next=True,
                can_go_previous=False,
                can_control=False,
                can_play=True,
                can_pause=None,
            )

    snap = asyncio.run(build_mpris_players_snapshot(FakeBackend()))
    assert snap["available"] is True
    assert {p["row_id"] for p in snap["players"]} == {"vlc", "spotify"}
    # Per-row capability / playback / identity fields populated.
    by_row = {p["row_id"]: p for p in snap["players"]}
    assert by_row["vlc"]["has_art"] is True
    assert by_row["vlc"]["can_go_next"] is True
    assert by_row["vlc"]["can_go_previous"] is False
    # The control flags ride along too (#232); ``None`` is unknown.
    assert by_row["vlc"]["can_control"] is False
    assert by_row["vlc"]["can_play"] is True
    assert by_row["vlc"]["can_pause"] is None
    assert by_row["vlc"]["playing"] is True
    assert by_row["vlc"]["app_name"] == "vlc"
    assert by_row["vlc"]["desktop_entry"] == "vlc.desktop"
    assert by_row["spotify"]["has_art"] is False
    # The raw URL must never appear in the snapshot — clients
    # resolve art through ``/mpris/{row}/art`` instead.
    raw = json.dumps(snap)
    assert "secret/path.jpg" not in raw
    assert "art_url" not in snap["players"][0]


def test_build_diag_snapshot_omits_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    """The snapshot must never echo the shared password even by accident."""

    class _FakeServer:
        host = "127.0.0.1"
        port = 8765
        decks_dir = type("P", (), {"__str__": lambda self: "/decks"})()
        overlay_dir = None
        password = "topsecret"
        decks = type(
            "S",
            (),
            {"decks": []},
        )()
        _current_app_id = "default"
        _current_deck = type("L", (), {"id": "default"})()
        _current_error = None
        _sessions: set = set()
        _subscribed_sources: set = set()
        sensors = None
        focus_backend = None
        scroll = type(
            "SC",
            (),
            {"_momentum_friction": 0.9, "_momentum_cutoff": 20, "_momentum_tasks": {}},
        )()
        mpris = None
        _focus_task = None
        _decks_task = None
        _sensor_task = None
        _media_task = None
        _focus_platform = None
        _last_focus = None
        _focus_started_ok = None
        key_sink = type("KS", (), {})()  # has no _device → fallback

    snap = asyncio.run(build_diag_snapshot(server=_FakeServer(), started_at=0.0))
    raw = json.dumps(snap)
    assert "topsecret" not in raw
    assert "auth" in snap
    assert snap["auth"]["enabled"] is True
    assert "password" not in snap["auth"]


def _focus_diag(
    *, backend: object | None, task_alive: bool | None, started_ok: bool | None
) -> dict:
    """Build a ``/diag`` focus block against a minimal fake server.

    ``task_alive`` None means the watcher task was never created."""

    class _FakeServer:
        host = "127.0.0.1"
        port = 8765
        decks_dir = "/decks"
        overlay_dir = None
        password = None
        decks = type("S", (), {"decks": []})()
        _current_app_id = "default"
        _current_deck = None
        _current_error = None
        _sessions: set = set()
        _subscribed_sources: set = set()
        sensors = None
        scroll = None
        mpris = None
        _decks_task = None
        _sensor_task = None
        _media_task = None
        _focus_platform = None
        _last_focus = None
        key_sink = None

    server = _FakeServer()
    server.focus_backend = backend
    server._focus_started_ok = started_ok

    async def run() -> dict:
        task = None
        if task_alive is not None:
            task = asyncio.create_task(asyncio.sleep(3600 if task_alive else 0))
            if not task_alive:
                await task
        server._focus_task = task
        try:
            return await build_diag_snapshot(server=server, started_at=0.0)
        finally:
            if task is not None:
                task.cancel()

    return asyncio.run(run())["focus"]


class _Backend:
    _focus_query_error: str | None = None


def test_diag_focus_unhealthy_when_watcher_task_died() -> None:
    """Regression: a dead focus task used to leave ``started_ok: true``
    as the only focus signal, hiding that context switching had stopped."""
    focus = _focus_diag(backend=_Backend(), task_alive=False, started_ok=True)
    assert focus["healthy"] is False


def test_diag_focus_unhealthy_while_queries_fail() -> None:
    backend = _Backend()
    backend._focus_query_error = "ServiceUnknown: The name is not activatable"
    focus = _focus_diag(backend=backend, task_alive=True, started_ok=True)
    assert focus["healthy"] is False
    assert focus["query_error"] == "ServiceUnknown: The name is not activatable"


def test_diag_focus_unhealthy_when_backend_failed_to_start() -> None:
    focus = _focus_diag(backend=_Backend(), task_alive=False, started_ok=False)
    assert focus["healthy"] is False


def test_diag_focus_healthy_when_watcher_running_cleanly() -> None:
    focus = _focus_diag(backend=_Backend(), task_alive=True, started_ok=True)
    assert focus["healthy"] is True
    assert focus["query_error"] is None


def test_diag_focus_health_is_null_when_focus_disabled() -> None:
    """``--no-focus``: there is nothing to be unhealthy."""
    focus = _focus_diag(backend=None, task_alive=None, started_ok=None)
    assert focus["healthy"] is None


# ---------------------------------------------------------------------------
# JSON logging formatter
# ---------------------------------------------------------------------------


def test_json_formatter_emits_one_object_per_record() -> None:
    fmt = JsonFormatter()
    record = logging.LogRecord(
        "deckd.test",
        logging.INFO,
        "fn",
        10,
        "hello %s",
        ("world",),
        None,
    )
    out = fmt.format(record)
    payload = json.loads(out)
    assert payload["level"] == "INFO"
    assert payload["logger"] == "deckd.test"
    assert payload["msg"] == "hello world"
    assert isinstance(payload["ts"], float)


def test_json_formatter_includes_exception() -> None:
    fmt = JsonFormatter()
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        import sys

        record = logging.LogRecord(
            "deckd.test",
            logging.ERROR,
            "fn",
            10,
            "explosion",
            None,
            exc_info=sys.exc_info(),
        )
        out = fmt.format(record)
    payload = json.loads(out)
    assert "exc" in payload
    assert "RuntimeError: boom" in payload["exc"]


def test_setup_logging_installs_json_formatter() -> None:
    stream = io.StringIO()
    setup_logging(level=logging.INFO, fmt="json", stream=stream)
    logging.getLogger("deckd.demo").info("payload=%d", 42)
    line = stream.getvalue().strip()
    payload = json.loads(line)
    assert payload["msg"] == "payload=42"
    # Switch back to text and confirm we re-render the human form.
    stream = io.StringIO()
    setup_logging(level=logging.INFO, fmt="text", stream=stream)
    logging.getLogger("deckd.demo").info("payload=%d", 42)
    line = stream.getvalue().strip()
    assert "payload=42" in line
    assert "INFO" in line


def test_setup_logging_does_not_leak_old_handlers() -> None:
    """Calling ``setup_logging`` twice replaces (not duplicates) handlers."""
    setup_logging(level=logging.INFO, fmt="text")
    after_first = len(logging.getLogger().handlers)
    setup_logging(level=logging.INFO, fmt="text")
    after_second = len(logging.getLogger().handlers)
    assert after_second == after_first


# ---------------------------------------------------------------------------
# Event bus + correlation scope
# ---------------------------------------------------------------------------


def test_event_bus_dispatches_to_subscribers() -> None:
    from deckd.events import DiagnosticEvent, EventBus

    async def scenario() -> list[DiagnosticEvent]:
        bus: EventBus = EventBus()
        seen: list[DiagnosticEvent] = []

        async def collect(ev: DiagnosticEvent) -> None:
            seen.append(ev)

        bus.subscribe(collect)
        event = DiagnosticEvent(name="focus_change", ts=0.0, data={"a": 1})
        await bus.emit(event)
        return seen

    seen = asyncio.run(scenario())
    assert len(seen) == 1
    assert seen[0].name == "focus_change"


def test_event_bus_subscriber_failure_does_not_kill_bus() -> None:
    from deckd.events import DiagnosticEvent, EventBus

    async def scenario() -> int:
        bus: EventBus = EventBus()
        second_calls = 0

        async def broken(_: DiagnosticEvent) -> None:
            raise RuntimeError("subscriber broken")

        async def working(_: DiagnosticEvent) -> None:
            nonlocal second_calls
            second_calls += 1

        bus.subscribe(broken)
        bus.subscribe(working)
        await bus.emit(DiagnosticEvent(name="x", ts=0.0, data={}))
        await bus.emit(DiagnosticEvent(name="x", ts=0.0, data={}))
        # Subscribers run as their own tasks now (fire-and-forget);
        # yield to the loop until both emits have run before we
        # count.
        for _ in range(20):
            if second_calls >= 2:
                break
            await asyncio.sleep(0)
        return second_calls

    assert asyncio.run(scenario()) == 2


def test_correlation_scope_is_task_local() -> None:
    from deckd.events import (
        correlation_id_var,
        correlation_scope,
        current_correlation_id,
    )

    async def child() -> str | None:
        with correlation_scope("inner"):
            await asyncio.sleep(0)
            return current_correlation_id()

    async def scenario() -> tuple[str | None, str | None]:
        with correlation_scope("outer"):
            outer_id = current_correlation_id()
            child_id = await asyncio.create_task(child())
            return outer_id, child_id

    outer, inner = asyncio.run(scenario())
    assert outer == "outer"
    assert inner == "inner"
    assert correlation_id_var.get() is None