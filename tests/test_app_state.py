"""App-state mirroring (ADR-0015): deck schema, face resolution, the watcher
loop against a fake accessibility source, and the WebSocket wire end to end.

The real AT-SPI source is exercised by ``scripts/probe_app_state.py`` against
a live app; everything here runs without a desktop.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Callable

import pytest
import websockets
from aiohttp.test_utils import TestServer

from conftest import make_test_server
from deckd.a11y import (
    AppStateWatcher,
    FaceState,
    Toggle,
    app_belongs_to_deck,
    resolve_deck_faces,
    resolve_face,
)
from deckd.decks import Deck, Widget, load_deck
from deckd.input import parse_key_combo
from deckd.platform import AppInfo

PAINT = {
    "id": "paint",
    "kind": "button",
    "label": "Paintbrush",
    "control": "Paintbrush Tool*",
    "action": {"key": "p"},
    "variants": [
        {"control": "Pencil Tool*", "label": "Pencil", "action": {"key": "n"}},
        {"control": "Airbrush Tool*", "label": "Airbrush", "action": {"key": "a"}},
    ],
}
MOVE = {"id": "move", "kind": "button", "label": "Move", "control": "Move Tool*", "action": {"key": "m"}}

GIMP_DECK_YAML = f"""
match: [gimp]
display_name: GIMP
widgets:
  - {json.dumps(PAINT)}
  - {json.dumps(MOVE)}
  - {{"id": "undo", "kind": "button", "action": {{"key": "ctrl+z"}}}}
