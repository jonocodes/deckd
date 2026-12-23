from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
import websockets
from aiohttp.test_utils import TestServer
from pydantic import ValidationError

from conftest import FakeFocusBackend, make_test_server
from deckd.decks import Deck, Widget, load_decks
from deckd.mpris import NowPlaying
from deckd.platform import AppInfo


def test_nowplaying_defaults() -> None:
    widget = NowPlaying.model_validate({"id": "browser", "size": [4, 2]})

    assert widget.id == "browser"
    assert widget.size == [4, 2]
    assert widget.empty_state == "show"


def test_nowplaying_accepts_explicit_knobs() -> None:
    hidden = NowPlaying.model_validate(
        {"id": "browser", "size": [4, 2], "empty_state": "hide"}
    )
    assert hidden.empty_state == "hide"


@pytest.mark.parametrize(
    "field,value",
    [
        ("empty_state", "auto"),
        ("empty_state", ""),
    ],
)
def test_nowplaying_rejects_unknown_knobs(field: str, value: str) -> None:
    with pytest.raises(ValidationError):
        NowPlaying.model_validate({"id": "browser", "size": [4, 2], field: value})


def test_nowplaying_defaults_size_to_none() -> None:
    """A nowplaying is a full-surface view rendered outside the flow, so it needs no span."""
    widget = NowPlaying.model_validate({"id": "browser"})
    assert widget.size is None


def test_nowplaying_rejects_extra_fields() -> None:
    with pytest.raises(ValidationError):
        NowPlaying.model_validate(
            {"id": "browser", "size": [4, 2], "ordring": "stable"}
        )


@pytest.mark.parametrize("model", [NowPlaying, Widget])
def test_rejects_removed_ordering_knob(model) -> None:
    """A deck still declaring it must fail loud rather than silently drop the intent."""
    payload = {
        "id": "browser",
        "kind": "nowplaying",
        "size": [4, 2],
        "ordering": "playing_first",
    }
    with pytest.raises(ValidationError):
        model.model_validate(payload)


def test_widget_accepts_nowplaying_kind_with_optional_knobs() -> None:
    widget = Widget.model_validate(
        {
            "id": "browser",
            "kind": "nowplaying",
            "size": [4, 2],
            "empty_state": "hide",
        }
    )
    assert widget.kind == "nowplaying"
    assert widget.empty_state == "hide"
    dumped = widget.model_dump()
    assert dumped["empty_state"] == "hide"


def test_widget_defaults_nowplaying_knobs() -> None:
    widget = Widget.model_validate(
        {"id": "browser", "kind": "nowplaying", "size": [4, 2]}
    )
    assert widget.empty_state == "show"


def test_widget_rejects_nowplaying_knobs_on_other_kinds() -> None:
    with pytest.raises(ValueError, match="nowplaying-only"):
        Widget.model_validate(
            {
                "id": "back",
                "kind": "button",
                "empty_state": "hide",
            }
        )


def test_widget_nowplaying_round_trips_through_json_wire_shape() -> None:
    """A TS client with a stale types file still destructures every key, so defaults must be on the wire."""
    widget = Widget.model_validate(
        {"id": "browser", "kind": "nowplaying", "size": [4, 2]}
    )
    dumped = json.loads(widget.model_dump_json())
    assert dumped["kind"] == "nowplaying"
    assert dumped["empty_state"] == "show"
    explicit = Widget.model_validate(
        {
            "id": "browser",
            "kind": "nowplaying",
            "size": [4, 2],
            "empty_state": "hide",
        }
    )
    explicit_dumped = json.loads(explicit.model_dump_json())
    assert explicit_dumped["empty_state"] == "hide"


REPO_DECKS_DIR = Path(__file__).parent.parent / "decks"


def test_shipping_mpris_deck_loads_and_has_nowplaying_widget() -> None:
    store = load_decks(REPO_DECKS_DIR)
    # The deck id is the first match token.
    assert "mpris" in store
    deck = store["mpris"]
    assert len(deck.widgets) == 1
    widget = deck.widgets[0]
    assert widget.kind == "nowplaying"
    assert widget.id
    assert widget.empty_state == "show"


