"""Playback speed for MPRIS rows (issue #230, epic #225).

The expanded player shows speed chips (0.75x - 2x) for players whose rate
range really allows a change. The rules under test come from the issue and
``docs/research/mpris-capabilities.md``:

* ``MinimumRate`` / ``MaximumRate`` are relayed as ``minimum_rate`` /
  ``maximum_rate``. A missing or non-positive bound is unknown (Firefox
  publishes neither).
* A ``media_command`` ``rate`` for an ``mpris.*`` id writes the Player's
  ``Rate`` property, **clamped to the player's range** and **never 0**
  (the spec treats ``Rate = 0`` as Pause; mpv ignores it).
* A player without a usable range (Firefox: none; Chrome: a fake 1/1;
  Rhythmbox: a fixed 1/1) is never written to: the command is refused with
  a non-retryable error instead of a write that errors or does nothing.
"""
from __future__ import annotations

import asyncio
import json
import math
import sys
from pathlib import Path
from typing import Any

import aiohttp
import pytest
import websockets
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).parent))

from conftest import make_test_server, requires_dbus  # noqa: E402
from deckd.diagnostics import build_mpris_players_snapshot  # noqa: E402
from deckd.media import MediaState  # noqa: E402
from deckd.mpris import (  # noqa: E402
    DbusMprisBackend,
    FakeMprisBackend,
    MprisCommandError,
    PLAYER_INTERFACE,
    PROPERTIES_INTERFACE,
    _apply_properties_changed,
    _plan_rate_write,
    _properties_to_state,
)
from deckd.protocol import MediaStateMessage, MprisCommandRequest  # noqa: E402
from test_mpris_dbus import FakeDbusBus  # noqa: E402

BUS = "org.mpris.MediaPlayer2.vlc"
VLC_RANGE = {"MinimumRate": 0.032, "MaximumRate": 32.0}
MPV_RANGE = {"MinimumRate": 0.01, "MaximumRate": 100.0}


# ---------------------------------------------------------------------------
# Pure mapping: GetAll / PropertiesChanged -> minimum_rate / maximum_rate
# ---------------------------------------------------------------------------


def test_rate_range_maps_from_getall() -> None:
    state, _ = _properties_to_state({"Rate": 1.0, **VLC_RANGE}, now=0.0)
    assert (state.minimum_rate, state.maximum_rate) == (0.032, 32.0)


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(None, id="missing (Firefox)"),
        pytest.param(0, id="zero"),
        pytest.param(-1.0, id="negative"),
        pytest.param(True, id="bool"),
        pytest.param("2.0", id="string"),
        pytest.param(math.inf, id="infinite"),
    ],
)
def test_unusable_rate_bounds_are_unknown(value: Any) -> None:
    props: dict[str, Any] = {"Rate": 1.0}
    if value is not None:
        props["MinimumRate"] = value
        props["MaximumRate"] = value
    state, _ = _properties_to_state(props, now=0.0)
    assert state.minimum_rate is None
    assert state.maximum_rate is None


def test_fixed_rate_player_relays_its_one_to_one_range() -> None:
    """Rhythmbox and Chrome publish 1/1. It is relayed as-is; the client's
    ``MinimumRate < MaximumRate`` gate is what hides the chips."""
    state, _ = _properties_to_state({"MinimumRate": 1.0, "MaximumRate": 1.0}, now=0.0)
    assert (state.minimum_rate, state.maximum_rate) == (1.0, 1.0)


def test_properties_changed_updates_the_rate_range() -> None:
    previous = MediaState(available=True, rate=1.0, minimum_rate=0.5, maximum_rate=2.0)
    changed = _apply_properties_changed(
        previous, {"MinimumRate": 0.25, "MaximumRate": 4.0}, now=1.0
    )
    assert (changed.minimum_rate, changed.maximum_rate) == (0.25, 4.0)
    # A bogus bound in a signal doesn't wipe a good one.
    kept = _apply_properties_changed(changed, {"MaximumRate": 0.0}, now=2.0)
    assert kept.maximum_rate == 4.0


