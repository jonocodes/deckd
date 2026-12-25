from __future__ import annotations

import asyncio
import time

import aiohttp
from aiohttp import WSCloseCode, WSMsgType

from conftest import DECKS_DIR, FakeDbusBusFactory, FakePointerSink, FakeScrollSink
from deckd.input import ScrollController
from deckd.server import Server


async def test_stop_closes_connected_clients_instead_of_waiting_for_them() -> None:
    server = Server(
        decks_dir=DECKS_DIR,
        bind=["127.0.0.1"],
        port=0,
        scroll=ScrollController(FakeScrollSink()),
        key_sink=FakePointerSink(),
        dbus_bus_factory=FakeDbusBusFactory(),
    )
    task = asyncio.create_task(server.start())
    async with aiohttp.ClientSession() as http:
        for _ in range(100):
            await asyncio.sleep(0.02)
            addrs = server._bound_addresses()
            if addrs and addrs[0][1] != 0:
                break
        host, port = addrs[0]
        ws = await http.ws_connect(f"http://{host}:{port}/ws")
        await ws.send_json({"type": "hello"})
        while (await ws.receive_json(timeout=5))["type"] != "deck":
            pass

        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        started = time.monotonic()
        await asyncio.wait_for(server.stop(), timeout=10)
        assert time.monotonic() - started < 5

        while (msg := await ws.receive(timeout=5)).type is not WSMsgType.CLOSE:
            assert msg.type is not WSMsgType.CLOSED
        assert msg.data == WSCloseCode.GOING_AWAY
