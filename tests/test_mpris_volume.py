"""Per-player volume for MPRIS rows (issue #229, epic #225).

The expanded player gets a volume slider for the player's *own* volume
(not the system volume). The rules under test come from the issue and
``docs/research/mpris-capabilities.md``:

* MPRIS ``Volume`` is a double in ``[0, 1]``; the wire is an int ``0..100``
  (the same ``volume`` the VLC widget already uses). VLC reports its stream
  volume, which can exceed 1 — the wire caps it at 100.
* A ``media_command`` ``volume`` for an ``mpris.*`` id writes
  ``Volume = value / 100`` clamped to ``[0, 1]`` (mpv silently ignores
  out-of-range writes).
* Browser players (``firefox.*`` / ``chromium.*`` bus names) never get a
  volume: Chrome's value is a constant and writes are ignored; Firefox can't
  report the page's volume and a write un-mutes the tab. The daemon drops
  the value and refuses the write, so the client just hides the slider.
* A player that doesn't report ``Volume`` has no volume.
* After a write the daemon re-reads ``Volume`` and caches what it got back,
  rather than trusting the reply — several players reply OK and do nothing.
* A ``Volume`` change made in the app (``PropertiesChanged``) reaches the
  cached state, so the slider follows it.
"""
from __future__ import annotations

import asyncio
import json
import math
import sys
from pathlib import Path
from typing import Any

import pytest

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
    _hides_volume,
    _properties_to_state,
    _volume_percent,
    _volume_target,
)

VLC = "org.mpris.MediaPlayer2.vlc"
FIREFOX_ROW = "firefox.instance_1_84"
FIREFOX = f"org.mpris.MediaPlayer2.{FIREFOX_ROW}"


# ---------------------------------------------------------------------------
# Pure rules: scaling, clamping, the browser rule
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0.0, 0),
        (0.42, 42),
        (0.555, 56),
        (1.0, 100),
        (1, 100),
        (0, 0),
        # VLC reports its stream volume, which can exceed 1 (up to 1.25 on
        # its own slider, more via PulseAudio). The wire caps at 100.
        (1.25, 100),
        # Off-spec negatives read as silent rather than vanishing.
        (-0.2, 0),
    ],
)
def test_volume_percent_scales_dbus_to_wire(value: float, expected: int) -> None:
    assert _volume_percent(value) == expected


@pytest.mark.parametrize("value", [None, "0.5", True, False, math.nan, math.inf, [0.5]])
def test_volume_percent_rejects_non_numbers(value: Any) -> None:
    assert _volume_percent(value) is None


@pytest.mark.parametrize(
    ("percent", "expected"),
    [
        (55, 0.55),
        (0, 0.0),
        (100, 1.0),
        (37.5, 0.375),
        # Clamped to [0, 1]: mpv silently ignores an out-of-range write.
        (150, 1.0),
        (-10, 0.0),
    ],
)
def test_volume_target_scales_and_clamps_wire_to_dbus(percent: float, expected: float) -> None:
    assert _volume_target(percent) == pytest.approx(expected)


@pytest.mark.parametrize("percent", [None, math.nan, math.inf, -math.inf, True])
def test_volume_target_refuses_non_finite(percent: Any) -> None:
    assert _volume_target(percent) is None


@pytest.mark.parametrize(
    ("row_id", "hidden"),
    [
        ("firefox.instance_1_84", True),
        ("firefox", True),
        # Chrome, Chromium and the other Chromium browsers all publish
        # ``chromium.instance<pid>``.
        ("chromium.instance4242", True),
        ("chromium", True),
        ("vlc", False),
        ("vlc.instance777", False),
        ("spotify", False),
        ("mpv.instance-1a2b3c4d", False),
        ("rhythmbox", False),
        # Only the exact first segment counts.
        ("firefoxpwa", False),
        ("chromiumish.instance1", False),
    ],
)
def test_browser_players_hide_volume(row_id: str, hidden: bool) -> None:
    assert _hides_volume(row_id) is hidden


def test_properties_to_state_maps_volume() -> None:
    state, _ = _properties_to_state({"PlaybackStatus": "Playing", "Volume": 0.42}, now=0.0)
    assert state.volume == 42