# ---------------------------------------------------------------------------
# Pure rule: what Rate value to write
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("minimum", "maximum", "requested", "expected"),
    [
        pytest.param(0.032, 32.0, 1.5, 1.5, id="in range"),
        pytest.param(0.25, 2.0, 4.0, 2.0, id="clamped to max"),
        pytest.param(0.5, 2.0, 0.25, 0.5, id="clamped to min"),
        pytest.param(0.5, 2.0, 0.0, 0.5, id="never 0: zero becomes the minimum"),
        pytest.param(0.5, 2.0, -1.0, 0.5, id="never negative"),
        pytest.param(0.5, 2.0, 2.0, 2.0, id="max is inclusive"),
        pytest.param(1.0, 1.0, 1.5, None, id="fixed rate (Rhythmbox / Chrome)"),
        pytest.param(None, None, 1.5, None, id="no range (Firefox)"),
        pytest.param(0.5, None, 1.5, None, id="max unknown"),
        pytest.param(None, 2.0, 1.5, None, id="min unknown"),
        pytest.param(2.0, 0.5, 1.0, None, id="inverted range"),
        pytest.param(0.5, 2.0, math.nan, None, id="NaN"),
        pytest.param(0.5, 2.0, math.inf, None, id="infinite"),
    ],
)
def test_plan_rate_write(
    minimum: float | None, maximum: float | None, requested: float, expected: float | None
) -> None:
    assert _plan_rate_write(minimum, maximum, requested) == expected


# ---------------------------------------------------------------------------
# DbusMprisBackend.send_command("rate", value)
# ---------------------------------------------------------------------------


def _backend(bus: FakeDbusBus) -> DbusMprisBackend:
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}
    return backend


def _rate_writes(bus: FakeDbusBus) -> list[dict[str, Any]]:
    return [
        c
        for c in bus.calls
        if c["interface"] == PROPERTIES_INTERFACE and c["member"] == "Set"
    ]


@pytest.mark.parametrize(
    ("requested", "written"),
    [(1.5, 1.5), (0.0, 0.032), (100.0, 32.0)],
)
@requires_dbus
@pytest.mark.asyncio
async def test_rate_command_writes_the_clamped_rate_property(
    requested: float, written: float
) -> None:
    from dbus_fast.signature import Variant

    bus = FakeDbusBus()
    bus.set_player_properties(BUS, {"PlaybackStatus": "Playing", "Rate": 1.0, **VLC_RANGE})
    backend = _backend(bus)

    await backend.send_command("vlc", "rate", requested)

    [call] = _rate_writes(bus)
    assert call["destination"] == BUS
    assert call["signature"] == "ssv"
    assert call["body"][:2] == [PLAYER_INTERFACE, "Rate"]
    assert call["body"][2] == Variant("d", written)


@pytest.mark.parametrize(
    "props",
    [
        pytest.param({"Rate": 1.0}, id="Firefox: no range"),
        pytest.param({"Rate": 1.0, "MinimumRate": 1.0, "MaximumRate": 1.0}, id="Chrome / Rhythmbox: 1/1"),
    ],
)
@requires_dbus
@pytest.mark.asyncio
async def test_rate_command_without_a_usable_range_is_refused(props: dict[str, Any]) -> None:
    bus = FakeDbusBus()
    bus.set_player_properties(BUS, props)
    backend = _backend(bus)

    with pytest.raises(MprisCommandError) as excinfo:
        await backend.send_command("vlc", "rate", 1.5)
    assert excinfo.value.retryable is False
    assert "speed" in excinfo.value.message
    assert _rate_writes(bus) == []


@requires_dbus
@pytest.mark.asyncio
async def test_rate_command_falls_back_to_the_cached_range_when_the_probe_fails() -> None:
    bus = FakeDbusBus()
    real_call = bus.call

    async def call(message: Any) -> Any:
        if message.member == "GetAll":
            raise RuntimeError("probe failed")
        return await real_call(message)

    bus.call = call  # type: ignore[method-assign]
    backend = _backend(bus)
    backend._states["vlc"] = MediaState(
        available=True, rate=1.0, minimum_rate=0.01, maximum_rate=100.0
    )

    await backend.send_command("vlc", "rate", 1.25)
    [write] = _rate_writes(bus)
    assert write["body"][2].value == 1.25


