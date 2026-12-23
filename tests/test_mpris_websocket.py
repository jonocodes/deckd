from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import websockets
from aiohttp.test_utils import TestServer

# tests/ has no ``__init__.py``; this makes ``test_mpris_dbus``'s
# ``FakeDbusBus`` importable.
sys.path.insert(0, str(Path(__file__).parent))

from conftest import make_test_server, requires_dbus
from deckd.media import MediaState
from deckd.mpris import (
    DbusMprisBackend,
    FakeMprisBackend,
    PLAYER_INTERFACE,
)
from test_mpris_dbus import FakeDbusBus


async def test_mpris_rows_and_commands_cross_websocket_boundary(tmp_path: Path) -> None:
    (tmp_path / "default.yaml").write_text(
        """
match: [default]
widgets:
  - id: browser
    kind: nowplaying
    size: [4, 2]
"""
    )
    backend = FakeMprisBackend(
        {
            "vlc": MediaState(available=True, stale=False, playing=True, title="VLC"),
            "spotify": MediaState(available=True, stale=False, playing=False, title="Spotify"),
        }
    )
    server, *_ = make_test_server(decks_dir=tmp_path, mpris_backend=backend)
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    server.start_media_pump()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            assert json.loads(await asyncio.wait_for(ws.recv(), 2))["type"] == "deck"
            received = [
                json.loads(await asyncio.wait_for(ws.recv(), 2)) for _ in range(2)
            ]
            assert {message["id"] for message in received} == {"mpris.vlc", "mpris.spotify"}
            await ws.send(
                json.dumps(
                    {
                        "type": "media_command",
                        "id": "mpris.spotify",
                        "command": "next",
                    }
                )
            )
            await asyncio.sleep(0.05)
        assert backend.commands == [("spotify", "next")]
    finally:
        await server.stop()
        await test_server.close()


async def test_mpris_seek_value_crosses_websocket_boundary(tmp_path: Path) -> None:
    (tmp_path / "default.yaml").write_text(
        """
match: [default]
widgets:
  - id: browser
    kind: nowplaying
    size: [4, 2]
"""
    )
    backend = FakeMprisBackend(
        {"vlc": MediaState(available=True, stale=False, playing=True, title="VLC", duration=200.0)}
    )
    server, *_ = make_test_server(decks_dir=tmp_path, mpris_backend=backend)
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    server.start_media_pump()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            assert json.loads(await asyncio.wait_for(ws.recv(), 2))["type"] == "deck"
            await ws.send(
                json.dumps(
                    {"type": "media_command", "id": "mpris.vlc", "command": "seek", "value": 87.5}
                )
            )
            for _ in range(40):
                if backend.commands:
                    break
                await asyncio.sleep(0.01)
        assert backend.commands == [("vlc", "seek", 87.5)]
        assert server.metrics.mpris_command_total == {"seek": 1}
    finally:
        await server.stop()
        await test_server.close()


async def test_mpris_rows_flow_when_browser_is_a_non_current_view(
    tmp_path: Path,
) -> None:
    """The real-world shape: a client pins the ``mpris`` view while some
    other app is focused."""
    # Current/default deck has no nowplaying widget...
    (tmp_path / "default.yaml").write_text(
        """
match: [default]
widgets:
  - id: pad
    kind: trackpad
    size: [4, 2]
"""
    )
    # ...the browser lives only in the separate mpris view deck.
    (tmp_path / "mpris.yaml").write_text(
        """
match: [mpris]
widgets:
  - id: browser
    kind: nowplaying
    size: [4, 2]
"""
    )
    backend = FakeMprisBackend(
        {"vlc": MediaState(available=True, stale=False, playing=True, title="VLC")}
    )
    server, *_ = make_test_server(decks_dir=tmp_path, mpris_backend=backend)
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    server.start_media_pump()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            assert json.loads(await asyncio.wait_for(ws.recv(), 2))["type"] == "deck"
            state = json.loads(await asyncio.wait_for(ws.recv(), 2))
            assert state["id"] == "mpris.vlc"
    finally:
        await server.stop()
        await test_server.close()


