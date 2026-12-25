"""A bad or failing client message is answered with an ``error`` frame; the
socket, and with it the client's session, stays up."""

from __future__ import annotations

import asyncio
import json

import pytest
import websockets
from aiohttp.test_utils import TestServer

from conftest import DECKS_DIR, ServerHandle, make_test_server


async def _recv_until(ws, predicate, *, timeout: float = 2.0) -> dict:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise AssertionError("timed out waiting for a matching frame")
        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=remaining))
        if predicate(msg):
            return msg


def _is_error(msg: dict) -> bool:
    return msg.get("type") == "error"


async def _assert_still_serving(ws) -> None:
    await ws.send(json.dumps({"type": "ping"}))
    await _recv_until(ws, lambda m: m.get("type") == "pong")


@pytest.mark.parametrize(
    "raw",
    [
        json.dumps({"type": "press", "id": "open-url", "from_the_future": True}),
        json.dumps({"type": "teleport", "id": "open-url"}),
        json.dumps({"type": "jog", "id": "scroll-strip", "delta": "lots"}),
        json.dumps({"id": "open-url"}),
        json.dumps(["press", "open-url"]),
        "{not json",
    ],
    ids=["unknown-field", "unknown-type", "bad-field-type", "no-type", "not-an-object", "invalid-json"],
)
async def test_bad_message_answers_error_and_keeps_socket(srv: ServerHandle, raw: str) -> None:
    async with websockets.connect(srv.ws_url) as ws:
        await _recv_until(ws, lambda m: m.get("type") == "deck")
        await ws.send(raw)
        err = await _recv_until(ws, _is_error)
        assert err["reason"] == "bad_message"
        assert err["detail"]
        await _assert_still_serving(ws)
    assert srv.called == []


async def test_bad_message_detail_does_not_echo_values(srv: ServerHandle) -> None:
    async with websockets.connect(srv.ws_url) as ws:
        await _recv_until(ws, lambda m: m.get("type") == "deck")
        await ws.send(json.dumps({"type": "type", "text": 42, "secret": "hunter2"}))
        err = await _recv_until(ws, _is_error)
        assert "hunter2" not in err["detail"]
        assert "42" not in err["detail"]


async def test_handler_exception_answers_error_and_keeps_socket(
    srv: ServerHandle, monkeypatch
) -> None:
    async def boom(*_args, **_kwargs):
        raise RuntimeError("handler bug")

    monkeypatch.setattr(srv.server, "_dispatch_press", boom)
    async with websockets.connect(srv.ws_url) as ws:
        await _recv_until(ws, lambda m: m.get("type") == "deck")
        await ws.send(json.dumps({"type": "press", "id": "open-url"}))
        err = await _recv_until(ws, _is_error)
        assert err["reason"] == "internal_error"
        assert "handler bug" not in json.dumps(err)
        await _assert_still_serving(ws)


async def test_valid_message_after_bad_one_still_runs(srv: ServerHandle) -> None:
    async with websockets.connect(srv.ws_url) as ws:
        await _recv_until(ws, lambda m: m.get("type") == "deck")
        await ws.send(json.dumps({"type": "press", "id": "open-url", "extra": 1}))
        await _recv_until(ws, _is_error)
        await ws.send(json.dumps({"type": "press", "id": "open-url"}))
        await _assert_still_serving(ws)
    assert srv.called == [("shell", "xdg-open https://example.com")]


async def test_hello_tolerates_unknown_fields_without_auth(srv: ServerHandle) -> None:
    async with websockets.connect(srv.ws_url) as ws:
        await _recv_until(ws, lambda m: m.get("type") == "deck")
        await ws.send(json.dumps({"type": "hello", "client": "web", "capabilities": ["x"]}))
        await ws.send(json.dumps({"type": "ping"}))
        reply = await _recv_until(ws, lambda m: m.get("type") in {"pong", "error"})
        assert reply["type"] == "pong"


@pytest.fixture
async def authed_port():
    server, *_ = make_test_server(decks_dir=DECKS_DIR, password="s3cret")
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        yield ts.port
    finally:
        await ts.close()
        await server.scroll.close()


async def test_hello_tolerates_unknown_fields_with_auth(authed_port: int) -> None:
    async with websockets.connect(f"ws://127.0.0.1:{authed_port}/ws") as ws:
        await ws.send(
            json.dumps({"type": "hello", "password": "s3cret", "capabilities": ["x"]})
        )
        first = await _recv_until(ws, lambda m: True)
        assert first["type"] == "deck"


@pytest.mark.parametrize(
    "hello",
    [{"type": "hello", "password": 1234}, ["hello"], {"type": "hello", "password": None}],
    ids=["non-string-password", "not-an-object", "null-password"],
)
async def test_malformed_hello_is_unauthorized_not_a_crash(authed_port: int, hello) -> None:
    async with websockets.connect(f"ws://127.0.0.1:{authed_port}/ws") as ws:
        await ws.send(json.dumps(hello))
        err = await _recv_until(ws, _is_error)
        assert err["reason"] == "unauthorized"
