"""Chrome-media snapshot on a host with no D-Bus support at all.

Since issue #27 made ``dbus-fast`` an optional extra, ``__main__`` wires
``dbus_bus_factory=None`` whenever the import fails — every macOS install,
and any Linux install without the ``[dbus]`` extra. With no factory the
server never builds a ``DbusMprisBackend``, so the start-failure path that
marks MPRIS unsupported never runs either, and the daemon used to send no
``chrome_media`` frame at all: the client's now-playing view sat on
"Nothing playing" instead of "unsupported on this platform".

Unlike ``test_chrome_media_websocket.py`` this module needs no
``dbus_fast`` — it's exactly the host shape under test — so it runs on
macOS too.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
import websockets
from aiohttp.test_utils import TestServer

from deckd.input import ScrollController
from deckd.server import Server

from conftest import FakePointerSink, FakeScrollSink

NOWPLAYING_DECK = """
match: [default]
widgets:
  - id: browser
    kind: nowplaying
    size: [4, 2]
"""

BUTTON_DECK = """
match: [default]
widgets:
  - id: btn
    kind: button
    action: {key: a}
"""


def _server_without_dbus(decks_dir: Path) -> Server:
    """A ``Server`` built the way ``__main__`` builds it when
    ``dbus-fast`` isn't importable: no bus factory, no injected backend."""
    return Server(
        decks_dir=decks_dir,
        host="127.0.0.1",
        port=0,
        scroll=ScrollController(FakeScrollSink()),
        key_sink=FakePointerSink(),
        dbus_bus_factory=None,
    )


async def _next_chrome_media(ws) -> dict:
    while True:
        msg = json.loads(await asyncio.wait_for(ws.recv(), 2))
        if msg["type"] == "chrome_media":
            return msg


async def test_no_dbus_factory_with_nowplaying_deck_says_unsupported(
    tmp_path: Path,
) -> None:
    """A deck asks for now-playing and the host has no way to provide
    it, so the connect frames carry ``supported=False``."""
    (tmp_path / "default.yaml").write_text(NOWPLAYING_DECK)
    server = _server_without_dbus(tmp_path)
    assert server.mpris is None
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


async def test_no_dbus_factory_without_nowplaying_deck_stays_silent(
    tmp_path: Path,
) -> None:
    """No deck uses ``nowplaying``: an unconfigured feature, not an
    unsupported host. Same silence as the dbus-present case in
    ``test_chrome_media_websocket``."""
    (tmp_path / "default.yaml").write_text(BUTTON_DECK)
    server = _server_without_dbus(tmp_path)
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            with pytest.raises(asyncio.TimeoutError):
                await _next_chrome_media(ws)
    finally:
        await server.stop()
        await test_server.close()
