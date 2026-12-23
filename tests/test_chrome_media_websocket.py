from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest
import websockets
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).parent))

from conftest import make_test_server, requires_dbus
from deckd.mpris import DbusMprisBackend, PLAYER_INTERFACE
from test_mpris_dbus import FakeDbusBus

# ``DbusMprisBackend.start()`` imports dbus_fast.
pytestmark = requires_dbus


async def _boot_chrome_media_websocket(
    tmp_path: Path,
    bus: FakeDbusBus,
) -> tuple[TestServer, "Server", FakeDbusBus]:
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


async def test_chrome_media_snapshot_says_unsupported_when_backend_cannot_start(
    tmp_path: Path,
) -> None:
    """Without this frame the client can't tell an unsupported host from a slow snapshot,
    so it would show "Nothing playing" forever (macOS: no session bus)."""
    (tmp_path / "default.yaml").write_text(
        """
match: [default]
widgets:
  - id: browser
    kind: nowplaying
    size: [4, 2]
"""
    )
    server, *_ = make_test_server(decks_dir=tmp_path)
    # The post-``start()`` state when the bus connect failed.
    server.mpris = None
    server._mpris_unsupported = True
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            frame = await _next_chrome_media(ws)
            assert frame == {
                "type": "chrome_media",
                "available": False,
                "playing": False,
                "playing_count": 0,
                "supported": False,
            }
    finally:
        await server.stop()
        await test_server.close()


async def test_chrome_media_snapshot_stays_silent_when_feature_unconfigured(
    tmp_path: Path,
) -> None:
    """An unconfigured feature isn't an unsupported host, which is why
    ``_mpris_unsupported`` is a separate flag from ``mpris is None``."""
    (tmp_path / "default.yaml").write_text(
        """
match: [default]
widgets:
  - id: btn
    kind: button
    action: {key: a}
"""
    )
    server, *_ = make_test_server(decks_dir=tmp_path)
    assert server.mpris is None
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            with pytest.raises(asyncio.TimeoutError):
                await _next_chrome_media(ws)
    finally:
        await server.stop()
        await test_server.close()


async def _drain_initial(ws) -> None:
    assert json.loads(await asyncio.wait_for(ws.recv(), 2))["type"] == "deck"
    # Tests seed vlc, so the snapshot has exactly that row.
    while True:
        msg = json.loads(await asyncio.wait_for(ws.recv(), 2))
        if msg["type"] != "media_state":
            raise AssertionError(f"unexpected initial frame: {msg}")
        if msg["id"] == "mpris.vlc":
            break
    snap = json.loads(await asyncio.wait_for(ws.recv(), 2))
    assert snap["type"] == "chrome_media", f"expected snapshot, got {snap}"


async def _next_chrome_media(ws) -> dict:
    while True:
        msg = json.loads(await asyncio.wait_for(ws.recv(), 2))
        if msg["type"] == "chrome_media":
            return msg


async def test_chrome_media_emits_on_player_registration(tmp_path: Path) -> None:
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc", {"PlaybackStatus": "Paused"}
    )
    test_server, server, bus = await _boot_chrome_media_websocket(tmp_path, bus)
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            await _drain_initial(ws)
            bus.emit_name_owner_changed(
                "org.mpris.MediaPlayer2.vlc", None, ":1.99"
            )
            frame = await _next_chrome_media(ws)
            assert frame == {
                "type": "chrome_media",
                "available": True,
                "playing": False,
                "playing_count": 0,
                "supported": True,
            }
    finally:
        await server.stop()
        await test_server.close()