async def test_late_session_receives_current_players_via_snapshot(
    tmp_path: Path,
) -> None:
    """The pump only broadcasts on change and MPRIS state is static while a
    track plays, so a late client depends on the connect-time snapshot."""
    (tmp_path / "default.yaml").write_text(
        """
match: [default]
widgets:
  - id: browser
    kind: nowplaying
    size: [4, 2]
"""
    )
    backend = FakeMprisBackend(
        {"vlc": MediaState(available=True, stale=False, playing=True, title="VLC")}
    )
    server, *_ = make_test_server(decks_dir=tmp_path, mpris_backend=backend)
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    server.start_media_pump()
    url = f"ws://127.0.0.1:{test_server.port}/ws"
    try:
        # First client drains the pump's initial broadcast, populating the
        # pump's global ``last`` cache so it won't re-broadcast on change.
        async with websockets.connect(url) as first:
            assert json.loads(await asyncio.wait_for(first.recv(), 2))["type"] == "deck"
            assert json.loads(await asyncio.wait_for(first.recv(), 2))["id"] == "mpris.vlc"
            # Let the pump run another cycle so ``last`` is definitely set.
            await asyncio.sleep(1.1)
            # Second client connects late — must still see the player via the
            # connect-time snapshot, not wait for a (never-coming) change.
            async with websockets.connect(url) as second:
                assert json.loads(await asyncio.wait_for(second.recv(), 2))["type"] == "deck"
                snap = json.loads(await asyncio.wait_for(second.recv(), 2))
                assert snap["type"] == "media_state"
                assert snap["id"] == "mpris.vlc"
    finally:
        await server.stop()
        await test_server.close()


async def _boot_mpris_websocket(
    tmp_path: Path,
    bus: FakeDbusBus,
) -> tuple[TestServer, "Server", FakeDbusBus]:
    """The deck's single ``nowplaying`` widget makes the server wire a real
    :class:`DbusMprisBackend` on ``bus``."""
    (tmp_path / "default.yaml").write_text(
        """
match: [default]
widgets:
  - id: browser
    kind: nowplaying
    size: [4, 2]
"""
    )
    server, *_ = make_test_server(
        decks_dir=tmp_path,
        mpris_backend=DbusMprisBackend(bus_factory=lambda _bt: bus),
    )
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    if isinstance(server.mpris, DbusMprisBackend):
        await server.mpris.start()
    server.start_media_pump()
    return test_server, server, bus


@requires_dbus
async def test_control_flags_cross_websocket(tmp_path: Path) -> None:
    """An unreported flag arrives as ``null`` (unknown), which the client
    keeps live."""
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.kiosk",
        {
            "PlaybackStatus": "Playing",
            "CanControl": False,
            "CanPlay": True,
            "CanPause": False,
        },
    )
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc", {"PlaybackStatus": "Paused"}
    )
    test_server, server, bus = await _boot_mpris_websocket(tmp_path, bus)
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            assert json.loads(await asyncio.wait_for(ws.recv(), 2))["type"] == "deck"
            received = [json.loads(await asyncio.wait_for(ws.recv(), 2)) for _ in range(2)]
            flags = {
                m["id"]: (m["can_control"], m["can_play"], m["can_pause"])
                for m in received
                if m["type"] == "media_state"
            }
        assert flags == {
            "mpris.kiosk": (False, True, False),
            "mpris.vlc": (None, None, None),
        }
    finally:
        await server.stop()
        await test_server.close()


@requires_dbus
async def test_dbus_mpris_round_trips_across_websocket(tmp_path: Path) -> None:
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc",
        {"PlaybackStatus": "Playing", "Metadata": {"xesam:title": "VLC Playing"}},
    )
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.spotify",
        {"PlaybackStatus": "Paused", "Metadata": {"xesam:title": "Spotify"}},
    )
    test_server, server, bus = await _boot_mpris_websocket(tmp_path, bus)
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            assert json.loads(await asyncio.wait_for(ws.recv(), 2))["type"] == "deck"
            received = [
                json.loads(await asyncio.wait_for(ws.recv(), 2)) for _ in range(2)
            ]
            ids = {message["id"] for message in received if message["type"] == "media_state"}
            assert ids == {"mpris.vlc", "mpris.spotify"}

            await ws.send(
                json.dumps(
                    {
                        "type": "media_command",
                        "id": "mpris.spotify",
                        "command": "play-pause",
                    }
                )
            )
            # Pump loop sleeps 1s; let the dispatch settle.
            await asyncio.sleep(0.1)

        playlist_calls = [
            c
            for c in bus.calls
            if c["interface"] == PLAYER_INTERFACE and c["member"] == "PlayPause"
        ]
        assert playlist_calls, "expected a PlayPause call on the Player interface"
        assert playlist_calls[0]["destination"] == "org.mpris.MediaPlayer2.spotify"
    finally:
        await server.stop()
        await test_server.close()


