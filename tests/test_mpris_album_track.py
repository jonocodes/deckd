"""Album and track number for MPRIS rows (issue #231, epic #225).

The expanded player shows ``Album · Track 3`` under the artist. The rules
come from the issue and ``docs/research/mpris-capabilities.md``:

* ``xesam:album`` is forwarded as ``album``, but ``""`` means "none":
  Firefox and VLC send an empty album for anything without one.
* The track number is ``xesam:trackNumber`` (an int, ``> 0``). VLC instead
  publishes a lower-case **string** key, ``xesam:tracknumber``, as ``"3"``
  or ``"3/12"``. Rhythmbox sends ``0`` for unknown. Anything that isn't a
  positive whole number is ``None``, which hides that part of the line.
* A track change replaces both, so one track's album never sticks to the
  next (a podcast after an album track, say).
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pydantic
import pytest
import websockets
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).parent))

from conftest import make_test_server, requires_dbus  # noqa: E402
from deckd import protocol as p  # noqa: E402
from deckd.media import MediaState  # noqa: E402
from deckd.mpris import (  # noqa: E402
    DbusMprisBackend,
    _apply_properties_changed,
    _properties_to_state,
    build_fake_mpris,
)
from test_mpris_dbus import FakeDbusBus  # noqa: E402


def _state(metadata: dict[str, Any]) -> MediaState:
    state, _ = _properties_to_state({"Metadata": metadata}, now=0.0)
    return state


# ---------------------------------------------------------------------------
# Album
# ---------------------------------------------------------------------------


def test_album_is_forwarded() -> None:
    assert _state({"xesam:album": "Highway Songs"}).album == "Highway Songs"


@pytest.mark.parametrize(
    "metadata",
    [
        pytest.param({}, id="missing"),
        pytest.param({"xesam:album": ""}, id="empty (Firefox, VLC)"),
        pytest.param({"xesam:album": "   "}, id="whitespace"),
        pytest.param({"xesam:album": ["Highway Songs"]}, id="not a string"),
    ],
)
def test_empty_or_bogus_album_is_none(metadata: dict[str, Any]) -> None:
    assert _state(metadata).album is None


# ---------------------------------------------------------------------------
# Track number
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        pytest.param({"xesam:trackNumber": 3}, 3, id="spec int"),
        pytest.param({"xesam:tracknumber": "3"}, 3, id="VLC string"),
        pytest.param({"xesam:tracknumber": "3/12"}, 3, id="VLC string N/M"),
        pytest.param({"xesam:tracknumber": " 7 / 12 "}, 7, id="VLC string padded"),
        pytest.param(
            {"xesam:trackNumber": 4, "xesam:tracknumber": "9"},
            4,
            id="spec key wins over VLC key",
        ),
        pytest.param(
            {"xesam:trackNumber": 0, "xesam:tracknumber": "5"},
            5,
            id="unusable spec key falls back to VLC key",
        ),
    ],
)
def test_track_number_is_parsed(metadata: dict[str, Any], expected: int) -> None:
    assert _state(metadata).track_number == expected


@pytest.mark.parametrize(
    "metadata",
    [
        pytest.param({}, id="missing (browsers, mpv)"),
        pytest.param({"xesam:trackNumber": 0}, id="zero (Rhythmbox unknown)"),
        pytest.param({"xesam:trackNumber": -2}, id="negative"),
        pytest.param({"xesam:trackNumber": True}, id="bool"),
        pytest.param({"xesam:trackNumber": 3.5}, id="float"),
        pytest.param({"xesam:tracknumber": ""}, id="VLC empty string"),
        pytest.param({"xesam:tracknumber": "0"}, id="VLC zero"),
        pytest.param({"xesam:tracknumber": "0/12"}, id="VLC zero of twelve"),
        pytest.param({"xesam:tracknumber": "/12"}, id="VLC no number"),
        pytest.param({"xesam:tracknumber": "A1"}, id="vinyl side"),
        pytest.param({"xesam:tracknumber": "-3"}, id="VLC negative"),
        pytest.param({"xesam:tracknumber": "³"}, id="non-ASCII digit"),
    ],
)
def test_unusable_track_number_is_none(metadata: dict[str, Any]) -> None:
    assert _state(metadata).track_number is None


# ---------------------------------------------------------------------------
# PropertiesChanged merges
# ---------------------------------------------------------------------------


def test_track_change_replaces_album_and_track_number() -> None:
    previous = _state({"xesam:album": "Highway Songs", "xesam:trackNumber": 3})
    nxt = _apply_properties_changed(
        previous,
        {"Metadata": {"xesam:album": "Night Drive", "xesam:tracknumber": "4/10"}},
        now=1.0,
    )
    assert (nxt.album, nxt.track_number) == ("Night Drive", 4)
    # The next item has neither (a podcast episode): the old album and
    # number must not survive it.
    podcast = _apply_properties_changed(
        nxt, {"Metadata": {"xesam:title": "Episode 12", "xesam:album": ""}}, now=2.0
    )
    assert (podcast.album, podcast.track_number) == (None, None)


def test_change_without_metadata_keeps_album_and_track_number() -> None:
    previous = _state({"xesam:album": "Highway Songs", "xesam:trackNumber": 3})
    paused = _apply_properties_changed(previous, {"PlaybackStatus": "Paused"}, now=1.0)
    assert (paused.album, paused.track_number) == ("Highway Songs", 3)


# ---------------------------------------------------------------------------
# Real bus shapes (Variant-wrapped) and the wire
# ---------------------------------------------------------------------------


def _variant(signature: str, value: Any) -> Any:
    from dbus_fast.signature import Variant

    return Variant(signature, value)


@requires_dbus
@pytest.mark.parametrize(
    ("key", "signature", "value"),
    [
        pytest.param("xesam:trackNumber", "i", 3, id="spec int32"),
        pytest.param("xesam:tracknumber", "s", "3/12", id="VLC string"),
    ],
)
async def test_album_and_track_number_unwrap_off_the_bus(
    key: str, signature: str, value: Any
) -> None:
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc",
        {
            "PlaybackStatus": _variant("s", "Playing"),
            "Metadata": _variant(
                "a{sv}",
                {
                    "xesam:album": _variant("s", "Highway Songs"),
                    key: _variant(signature, value),
                },
            ),
        },
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]

    state = await backend.read_state("vlc")
    assert state is not None
    assert (state.album, state.track_number) == ("Highway Songs", 3)


def test_wire_model_rejects_a_non_positive_track_number() -> None:
    msg = p.MediaStateMessage(type="media_state", id="mpris.vlc", track_number=3)
    assert msg.track_number == 3
    with pytest.raises(pydantic.ValidationError):
        p.MediaStateMessage(type="media_state", id="mpris.vlc", track_number=0)


def test_fake_seed_accepts_album_and_track_number() -> None:
    backend = build_fake_mpris(
        {"vlc": {"title": "Open Roads", "album": "Highway Songs", "track_number": 3}}
    )
    state = asyncio.run(backend.read_state("vlc"))
    assert state is not None
    assert (state.album, state.track_number) == ("Highway Songs", 3)


async def test_album_and_track_number_reach_the_client(tmp_path: Path) -> None:
    (tmp_path / "default.yaml").write_text(
        """
match: [default]
widgets:
  - id: browser
    kind: nowplaying
    size: [4, 2]
"""
    )
    backend = build_fake_mpris(
        {
            "spotify": {"title": "Open Roads", "album": "Highway Songs", "track_number": 3},
            "firefox": {"title": "A video"},
        }
    )
    server, *_ = make_test_server(decks_dir=tmp_path, mpris_backend=backend)
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    server.start_media_pump()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            assert json.loads(await asyncio.wait_for(ws.recv(), 2))["type"] == "deck"
            frames = [json.loads(await asyncio.wait_for(ws.recv(), 2)) for _ in range(2)]
        by_id = {f["id"]: f for f in frames}
        assert by_id["mpris.spotify"]["album"] == "Highway Songs"
        assert by_id["mpris.spotify"]["track_number"] == 3
        assert by_id["mpris.firefox"]["album"] is None
        assert by_id["mpris.firefox"]["track_number"] is None
    finally:
        await server.stop()
        await test_server.close()