@requires_dbus
@pytest.mark.asyncio
async def test_rejected_rate_write_raises_for_feedback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    bus = FakeDbusBus()
    bus.set_player_properties(BUS, {"Rate": 1.0, **MPV_RANGE})
    bus.player_methods = lambda _dest, member: member != "Set"
    backend = _backend(bus)

    with caplog.at_level("WARNING", logger="deckd.mpris"):
        with pytest.raises(MprisCommandError) as excinfo:
            await backend.send_command("vlc", "rate", 1.5)
    assert excinfo.value.message == "player rejected the command"
    # The log names the D-Bus call that was really made (Properties.Set),
    # not a non-existent Player.Set.
    assert f"{PROPERTIES_INTERFACE}.Set on vlc" in caplog.text
    assert f"{PLAYER_INTERFACE}.Set" not in caplog.text


@requires_dbus
@pytest.mark.asyncio
async def test_rate_command_without_a_value_is_a_noop() -> None:
    """The wire model requires a value for ``rate``; a missing one can't
    come from a real client, so it is dropped like an unknown command."""
    bus = FakeDbusBus()
    bus.set_player_properties(BUS, {"Rate": 1.0, **VLC_RANGE})
    backend = _backend(bus)

    await backend.send_command("vlc", "rate")
    assert bus.calls == []


@requires_dbus
@pytest.mark.asyncio
async def test_rate_write_marks_the_position_for_reread() -> None:
    """A speed change re-times the playhead; re-read Position next tick
    even if the player doesn't signal the new Rate."""
    bus = FakeDbusBus()
    bus.set_player_properties(BUS, {"Rate": 1.0, **VLC_RANGE})
    backend = _backend(bus)

    await backend.send_command("vlc", "rate", 2.0)
    assert "vlc" in backend._position_dirty


# ---------------------------------------------------------------------------
# FakeMprisBackend: the same rule, so e2e and demo see the chip follow
# ---------------------------------------------------------------------------


async def test_fake_backend_applies_a_clamped_rate() -> None:
    fake = FakeMprisBackend(
        {"vlc": MediaState(available=True, rate=1.0, minimum_rate=0.25, maximum_rate=2.0)}
    )
    await fake.send_command("vlc", "rate", 4.0)
    assert fake.commands == [("vlc", "rate", 4.0)]
    state = await fake.read_state("vlc")
    assert state is not None and state.rate == 2.0


async def test_fake_backend_refuses_a_rate_without_a_range() -> None:
    fake = FakeMprisBackend({"firefox": MediaState(available=True, rate=1.0)})
    with pytest.raises(MprisCommandError) as excinfo:
        await fake.send_command("firefox", "rate", 1.5)
    assert excinfo.value.retryable is False


async def test_fake_backend_rate_on_an_unknown_row_is_a_disappeared_player() -> None:
    """Like the real backend: a row that isn't there is a retryable
    "player disappeared" (404 over REST), not a "can't change speed"."""
    fake = FakeMprisBackend({})
    with pytest.raises(MprisCommandError) as excinfo:
        await fake.send_command("gone", "rate", 1.5)
    assert excinfo.value.message == "player disappeared"
    assert excinfo.value.retryable is True


# ---------------------------------------------------------------------------
# Wire: media_state fields, media_command over the websocket, REST
# ---------------------------------------------------------------------------


def test_media_state_message_carries_the_rate_range() -> None:
    msg = MediaStateMessage(
        type="media_state", id="mpris.vlc", minimum_rate=0.032, maximum_rate=32.0
    )
    assert MediaStateMessage.model_validate_json(msg.model_dump_json()) == msg
    assert MediaStateMessage(type="media_state", id="mpris.x").minimum_rate is None
    with pytest.raises(ValueError):
        MediaStateMessage(type="media_state", id="mpris.x", minimum_rate=0)


_NOWPLAYING_DECK = """
match: [default]
widgets:
  - id: browser
    kind: nowplaying
    size: [4, 2]
"""


async def _recv_until(ws: Any, predicate: Any, timeout: float = 3.0) -> dict[str, Any]:
    async def _loop() -> dict[str, Any]:
        while True:
            message = json.loads(await ws.recv())
            if predicate(message):
                return message

    return await asyncio.wait_for(_loop(), timeout)