def test_properties_to_state_volume_none_when_unreported() -> None:
    state, _ = _properties_to_state({"PlaybackStatus": "Playing"}, now=0.0)
    assert state.volume is None


def test_properties_to_state_hides_volume_on_request() -> None:
    state, _ = _properties_to_state(
        {"PlaybackStatus": "Playing", "Volume": 1.0}, now=0.0, hide_volume=True
    )
    assert state.volume is None


def test_apply_properties_changed_updates_volume() -> None:
    previous = MediaState(available=True, volume=70)
    assert _apply_properties_changed(previous, {"Volume": 0.3}, now=0.0).volume == 30


def test_apply_properties_changed_ignores_volume_when_hidden() -> None:
    previous = MediaState(available=True, volume=None)
    state = _apply_properties_changed(previous, {"Volume": 0.3}, now=0.0, hide_volume=True)
    assert state.volume is None


def test_apply_properties_changed_ignores_unusable_volume() -> None:
    previous = MediaState(available=True, volume=70)
    assert _apply_properties_changed(previous, {"Volume": "loud"}, now=0.0).volume == 70


# ---------------------------------------------------------------------------
# DbusMprisBackend over the fake bus
# ---------------------------------------------------------------------------


def _backend(bus: Any, *rows: str) -> DbusMprisBackend:
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = list(rows)
    return backend


def _volume_sets(bus: Any) -> list[dict[str, Any]]:
    return [c for c in bus.calls if c["member"] == "Set"]


def _volume_gets(bus: Any) -> list[dict[str, Any]]:
    return [c for c in bus.calls if c["member"] == "Get" and c["body"][1:] == ["Volume"]]


@requires_dbus
@pytest.mark.asyncio
async def test_read_state_reports_volume_for_a_native_player() -> None:
    from test_mpris_dbus import FakeDbusBus

    bus = FakeDbusBus()
    bus.set_player_properties(VLC, {"PlaybackStatus": "Playing", "Volume": 0.7})
    state = await _backend(bus, "vlc").read_state("vlc")
    assert state is not None and state.volume == 70


@requires_dbus
@pytest.mark.parametrize("row_id", [FIREFOX_ROW, "chromium.instance4242"])
@pytest.mark.asyncio
async def test_read_state_hides_volume_for_browsers(row_id: str) -> None:
    from test_mpris_dbus import FakeDbusBus

    bus = FakeDbusBus()
    bus.set_player_properties(
        f"org.mpris.MediaPlayer2.{row_id}", {"PlaybackStatus": "Playing", "Volume": 1.0}
    )
    state = await _backend(bus, row_id).read_state(row_id)
    assert state is not None and state.volume is None


@requires_dbus
@pytest.mark.asyncio
async def test_volume_changed_in_the_app_reaches_the_cache() -> None:
    """The slider follows a change made in the player itself: a
    ``PropertiesChanged`` carrying ``Volume`` updates the cached state
    without another GetAll."""
    from test_mpris_dbus import FakeDbusBus

    bus = FakeDbusBus()
    bus.set_player_properties(VLC, {"PlaybackStatus": "Playing", "Volume": 0.7})
    backend = _backend(bus, "vlc")
    backend._owners = {"vlc": bus._owners[VLC]}
    bus.add_message_handler(backend._on_message)
    await backend.read_state("vlc")
    calls_before = len(bus.calls)

    bus.emit_properties_changed(VLC, PLAYER_INTERFACE, {"Volume": 0.25})

    state = await backend.read_state("vlc")
    assert state is not None and state.volume == 25
    assert len(bus.calls) == calls_before


@requires_dbus
@pytest.mark.asyncio
async def test_browser_volume_signal_is_ignored() -> None:
    from test_mpris_dbus import FakeDbusBus

    bus = FakeDbusBus()
    bus.set_player_properties(FIREFOX, {"PlaybackStatus": "Playing", "Volume": 1.0})
    backend = _backend(bus, FIREFOX_ROW)
    backend._owners = {FIREFOX_ROW: bus._owners[FIREFOX]}
    bus.add_message_handler(backend._on_message)
    await backend.read_state(FIREFOX_ROW)

    bus.emit_properties_changed(FIREFOX, PLAYER_INTERFACE, {"Volume": 0.4})

    state = await backend.read_state(FIREFOX_ROW)
    assert state is not None and state.volume is None