"""


def _toolbox(*faces: str, active: str | None = None) -> list[Toggle]:
    """GIMP-shaped toggles: one per toolbox slot, labelled "<Tool> Tool: …"."""
    return [Toggle(label=f"{f} Tool: tooltip", checked=(f == active)) for f in faces]


def _deck(tmp_path: Path) -> Deck:
    path = tmp_path / "gimp.yaml"
    path.write_text(GIMP_DECK_YAML)
    return load_deck(path)


# -- schema -------------------------------------------------------------------


def test_button_takes_control_and_variants() -> None:
    w = Widget.model_validate(PAINT)
    assert w.control == "Paintbrush Tool*"
    assert [v.label for v in w.variants or []] == ["Pencil", "Airbrush"]


@pytest.mark.parametrize(
    ("widget", "message"),
    [
        ({"id": "m", "kind": "meter", "source": "cpu_percent", "control": "X*"}, "only valid on button"),
        ({**PAINT, "variants": []}, "must not be empty"),
        ({**PAINT, "action": None, "macro": {"steps": [{"type": "key", "value": "p"}]}}, "can't also have a macro"),
        ({k: v for k, v in PAINT.items() if k != "control"}, "needs its own 'control'"),
        ({**PAINT, "variants": [{"control": "Pencil Tool*", "label": "Pencil"}]}, "action"),
        ({**MOVE, "control": ""}, "at least 1 character"),
    ],
)
def test_bad_control_config_is_rejected(widget: dict, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        Widget.model_validate(widget)


# -- face resolution ----------------------------------------------------------


def test_default_face_active() -> None:
    w = Widget.model_validate(PAINT)
    assert resolve_face(w, _toolbox("Move", "Paintbrush", active="Paintbrush")) == FaceState(0, True)


def test_variant_on_screen_but_another_tool_active() -> None:
    # The user switched the paint slot to Pencil, then picked Move.
    w = Widget.model_validate(PAINT)
    assert resolve_face(w, _toolbox("Move", "Pencil", active="Move")) == FaceState(1, False)


def test_active_variant() -> None:
    w = Widget.model_validate(PAINT)
    assert resolve_face(w, _toolbox("Move", "Airbrush", active="Airbrush")) == FaceState(2, True)


def test_no_matching_toggle_keeps_widget_face() -> None:
    w = Widget.model_validate(PAINT)
    assert resolve_face(w, _toolbox("Move", "Text")) is None


def test_checked_match_beats_an_earlier_unchecked_one() -> None:
    # Two slots match different faces; the checked one is the truth.
    w = Widget.model_validate(PAINT)
    toggles = [Toggle("Paintbrush Tool: x", False), Toggle("Pencil Tool: y", True)]
    assert resolve_face(w, toggles) == FaceState(1, True)


def test_control_glob_is_case_insensitive_and_anchored() -> None:
    w = Widget.model_validate({**MOVE, "control": "move tool*"})
    assert resolve_face(w, [Toggle("Move Tool: drag", True)]) == FaceState(0, True)
    # "Clone Tool*" must not match "Perspective Clone Tool".
    clone = Widget.model_validate({**MOVE, "control": "Clone Tool*"})
    assert resolve_face(clone, [Toggle("Perspective Clone Tool: x", True)]) is None


def test_resolve_deck_faces_skips_plain_buttons(tmp_path: Path) -> None:
    faces = resolve_deck_faces(_deck(tmp_path), _toolbox("Move", "Pencil", active="Pencil"))
    assert faces == {"paint": FaceState(1, True), "move": FaceState(0, False)}


@pytest.mark.parametrize(
    ("app_name", "expected"),
    [("org.gimp.GIMP", True), ("gimp", True), ("gimp-3.2", True), ("GIMP", True), ("inkscape", False), ("", False)],
)
def test_app_belongs_to_deck_uses_deck_match(tmp_path: Path, app_name: str, expected: bool) -> None:
    assert app_belongs_to_deck(_deck(tmp_path), app_name) is expected


def test_shipped_gimp_deck_follows_the_toolbox() -> None:
    # The toolbox labels below were read from GIMP 3.2.8 over AT-SPI.
    deck = load_deck(Path(__file__).parent.parent / "decks" / "gimp.yaml")
    toolbox = _toolbox(
        "Move", "Ellipse Select", "Free Select", "Fuzzy Select", "Crop", "Scale",
        "Bucket Fill", "Pencil", "Eraser", "Clone", "Smudge", "Text", "Color Picker", "Zoom",
        active="Pencil",
    )
    faces = resolve_deck_faces(deck, toolbox)
    paint = next(w for w in deck.widgets if w.id == "paintbrush")
    face = faces["paintbrush"]
    assert face.active and paint.variants and paint.variants[face.face - 1].label == "Pencil"
    rect = next(w for w in deck.widgets if w.id == "rect-select")
    assert rect.variants and rect.variants[faces["rect-select"].face - 1].label == "Ellipse"
    assert faces["move"] == FaceState(0, False)


# -- watcher ------------------------------------------------------------------


class FakeSource:
    """In-memory accessibility bus: one app per name, toggles set by the test."""

    def __init__(self) -> None:
        self.app_toggles: dict[str, list[Toggle]] = {}
        self.names: dict[str, str] = {}
        self.on_event: Callable[[str], None] | None = None
        self.connected = 0
        self.closed = 0
        self.fail_connect = False

    def add_app(self, handle: str, name: str, toggles: list[Toggle]) -> None:
        self.names[handle] = name
        self.app_toggles[handle] = toggles

    def set(self, handle: str, toggles: list[Toggle]) -> None:
        self.app_toggles[handle] = toggles
        if self.on_event:
            self.on_event(handle)

    async def connect(self, on_event: Callable[[str], None]) -> None:
        if self.fail_connect:
            raise RuntimeError("no a11y bus")
        self.on_event = on_event
        self.connected += 1

    async def apps(self) -> list[tuple[str, str]]:
        return list(self.names.items())

    async def toggles(self, app: str) -> list[Toggle]:
        if app not in self.app_toggles:
            raise RuntimeError("gone")
        return list(self.app_toggles[app])

    async def close(self) -> None:
        self.closed += 1


async def _until(cond: Callable[[], bool], timeout: float = 2.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not cond():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.01)


async def test_watcher_reports_faces_and_follows_events(tmp_path: Path) -> None:
    source = FakeSource()
    source.add_app(":1.9", "org.gimp.GIMP", _toolbox("Move", "Paintbrush", active="Move"))
    changes: list[tuple[str, dict]] = []

    async def on_change(deck_id: str, faces: dict) -> None:
        changes.append((deck_id, faces))

    watcher = AppStateWatcher(lambda: source, on_change, poll_interval_s=10, debounce_s=0)
    deck = _deck(tmp_path)
    watcher.watch([deck])
    watcher.start()
    try:
        await _until(lambda: len(changes) == 1)
        assert changes[0] == ("gimp", {"paint": FaceState(0, False), "move": FaceState(0, True)})
        # Switching the paint slot to Pencil in GIMP fires an event; the
        # watcher re-reads at once instead of waiting for the poll.
        source.set(":1.9", _toolbox("Move", "Pencil", active="Pencil"))
        await _until(lambda: len(changes) == 2)
        assert changes[1][1] == {"paint": FaceState(1, True), "move": FaceState(0, False)}
        assert watcher.faces("gimp") == changes[1][1]
    finally:
        await watcher.stop()


async def test_watcher_ignores_events_from_other_apps(tmp_path: Path) -> None:
    source = FakeSource()
    source.add_app(":1.9", "org.gimp.GIMP", _toolbox("Move", active="Move"))
    source.add_app(":1.2", "org.gnome.Nautilus", [])
    reads: list[str] = []
    real_toggles = source.toggles

    async def counting(app: str) -> list[Toggle]:
        reads.append(app)
        return await real_toggles(app)

    source.toggles = counting  # type: ignore[method-assign]

    async def on_change(deck_id: str, faces: dict) -> None:
        pass

    watcher = AppStateWatcher(lambda: source, on_change, poll_interval_s=10, debounce_s=0)
    watcher.watch([_deck(tmp_path)])
    watcher.start()
    try:
        await _until(lambda: len(reads) == 1)
        source.set(":1.2", [])  # a Nautilus event must not trigger a GIMP re-read
        await asyncio.sleep(0.1)
        assert reads == [":1.9"]
    finally:
        await watcher.stop()


async def test_watcher_clears_faces_when_the_app_quits(tmp_path: Path) -> None:
    source = FakeSource()
    source.add_app(":1.9", "org.gimp.GIMP", _toolbox("Pencil", active="Pencil"))
    changes: list[dict] = []

    async def on_change(deck_id: str, faces: dict) -> None:
        changes.append(faces)

    watcher = AppStateWatcher(lambda: source, on_change, poll_interval_s=0.05, debounce_s=0)
    watcher.watch([_deck(tmp_path)])
    watcher.start()
    try:
        await _until(lambda: changes == [{"paint": FaceState(1, True)}])
        del source.app_toggles[":1.9"], source.names[":1.9"]
        await _until(lambda: len(changes) == 2)
        assert changes[1] == {}
    finally:
        await watcher.stop()


async def test_watcher_finds_an_app_that_starts_after_the_deck(tmp_path: Path) -> None:
    source = FakeSource()
    changes: list[dict] = []

    async def on_change(deck_id: str, faces: dict) -> None:
        changes.append(faces)

    watcher = AppStateWatcher(lambda: source, on_change, poll_interval_s=0.05, debounce_s=0)
    watcher.watch([_deck(tmp_path)])
    watcher.start()
    try:
        await asyncio.sleep(0.1)
        assert changes == []
        source.add_app(":1.9", "org.gimp.GIMP", _toolbox("Move", active="Move"))
        await _until(lambda: changes == [{"move": FaceState(0, True)}])
    finally:
        await watcher.stop()


async def test_watcher_closes_the_bus_when_nothing_needs_it(tmp_path: Path) -> None:
    source = FakeSource()
    source.add_app(":1.9", "org.gimp.GIMP", _toolbox("Move", active="Move"))

    async def on_change(deck_id: str, faces: dict) -> None:
        pass

    watcher = AppStateWatcher(lambda: source, on_change, poll_interval_s=10, debounce_s=0)
    watcher.watch([_deck(tmp_path)])
    watcher.start()
    try:
        await _until(lambda: source.connected == 1)
        plain = Deck.model_validate({"match": ["default"], "widgets": [{"id": "x", "kind": "button"}]})
        watcher.watch([plain])  # no control buttons on screen any more
        await _until(lambda: source.closed == 1)
        assert watcher.faces("gimp") == {}
    finally:
        await watcher.stop()


async def test_watcher_survives_a_missing_accessibility_bus(tmp_path: Path) -> None:
    source = FakeSource()
    source.fail_connect = True

    async def on_change(deck_id: str, faces: dict) -> None:
        raise AssertionError("no change expected")

    watcher = AppStateWatcher(lambda: source, on_change, retry_s=0.05, debounce_s=0)
    watcher.watch([_deck(tmp_path)])
    await watcher.refresh()
    await watcher.refresh()
    assert watcher.faces("gimp") == {}


def test_watcher_without_a_source_is_disabled() -> None:
    async def on_change(deck_id: str, faces: dict) -> None:
        pass

    watcher = AppStateWatcher(None, on_change)
    assert watcher.enabled is False
    assert watcher.start() is None


# -- server + wire ------------------------------------------------------------


async def _recv_type(ws, kind: str, timeout: float = 2.0) -> dict:
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise AssertionError(f"no {kind} frame")
        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=remaining))
        if msg.get("type") == kind:
            return msg


async def test_server_pushes_widget_state_and_presses_the_face_on_screen(tmp_path: Path) -> None:
    (tmp_path / "default.yaml").write_text("match: [default]\nwidgets: []\n")
    (tmp_path / "gimp.yaml").write_text(GIMP_DECK_YAML)
    source = FakeSource()
    source.add_app(":1.9", "org.gimp.GIMP", _toolbox("Move", "Paintbrush", active="Paintbrush"))
    server, _, key_sink, _ = make_test_server(decks_dir=tmp_path, password=None)
    server.app_state = AppStateWatcher(lambda: source, server._on_app_faces, poll_interval_s=10, debounce_s=0)
    server.app_state.start()
    await server._on_focus(AppInfo(app_id="org.gimp.GIMP", wm_class="gimp"))
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            deck = await _recv_type(ws, "deck")
            assert next(w for w in deck["widgets"] if w["id"] == "paint")["variants"][0]["label"] == "Pencil"
            # First a snapshot right behind the deck (empty until the watcher
            # has read the app), then the live state.
            state = await _recv_type(ws, "widget_state")
            if not state["widgets"]:
                state = await _recv_type(ws, "widget_state")
            assert state["deck"] == "gimp"
            assert {w["id"]: (w["face"], w["active"]) for w in state["widgets"]} == {
                "paint": (0, True),
                "move": (0, False),
            }

            source.set(":1.9", _toolbox("Move", "Pencil", active="Pencil"))
            state = await _recv_type(ws, "widget_state")
            assert {w["id"]: (w["face"], w["active"]) for w in state["widgets"]}["paint"] == (1, True)

            # The paint slot now shows Pencil, so pressing it sends Pencil's key.
            await ws.send(json.dumps({"type": "press", "id": "paint"}))
            await _until(lambda: any(e["type"] == "key" for e in key_sink.events))
            assert key_sink.events[-1]["keycodes"] == parse_key_combo("n")

            # A late joiner gets the current faces straight after its deck.
            async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws2:
                await _recv_type(ws2, "deck")
                state2 = await _recv_type(ws2, "widget_state")
                assert {w["id"]: w["face"] for w in state2["widgets"]}["paint"] == 1
    finally:
        await server.stop()
        await test_server.close()


async def test_deck_without_controls_gets_no_widget_state(tmp_path: Path) -> None:
    (tmp_path / "default.yaml").write_text("match: [default]\nwidgets:\n  - {id: a, kind: button}\n")
    server, _, _, _ = make_test_server(decks_dir=tmp_path, password=None)
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            await _recv_type(ws, "deck")
            with pytest.raises((AssertionError, asyncio.TimeoutError)):
                await _recv_type(ws, "widget_state", timeout=0.3)
    finally:
        await server.stop()
        await test_server.close()
