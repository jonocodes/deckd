"""No loopback exemption: with a password set, every WebSocket and HTTP control
connection must present it, so auth stays correct behind any proxy."""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from typing import AsyncIterator

import aiohttp
import pytest
import websockets
from aiohttp.test_utils import TestServer

from conftest import DECKS_DIR, make_test_server
from deckd.protocol import WS_CLOSE_UNAUTHORIZED

PASSWORD = "s3cret-shared-password"


@asynccontextmanager
async def _serve(*, password: str | None) -> AsyncIterator[tuple[int, object]]:
    server, _scroll, _key, _dbus = make_test_server(
        decks_dir=DECKS_DIR, password=password
    )
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        yield ts.port or 0, server
    finally:
        await ts.close()
        await server.scroll.close()


async def _recv(ws, timeout: float = 2.0) -> dict:
    return json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))


async def test_ws_without_password_rejected() -> None:
    async with _serve(password=PASSWORD) as (port, _):
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as ws:
            await ws.send(json.dumps({"type": "hello", "client": "web"}))
            assert await _recv(ws) == {"type": "error", "reason": "unauthorized"}
            # Browsers can drop the error frame when it's coalesced with the
            # close, so the client keys off the close code too.
            with pytest.raises(websockets.ConnectionClosed) as excinfo:
                await _recv(ws)
            assert excinfo.value.rcvd.code == WS_CLOSE_UNAUTHORIZED


async def test_ws_with_wrong_password_rejected() -> None:
    async with _serve(password=PASSWORD) as (port, _):
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as ws:
            await ws.send(
                json.dumps({"type": "hello", "client": "web", "password": "nope"})
            )
            assert await _recv(ws) == {"type": "error", "reason": "unauthorized"}
            with pytest.raises(websockets.ConnectionClosed):
                await _recv(ws)


async def test_ws_with_correct_password_accepted() -> None:
    async with _serve(password=PASSWORD) as (port, _):
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as ws:
            await ws.send(
                json.dumps({"type": "hello", "client": "web", "password": PASSWORD})
            )
            deck = await _recv(ws)
            assert deck["type"] == "deck"
            assert len(deck["widgets"]) > 0


async def test_ws_no_auth_configured_needs_no_password() -> None:
    async with _serve(password=None) as (port, _):
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as ws:
            await ws.send(json.dumps({"type": "hello", "client": "web"}))
            deck = await _recv(ws)
            assert deck["type"] == "deck"


async def test_ws_demo_pin_applies_on_authenticated_hello() -> None:
    """The auth path consumes the hello, so the pin must be applied from it
    before the initial push."""
    async with _serve(password=PASSWORD) as (port, _):
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as ws:
            await ws.send(
                json.dumps(
                    {
                        "type": "hello",
                        "client": "web",
                        "password": PASSWORD,
                        "deck": "firefox",
                    }
                )
            )
            deck = await _recv(ws)
            assert deck["app"] == "firefox"
            assert "back" in [w["id"] for w in deck["widgets"]]


async def test_http_without_password_is_401() -> None:
    async with _serve(password=PASSWORD) as (port, _):
        async with aiohttp.ClientSession() as http:
            async with http.post(f"http://127.0.0.1:{port}/reload") as r:
                assert r.status == 401
            async with http.post(f"http://127.0.0.1:{port}/deck/firefox") as r:
                assert r.status == 401


async def test_http_with_wrong_password_is_401() -> None:
    async with _serve(password=PASSWORD) as (port, _):
        headers = {"X-Deckd-Password": "wrong"}
        async with aiohttp.ClientSession() as http:
            async with http.post(f"http://127.0.0.1:{port}/reload", headers=headers) as r:
                assert r.status == 401


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/reload"),
        ("POST", "/deck/firefox"),
        ("PUT", "/decks/firefox"),
        ("POST", "/decks"),
        ("POST", "/mpris/row/command"),
        ("GET", "/desktop-apps"),
    ],
)
async def test_each_rejected_request_counts_once(method: str, path: str) -> None:
    async with _serve(password=PASSWORD) as (port, server):
        async with aiohttp.ClientSession() as http:
            async with http.request(method, f"http://127.0.0.1:{port}{path}") as r:
                assert r.status == 401
        assert server.metrics.http_auth_failures_total == 1  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("headers", "expected_failures"),
    [
        ({}, 0),
        ({"X-Deckd-Password": PASSWORD}, 0),
        ({"X-Deckd-Password": "wrong"}, 1),
    ],
    ids=["anonymous", "correct", "wrong"],
)
async def test_decks_list_counts_only_a_wrong_password(
    headers: dict[str, str], expected_failures: int
) -> None:
    """``GET /decks`` serves a summary to anonymous callers, so only a wrong
    password is a brute-force signal."""
    async with _serve(password=PASSWORD) as (port, server):
        auth_events: list[object] = []

        async def _sink(event) -> None:
            if event.name == "auth":
                auth_events.append(event)

        server.events.subscribe(_sink)  # type: ignore[attr-defined]
        async with aiohttp.ClientSession() as http:
            async with http.get(
                f"http://127.0.0.1:{port}/decks", headers=headers
            ) as r:
                assert r.status == 200
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert server.metrics.http_auth_failures_total == expected_failures  # type: ignore[attr-defined]
        assert len(auth_events) == expected_failures


async def test_http_with_correct_password_ok() -> None:
    async with _serve(password=PASSWORD) as (port, _):
        headers = {"X-Deckd-Password": PASSWORD}
        async with aiohttp.ClientSession() as http:
            async with http.post(f"http://127.0.0.1:{port}/reload", headers=headers) as r:
                assert r.status == 200
            async with http.post(
                f"http://127.0.0.1:{port}/deck/firefox", headers=headers
            ) as r:
                assert r.status == 200


async def test_http_no_auth_configured_needs_no_password() -> None:
    async with _serve(password=None) as (port, _):
        async with aiohttp.ClientSession() as http:
            async with http.post(f"http://127.0.0.1:{port}/reload") as r:
                assert r.status == 200


async def test_health_is_open_even_with_auth_on() -> None:
    async with _serve(password=PASSWORD) as (port, _):
        async with aiohttp.ClientSession() as http:
            async with http.get(f"http://127.0.0.1:{port}/health") as r:
                assert r.status == 200
                body = await r.json()
    assert body["ok"] is True


async def test_password_value_never_logged_after_startup(caplog) -> None:
    async with _serve(password=PASSWORD) as (port, _):
        with caplog.at_level("DEBUG", logger="deckd"):
            async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as ws:
                await ws.send(
                    json.dumps({"type": "hello", "client": "web", "password": "wrong"})
                )
                await _recv(ws)  # unauthorized
            async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as ws:
                await ws.send(
                    json.dumps({"type": "hello", "client": "web", "password": PASSWORD})
                )
                await _recv(ws)  # deck
            async with aiohttp.ClientSession() as http:
                async with http.post(
                    f"http://127.0.0.1:{port}/reload",
                    headers={"X-Deckd-Password": PASSWORD},
                ) as r:
                    assert r.status == 200

    for record in caplog.records:
        assert PASSWORD not in record.getMessage(), (
            f"password leaked in {record.levelname} log: {record.getMessage()!r}"
        )