async def test_rate_command_over_the_websocket_and_the_chip_follows(tmp_path: Path) -> None:
    (tmp_path / "default.yaml").write_text(_NOWPLAYING_DECK)
    backend = FakeMprisBackend(
        {
            "vlc": MediaState(
                available=True, playing=True, title="VLC", rate=1.0,
                minimum_rate=0.032, maximum_rate=32.0,
            )
        }
    )
    server, *_ = make_test_server(decks_dir=tmp_path, mpris_backend=backend)
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    server.start_media_pump()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            first = await _recv_until(ws, lambda m: m.get("id") == "mpris.vlc")
            assert (first["minimum_rate"], first["maximum_rate"], first["rate"]) == (0.032, 32.0, 1.0)
            await ws.send(
                json.dumps(
                    {"type": "media_command", "id": "mpris.vlc", "command": "rate", "value": 1.5}
                )
            )
            # The pump re-reads the player and the new rate reaches the client.
            updated = await _recv_until(
                ws, lambda m: m.get("id") == "mpris.vlc" and m.get("rate") == 1.5
            )
            assert updated["rate"] == 1.5
        assert backend.commands == [("vlc", "rate", 1.5)]
    finally:
        await server.stop()
        await test_server.close()


async def test_unsupported_rate_command_reports_a_non_retryable_error(tmp_path: Path) -> None:
    (tmp_path / "default.yaml").write_text(_NOWPLAYING_DECK)
    backend = FakeMprisBackend(
        {"firefox": MediaState(available=True, playing=True, title="YT", app_name="Firefox")}
    )
    server, *_ = make_test_server(decks_dir=tmp_path, mpris_backend=backend)
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            await _recv_until(ws, lambda m: m.get("type") == "deck")
            await ws.send(
                json.dumps(
                    {"type": "media_command", "id": "mpris.firefox", "command": "rate", "value": 2}
                )
            )
            err = await _recv_until(ws, lambda m: m.get("type") == "media_error")
            assert err["id"] == "mpris.firefox"
            assert err["player"] == "Firefox"
            assert err["retryable"] is False
    finally:
        await server.stop()
        await test_server.close()


def test_rest_command_model_accepts_rate_with_a_value_only() -> None:
    assert MprisCommandRequest.model_validate({"command": "rate", "value": 1.25}).value == 1.25
    with pytest.raises(ValueError):
        MprisCommandRequest.model_validate({"command": "rate"})
    with pytest.raises(ValueError):
        MprisCommandRequest.model_validate({"command": "play-pause", "value": 1})


async def test_rest_rate_command_dispatches_with_its_value(tmp_path: Path) -> None:
    (tmp_path / "default.yaml").write_text(_NOWPLAYING_DECK)
    backend = FakeMprisBackend(
        {
            "vlc": MediaState(available=True, rate=1.0, minimum_rate=0.25, maximum_rate=4.0),
            "firefox": MediaState(available=True, rate=1.0),
        }
    )
    server, *_ = make_test_server(decks_dir=tmp_path, mpris_backend=backend)
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    try:
        base = f"http://127.0.0.1:{test_server.port}/mpris"
        async with aiohttp.ClientSession() as http:
            async with http.post(f"{base}/vlc/command", json={"command": "rate", "value": 1.25}) as r:
                assert r.status == 200
                assert await r.json() == {"ok": True, "row_id": "vlc", "command": "rate"}
            # No usable range: refused, and not worth retrying.
            async with http.post(f"{base}/firefox/command", json={"command": "rate", "value": 2}) as r:
                assert r.status == 422
        assert backend.commands == [("vlc", "rate", 1.25), ("firefox", "rate", 2.0)]
    finally:
        await server.stop()
        await test_server.close()


async def test_players_diagnostic_reports_the_rate_range() -> None:
    backend = FakeMprisBackend(
        {"vlc": MediaState(available=True, rate=1.5, minimum_rate=0.032, maximum_rate=32.0)}
    )
    body = await build_mpris_players_snapshot(backend)
    (player,) = body["players"]
    assert (player["rate"], player["minimum_rate"], player["maximum_rate"]) == (1.5, 0.032, 32.0)