@requires_dbus
@pytest.mark.parametrize(
    ("percent", "written"),
    [(55.0, 0.55), (0.0, 0.0), (100.0, 1.0), (150.0, 1.0), (-10.0, 0.0)],
)
@pytest.mark.asyncio
async def test_volume_command_sets_the_scaled_clamped_value(percent: float, written: float) -> None:
    from test_mpris_dbus import FakeDbusBus

    bus = FakeDbusBus()
    bus.set_player_properties(VLC, {"PlaybackStatus": "Playing", "Volume": 0.7})
    backend = _backend(bus, "vlc")
    await backend.read_state("vlc")

    await backend.send_command("vlc", "volume", percent)

    [call] = _volume_sets(bus)
    assert call["destination"] == VLC
    assert call["interface"] == PROPERTIES_INTERFACE
    assert call["signature"] == "ssv"
    interface, name, variant = call["body"]
    assert (interface, name) == (PLAYER_INTERFACE, "Volume")
    assert variant.signature == "d"
    assert variant.value == pytest.approx(written)


@requires_dbus
@pytest.mark.asyncio
async def test_volume_command_reads_the_value_back() -> None:
    """After the write the daemon re-reads ``Volume`` and caches *that*:
    here the player rounds 0.55 down to 0.5, and the row says 50."""
    from test_mpris_dbus import FakeDbusBus

    bus = FakeDbusBus()
    bus.set_player_properties(VLC, {"PlaybackStatus": "Playing", "Volume": 0.7})
    bus.set_handler = lambda dest, name, value: bus._properties[dest].__setitem__(name, 0.5)
    backend = _backend(bus, "vlc")
    await backend.read_state("vlc")

    await backend.send_command("vlc", "volume", 55)

    assert len(_volume_gets(bus)) == 1
    assert bus.calls.index(_volume_sets(bus)[0]) < bus.calls.index(_volume_gets(bus)[0])
    state = await backend.read_state("vlc")
    assert state is not None and state.volume == 50


@requires_dbus
@pytest.mark.asyncio
async def test_a_write_the_player_ignores_shows_the_real_value() -> None:
    """A player that replies OK and does nothing keeps showing its real
    volume, not the value we asked for."""
    from test_mpris_dbus import FakeDbusBus

    bus = FakeDbusBus()
    bus.set_player_properties(VLC, {"PlaybackStatus": "Playing", "Volume": 0.7})
    bus.set_handler = lambda _dest, _name, _value: None
    backend = _backend(bus, "vlc")
    await backend.read_state("vlc")

    await backend.send_command("vlc", "volume", 20)

    state = await backend.read_state("vlc")
    assert state is not None and state.volume == 70


@requires_dbus
@pytest.mark.asyncio
async def test_a_failed_read_back_keeps_the_cached_value() -> None:
    """The write was accepted but the re-read fails: the cache keeps its
    last known value (the next ``PropertiesChanged`` corrects it) and the
    tap doesn't turn into an error toast."""
    from test_mpris_dbus import FakeDbusBus

    bus = FakeDbusBus()
    bus.set_player_properties(VLC, {"PlaybackStatus": "Playing", "Volume": 0.7})
    backend = _backend(bus, "vlc")
    await backend.read_state("vlc")
    real_call = bus.call

    async def call(message: Any) -> Any:
        if message.member == "Get" and list(message.body or [])[1:] == ["Volume"]:
            raise RuntimeError("player went quiet")
        return await real_call(message)

    bus.call = call  # type: ignore[method-assign]

    await backend.send_command("vlc", "volume", 20)

    state = await backend.read_state("vlc")
    assert state is not None and state.volume == 70


@requires_dbus
@pytest.mark.asyncio
async def test_a_rejected_volume_write_raises_for_feedback() -> None:
    from test_mpris_dbus import FakeDbusBus

    bus = FakeDbusBus()
    bus.set_player_properties(VLC, {"PlaybackStatus": "Playing", "Volume": 0.7})
    bus.player_methods = lambda _dest, member: member != "Set"
    backend = _backend(bus, "vlc")

    with pytest.raises(MprisCommandError) as excinfo:
        await backend.send_command("vlc", "volume", 20)
    assert excinfo.value.message == "player rejected the command"
    assert _volume_gets(bus) == []