async def test_chrome_media_emits_on_playback_status_transition(
    tmp_path: Path,
) -> None:
    """The listener fires immediately, bypassing the pump's 1-second tick."""
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc", {"PlaybackStatus": "Paused"}
    )
    test_server, server, bus = await _boot_chrome_media_websocket(tmp_path, bus)
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            await _drain_initial(ws)
            # Registering first maps the owner so PropertiesChanged can route to a row.
            bus.emit_name_owner_changed(
                "org.mpris.MediaPlayer2.vlc", None, ":1.99"
            )
            reg = await _next_chrome_media(ws)
            assert reg["playing"] is False

            bus.emit_properties_changed(
                "org.mpris.MediaPlayer2.vlc",
                PLAYER_INTERFACE,
                {"PlaybackStatus": "Playing"},
            )
            frame = await _next_chrome_media(ws)
            assert frame == {
                "type": "chrome_media",
                "available": True,
                "playing": True,
                "playing_count": 1,
                "supported": True,
            }
    finally:
        await server.stop()
        await test_server.close()


async def test_chrome_media_does_not_emit_on_metadata_update(
    tmp_path: Path,
) -> None:
    """Playback traffic is high-frequency, so only PlaybackStatus changes may push a frame."""
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc", {"PlaybackStatus": "Playing"}
    )
    test_server, server, bus = await _boot_chrome_media_websocket(tmp_path, bus)
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            await _drain_initial(ws)

            bus.emit_properties_changed(
                "org.mpris.MediaPlayer2.vlc",
                PLAYER_INTERFACE,
                {
                    "Metadata": {
                        "xesam:title": "New Track",
                        "mpris:artUrl": "file:///cache/vlc/new.png",
                    }
                },
            )
            # Timeout is the pass path; a media_state from the pump tick is unrelated.
            try:
                stray = await asyncio.wait_for(ws.recv(), 0.3)
            except asyncio.TimeoutError:
                stray = None
            if stray is not None:
                assert stray["type"] != "chrome_media", (
                    f"unexpected chrome_media frame on metadata-only update: {stray}"
                )
    finally:
        await server.stop()
        await test_server.close()


async def test_chrome_media_emits_to_all_connected_sessions(tmp_path: Path) -> None:
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc", {"PlaybackStatus": "Playing"}
    )
    test_server, server, bus = await _boot_chrome_media_websocket(tmp_path, bus)
    url = f"ws://127.0.0.1:{test_server.port}/ws"
    try:
        async with websockets.connect(url) as first, websockets.connect(url) as second:
            await _drain_initial(first)
            await _drain_initial(second)

            bus.emit_name_owner_changed(
                "org.mpris.MediaPlayer2.vlc", None, ":1.99"
            )
            frame_a = await _next_chrome_media(first)
            frame_b = await _next_chrome_media(second)
            assert frame_a["playing"] is True
            assert frame_a["playing_count"] == 1
            assert frame_b["playing"] is True
            assert frame_b["playing_count"] == 1
    finally:
        await server.stop()
        await test_server.close()


async def test_chrome_media_emits_when_no_nowplaying_widget_mounted(
    tmp_path: Path,
) -> None:
    """The indicator is global chrome, not tied to the focused deck."""
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc", {"PlaybackStatus": "Playing"}
    )
    # The mpris deck brings the backend alive; the focused default deck has no nowplaying.
    (tmp_path / "default.yaml").write_text(
        """
match: [default]
widgets:
  - id: pad
    kind: trackpad
    size: [4, 2]
"""
    )
    (tmp_path / "mpris.yaml").write_text(
        """
match: [mpris]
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
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            assert json.loads(await asyncio.wait_for(ws.recv(), 2))["type"] == "deck"
            while True:
                msg = json.loads(await asyncio.wait_for(ws.recv(), 2))
                if msg["type"] == "chrome_media":
                    snap = msg
                    break
            assert snap == {
                "type": "chrome_media",
                "available": True,
                "playing": True,
                "playing_count": 1,
                "supported": True,
            }

            # spotify's status isn't cached yet, so it adds 0 to the playing tally,
            # but every NameOwnerChanged still fires a frame.
            bus.emit_name_owner_changed(
                "org.mpris.MediaPlayer2.spotify", None, ":1.42"
            )
            frame = await _next_chrome_media(ws)
            assert frame == {
                "type": "chrome_media",
                "available": True,
                "playing": True,
                "playing_count": 1,
                "supported": True,
            }
    finally:
        await server.stop()
        await test_server.close()
