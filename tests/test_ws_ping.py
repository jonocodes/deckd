from __future__ import annotations

import asyncio
import json

import websockets

from conftest import ServerHandle


async def _until(ws: websockets.WebSocketClientProtocol, frame_type: str) -> dict:
    async def read() -> dict:
        while True:
            frame = json.loads(await ws.recv())
            if frame["type"] == frame_type:
                return frame

    return await asyncio.wait_for(read(), timeout=2)


async def test_ping_gets_pong(srv: ServerHandle) -> None:
    async with websockets.connect(srv.ws_url) as ws:
        await ws.send(json.dumps({"type": "ping"}))
        assert await _until(ws, "pong") == {"type": "pong"}


async def test_ping_is_answered_while_screen_locked(srv: ServerHandle) -> None:
    srv.server._session_locked = True
    async with websockets.connect(srv.ws_url) as ws:
        await ws.send(json.dumps({"type": "ping"}))
        assert await _until(ws, "pong") == {"type": "pong"}