@requires_dbus
@pytest.mark.parametrize("row_id", [FIREFOX_ROW, "chromium.instance4242"])
@pytest.mark.asyncio
async def test_volume_command_never_reaches_a_browser(row_id: str) -> None:
    """A Firefox write would un-mute the tab, and Chrome ignores it: the
    daemon refuses rather than trusting the client to hide the slider."""
    from test_mpris_dbus import FakeDbusBus

    bus = FakeDbusBus()
    backend = _backend(bus, row_id)

    await backend.send_command(row_id, "volume", 30)
    assert bus.calls == []


@requires_dbus
@pytest.mark.parametrize("value", [None, math.nan, math.inf])
@pytest.mark.asyncio
async def test_volume_command_without_a_usable_value_is_a_noop(value: Any) -> None:
    from test_mpris_dbus import FakeDbusBus

    bus = FakeDbusBus()
    backend = _backend(bus, "vlc")

    await backend.send_command("vlc", "volume", value)
    assert bus.calls == []


@requires_dbus
@pytest.mark.asyncio
async def test_read_back_after_the_row_left_writes_nothing() -> None:
    """The row quits while the read-back is in flight: nothing is cached
    for it (the next appearance starts clean)."""
    from test_mpris_dbus import FakeDbusBus

    bus = FakeDbusBus()
    bus.set_player_properties(VLC, {"PlaybackStatus": "Playing", "Volume": 0.7})
    backend = _backend(bus, "vlc")
    await backend.read_state("vlc")
    real_call = bus.call

    async def call(message: Any) -> Any:
        if message.member == "Get":
            backend._owned_names.remove("vlc")
            backend._forget_row("vlc")
        return await real_call(message)

    bus.call = call  # type: ignore[method-assign]

    await backend.send_command("vlc", "volume", 20)
    assert "vlc" not in backend._states


@requires_dbus
@pytest.mark.asyncio
async def test_a_signal_before_the_first_read_still_gets_the_volume() -> None:
    """A player that just appeared signals (``PlaybackStatus`` on play)
    before the media pump's first ``read_state``. The signal alone carries
    no ``Volume``, so the row must still get a full ``GetAll`` — otherwise
    the cache keeps ``volume=None`` (and no ``CanSeek`` / ``Rate``) for
    good, and the slider never shows for a native player."""
    from test_mpris_dbus import FakeDbusBus

    bus = FakeDbusBus()
    bus.set_player_properties(
        VLC, {"PlaybackStatus": "Paused", "Volume": 0.7, "CanSeek": True, "Rate": 1.0}
    )
    backend = _backend(bus)
    bus.add_message_handler(backend._on_message)
    bus.emit_name_owner_changed(VLC, None, bus._owners[VLC])

    bus._properties[VLC]["PlaybackStatus"] = "Playing"
    bus.emit_properties_changed(VLC, PLAYER_INTERFACE, {"PlaybackStatus": "Playing"})

    state = await backend.read_state("vlc")
    assert state is not None
    assert state.volume == 70
    assert state.can_seek is True
    assert state.playing is True
    # Once filled, later reads are cache hits again (issue #52).
    calls_before = len(bus.calls)
    await backend.read_state("vlc")
    assert [c for c in bus.calls[calls_before:] if c["member"] == "GetAll"] == []