def test_shipping_decks_round_trip_through_deck_dump() -> None:
    store = load_decks(REPO_DECKS_DIR)
    for original in store.decks:
        rebuilt = Deck.model_validate(original.model_dump())
        assert rebuilt.id == original.id


MPRIS_DECK = """
match: [mpris]
display_name: MPRIS
widgets:
  - id: browser
    kind: nowplaying
    size: [4, 2]
"""

DEFAULT_DECK = """
match: [default]
display_name: Home
widgets:
  - id: home
    kind: button
    label: Home
"""


def _write(tmp_path: Path, name: str, body: str) -> Path:
    p = tmp_path / name
    p.write_text(body)
    return p


async def _drain(ws) -> list[dict]:
    messages: list[dict] = []
    try:
        while True:
            msg = json.loads(await asyncio.wait_for(ws.recv(), 0.5))
            messages.append(msg)
    except asyncio.TimeoutError:
        return messages


async def _drive_session(tmp_path: Path, payloads: list[dict]) -> list[dict]:
    (tmp_path / "default.yaml").write_text(DEFAULT_DECK)
    _write(tmp_path, "mpris.yaml", MPRIS_DECK)
    server, *_ = make_test_server(decks_dir=tmp_path)
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            messages = await _drain(ws)
            for payload in payloads:
                await ws.send(json.dumps(payload))
                messages.extend(await _drain(ws))
        return messages
    finally:
        await server.stop()
        await test_server.close()


async def test_select_view_pushes_mpris_deck_with_view_set(tmp_path: Path) -> None:
    messages = await _drive_session(tmp_path, [{"type": "select_view", "view": "mpris"}])
    decks = [m for m in messages if m.get("type") == "deck"]
    assert len(decks) == 2, f"expected initial + view-pushed decks, got {decks}"
    initial, switched = decks
    assert initial["view"] is None
    assert initial["app"] == "default"
    assert switched["view"] == "mpris"
    assert switched["app"] == "mpris"
    assert [w["kind"] for w in switched["widgets"]] == ["nowplaying"]


async def test_clear_view_reverts_to_focused_app_deck(tmp_path: Path) -> None:
    messages = await _drive_session(
        tmp_path,
        [
            {"type": "select_view", "view": "mpris"},
            {"type": "clear_view"},
        ],
    )
    decks = [m for m in messages if m.get("type") == "deck"]
    # initial + select_view pushed + clear_view pushed = 3
    assert len(decks) == 3
    assert decks[-1]["view"] is None
    assert decks[-1]["app"] == "default"


async def test_unknown_view_returns_error(tmp_path: Path) -> None:
    messages = await _drive_session(tmp_path, [{"type": "select_view", "view": "nope"}])
    decks = [m for m in messages if m.get("type") == "deck"]
    assert len(decks) == 2
    errored = decks[-1]
    assert errored["view"] == "nope"
    assert errored["error"] == "view not found"
    # Focused-app widgets ride along so the chrome doesn't blank out.
    assert [w["kind"] for w in errored["widgets"]] == ["button"]


async def test_view_resolution_holds_across_focus_changes(tmp_path: Path) -> None:
    """A selected view is a chrome view, not a deck, so it sticks across focus changes until cleared (ADR-0003 carve-out)."""
    (tmp_path / "default.yaml").write_text(DEFAULT_DECK)
    _write(
        tmp_path,
        "firefox.yaml",
        """
match: [firefox]
widgets:
  - id: back
    kind: button
    label: Back
""",
    )
    _write(tmp_path, "mpris.yaml", MPRIS_DECK)
    focus_backend = FakeFocusBackend()
    server, *_ = make_test_server(decks_dir=tmp_path, focus_backend=focus_backend)
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    server.start_focus_watcher()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            messages = await _drain(ws)
            await ws.send(json.dumps({"type": "select_view", "view": "mpris"}))
            messages.extend(await _drain(ws))
            await focus_backend.push(AppInfo(app_id="firefox", wm_class="firefox"))
            await asyncio.sleep(0.2)
            messages.extend(await _drain(ws))
    finally:
        await server.stop()
        await test_server.close()

    decks = [m for m in messages if m.get("type") == "deck"]
    assert decks, "no deck frames received"
    for deck in decks[1:]:
        assert deck["view"] == "mpris"