@requires_dbus
async def test_all_browser_commands_round_trip_through_dbus(tmp_path: Path) -> None:
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc",
        {"PlaybackStatus": "Playing", "Metadata": {"xesam:title": "VLC Playing"}},
    )
    test_server, server, bus = await _boot_mpris_websocket(tmp_path, bus)
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            assert json.loads(await asyncio.wait_for(ws.recv(), 2))["type"] == "deck"
            # Drain the initial media_state for vlc so the pump's cache
            # is warm before we start sending commands.
            await asyncio.wait_for(ws.recv(), 2)

            for command in ("play-pause", "next", "previous", "seek-back", "seek-forward"):
                await ws.send(
                    json.dumps(
                        {
                            "type": "media_command",
                            "id": "mpris.vlc",
                            "command": command,
                        }
                    )
                )
                # Let the dispatch await the bus round-trip.
                await asyncio.sleep(0.05)
    finally:
        await server.stop()
        await test_server.close()

    player_calls = [
        c
        for c in bus.calls
        if c["interface"] == PLAYER_INTERFACE
        and c["member"] in {"PlayPause", "Next", "Previous", "Seek"}
    ]
    assert [c["member"] for c in player_calls] == [
        "PlayPause", "Next", "Previous", "Seek", "Seek",
    ]
    # The ±10 s skips carry the signed microsecond offset MPRIS expects.
    assert [c["body"] for c in player_calls if c["member"] == "Seek"] == [
        [-10_000_000],
        [10_000_000],
    ]
    assert all(c["destination"] == "org.mpris.MediaPlayer2.vlc" for c in player_calls)


async def _recv_media_state(ws: Any, row_id: str, timeout: float = 3.0) -> dict[str, Any]:

    async def _loop() -> dict[str, Any]:
        while True:
            message = json.loads(await ws.recv())
            if message.get("type") == "media_state" and message.get("id") == row_id:
                return message

    return await asyncio.wait_for(_loop(), timeout)


async def test_vanished_player_broadcasts_an_unavailable_tombstone(
    tmp_path: Path,
) -> None:
    """The pump only broadcasts rows still on the bus, so without this frame
    the client would keep the dead row (and an open expanded player)."""
    (tmp_path / "default.yaml").write_text(
        """
match: [default]
widgets:
  - id: browser
    kind: nowplaying
    size: [4, 2]
"""
    )
    backend = FakeMprisBackend(
        {
            "vlc": MediaState(available=True, stale=False, playing=True, title="VLC"),
            "spotify": MediaState(available=True, stale=False, playing=False, title="Spotify"),
        }
    )
    server, *_ = make_test_server(decks_dir=tmp_path, mpris_backend=backend)
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    server.start_media_pump()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            assert (await _recv_media_state(ws, "mpris.vlc"))["available"] is True
            del backend.states["vlc"]
            tombstone = await _recv_media_state(ws, "mpris.vlc")
            assert tombstone["available"] is False
            assert tombstone["title"] is None
            # The player coming back is a fresh row again, not swallowed by
            # the pump's change cache.
            backend.states["vlc"] = MediaState(available=True, stale=False, title="VLC again")
            back = await _recv_media_state(ws, "mpris.vlc")
            assert back["available"] is True
            assert back["title"] == "VLC again"
    finally:
        await server.stop()
        await test_server.close()


@requires_dbus
async def test_name_owner_changed_removal_reaches_the_client(tmp_path: Path) -> None:
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc",
        {"PlaybackStatus": "Playing", "Metadata": {"xesam:title": "VLC Playing"}},
    )
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.spotify",
        {"PlaybackStatus": "Paused", "Metadata": {"xesam:title": "Spotify"}},
    )
    bus.set_owner("org.mpris.MediaPlayer2.vlc", ":1.42")
    test_server, server, bus = await _boot_mpris_websocket(tmp_path, bus)
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            assert (await _recv_media_state(ws, "mpris.vlc"))["available"] is True
            bus.emit_name_owner_changed("org.mpris.MediaPlayer2.vlc", ":1.42", None)
            tombstone = await _recv_media_state(ws, "mpris.vlc")
            assert tombstone["available"] is False
        assert isinstance(server.mpris, DbusMprisBackend)
        assert server.mpris.row_ids() == ["spotify"]
    finally:
        await server.stop()
        await test_server.close()