@requires_dbus
@pytest.mark.asyncio
async def test_a_player_that_never_answers_the_write_does_not_hang(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A player that owns its name but never replies (SIGSTOPped, hung):
    the ``Set`` gives up after ``COMMAND_TIMEOUT_SECONDS`` with a retryable
    error, so the session's dispatch loop moves on."""
    import deckd.mpris as mpris_module
    from test_mpris_dbus import FakeDbusBus

    monkeypatch.setattr(mpris_module, "COMMAND_TIMEOUT_SECONDS", 0.05)
    bus = FakeDbusBus()
    bus.set_player_properties(VLC, {"PlaybackStatus": "Playing", "Volume": 0.7})
    backend = _backend(bus, "vlc")
    await backend.read_state("vlc")
    real_call = bus.call

    async def call(message: Any) -> Any:
        if message.member == "Set":
            await asyncio.Event().wait()
        return await real_call(message)

    bus.call = call  # type: ignore[method-assign]

    with pytest.raises(MprisCommandError) as excinfo:
        await asyncio.wait_for(backend.send_command("vlc", "volume", 20), timeout=2)
    assert excinfo.value.message == "player did not answer"
    assert excinfo.value.retryable is True
    assert _volume_gets(bus) == []


@requires_dbus
@pytest.mark.parametrize("command", ["play-pause", "seek-forward"])
@pytest.mark.asyncio
async def test_a_player_that_never_answers_a_transport_verb_does_not_hang(
    monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    import deckd.mpris as mpris_module
    from test_mpris_dbus import FakeDbusBus

    monkeypatch.setattr(mpris_module, "COMMAND_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(mpris_module, "POSITION_READ_TIMEOUT_SECONDS", 0.05)
    bus = FakeDbusBus()
    bus.set_player_properties(VLC, {"PlaybackStatus": "Playing"})
    backend = _backend(bus, "vlc")

    async def call(message: Any) -> Any:
        await asyncio.Event().wait()

    bus.call = call  # type: ignore[method-assign]

    with pytest.raises(MprisCommandError) as excinfo:
        await asyncio.wait_for(backend.send_command("vlc", command), timeout=2)
    assert excinfo.value.message == "player did not answer"


# ---------------------------------------------------------------------------
# Fake backend, server routing and diagnostics
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fake_backend_applies_a_volume_write() -> None:
    """The seeded fake (Playwright e2e) behaves like a player that honours
    the write, so a slider drag round-trips in the browser."""
    backend = FakeMprisBackend({"vlc": MediaState(available=True, volume=70)})
    await backend.send_command("vlc", "volume", 150)
    assert backend.commands == [("vlc", "volume", 150)]
    state = await backend.read_state("vlc")
    assert state is not None and state.volume == 100


@pytest.mark.asyncio
async def test_fake_backend_leaves_an_unreported_volume_alone() -> None:
    backend = FakeMprisBackend({"vlc": MediaState(available=True)})
    await backend.send_command("vlc", "volume", 40)
    state = await backend.read_state("vlc")
    assert state is not None and state.volume is None


async def test_volume_media_command_reaches_the_backend_with_its_value(tmp_path: Path) -> None:
    import websockets
    from aiohttp.test_utils import TestServer

    (tmp_path / "default.yaml").write_text(
        "match: [default]\nwidgets:\n  - id: browser\n    kind: nowplaying\n    size: [4, 2]\n"
    )
    backend = FakeMprisBackend(
        {"spotify": MediaState(available=True, playing=True, title="Spotify", volume=70)}
    )
    server, *_ = make_test_server(decks_dir=tmp_path, mpris_backend=backend)
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    server.start_media_pump()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            assert json.loads(await asyncio.wait_for(ws.recv(), 2))["type"] == "deck"
            first = json.loads(await asyncio.wait_for(ws.recv(), 2))
            assert first["id"] == "mpris.spotify"
            assert first["volume"] == 70
            await ws.send(
                json.dumps(
                    {"type": "media_command", "id": "mpris.spotify", "command": "volume", "value": 35}
                )
            )
            # The pump picks up the read-back value and broadcasts it.
            for _ in range(5):
                frame = json.loads(await asyncio.wait_for(ws.recv(), 3))
                if frame.get("id") == "mpris.spotify" and frame.get("volume") == 35:
                    break
            else:
                pytest.fail("no media_state with the new volume")
        assert backend.commands == [("spotify", "volume", 35.0)]
    finally:
        await server.stop()
        await test_server.close()


async def test_players_snapshot_includes_volume() -> None:
    backend = FakeMprisBackend({"vlc": MediaState(available=True, volume=42)})
    body = await build_mpris_players_snapshot(backend)
    (player,) = body["players"]
    assert player["volume"] == 42
