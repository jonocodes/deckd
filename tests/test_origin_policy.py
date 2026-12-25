"""A web page on another site can't read the daemon's routes, open its
WebSocket, or write a deck; same-origin pages and non-browser clients can."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import aiohttp
import pytest
import websockets
from websockets.exceptions import InvalidStatus
from aiohttp.test_utils import TestServer

from conftest import DECKS_DIR, make_test_server
from deckd.server import Server
from deckd.origin import is_same_origin, normalize_allowed_origins, parse_origin

EVIL = "http://evil.example"

READ_ROUTES = [
    "/diag",
    "/decks",
    "/actions/recent",
    "/metrics",
    "/mpris/players",
    "/mpris/events/recent",
]


@pytest.fixture
async def daemon(tmp_path: Path):
    """A no-auth daemon on a writable copy of the fixture decks."""
    for src in DECKS_DIR.glob("*.yaml"):
        (tmp_path / src.name).write_text(src.read_text())
    server, *_ = make_test_server(decks_dir=tmp_path)
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        yield server, ts.port, tmp_path
    finally:
        await ts.close()
        await server.scroll.close()


async def _get(port: int, path: str, headers: dict[str, str] | None = None):
    async with aiohttp.ClientSession() as http:
        async with http.get(f"http://127.0.0.1:{port}{path}", headers=headers or {}) as r:
            return r.status, dict(r.headers)


@pytest.mark.parametrize("path", READ_ROUTES)
async def test_read_routes_send_no_wildcard_cors(daemon, path: str) -> None:
    _server, port, _ = daemon
    status, headers = await _get(port, path)
    assert status == 200
    assert "Access-Control-Allow-Origin" not in headers


async def test_health_stays_readable_from_anywhere(daemon) -> None:
    _server, port, _ = daemon
    status, headers = await _get(port, "/health", {"Origin": EVIL})
    assert status == 200
    assert headers["Access-Control-Allow-Origin"] == "*"


@pytest.mark.parametrize("path", READ_ROUTES)
async def test_foreign_origin_is_refused(daemon, path: str) -> None:
    _server, port, _ = daemon
    status, _ = await _get(port, path, {"Origin": EVIL})
    assert status == 403


@pytest.mark.parametrize("origin", ["null", "file://", "not a url", "http://127.0.0.1:1"])
async def test_opaque_or_mismatched_origin_is_refused(daemon, origin: str) -> None:
    _server, port, _ = daemon
    status, _ = await _get(port, "/diag", {"Origin": origin})
    assert status == 403


async def test_same_origin_and_no_origin_are_allowed(daemon) -> None:
    _server, port, _ = daemon
    assert (await _get(port, "/diag"))[0] == 200
    assert (await _get(port, "/diag", {"Origin": f"http://127.0.0.1:{port}"}))[0] == 200


async def test_proxied_same_origin_is_allowed(daemon) -> None:
    """The Vite dev proxy keeps the browser's Host; a TLS proxy may only forward it."""
    _server, port, _ = daemon
    vite = {"Origin": "https://lute.tail1.ts.net:5173", "Host": "lute.tail1.ts.net:5173"}
    assert (await _get(port, "/diag", vite))[0] == 200
    forwarded = {
        "Origin": "https://lute.tail1.ts.net",
        "X-Forwarded-Host": "lute.tail1.ts.net",
    }
    assert (await _get(port, "/diag", forwarded))[0] == 200


async def test_cross_site_post_without_body_is_refused(daemon) -> None:
    """A plain HTML form can POST ``/reload`` or ``/deck/<id>``; its Origin gives it away."""
    _server, port, _ = daemon
    async with aiohttp.ClientSession() as http:
        for path in ("/reload", "/deck/default"):
            async with http.post(f"http://127.0.0.1:{port}{path}", headers={"Origin": EVIL}) as r:
                assert r.status == 403


async def test_websocket_refuses_a_foreign_origin(daemon) -> None:
    _server, port, _ = daemon
    with pytest.raises(InvalidStatus) as exc:
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws", origin=EVIL):
            pass
    assert exc.value.response.status_code == 403


@pytest.mark.parametrize("origin", [None, "same"])
async def test_websocket_accepts_same_origin_and_no_origin(daemon, origin) -> None:
    _server, port, _ = daemon
    kwargs = {"origin": f"http://127.0.0.1:{port}"} if origin == "same" else {}
    async with websockets.connect(f"ws://127.0.0.1:{port}/ws", **kwargs) as ws:
        first = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
    assert first["type"] == "deck"


SHELL_DECK = {
    "match": ["evil"],
    "widgets": [{"id": "pwn", "kind": "button", "action": {"shell": "touch /tmp/pwned"}}],
}


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/decks", SHELL_DECK),
        ("PUT", "/decks/default", SHELL_DECK),
        ("POST", "/decks/default/rename", {"id": "renamed"}),
        ("POST", "/mpris/vlc/command", {"command": "play-pause"}),
    ],
)
@pytest.mark.parametrize("content_type", ["text/plain", "application/x-www-form-urlencoded", None])
async def test_writes_require_a_json_content_type(
    daemon, method: str, path: str, body: dict, content_type: str | None
) -> None:
    """Without it a cross-site "simple request" needs no preflight and carries
    no custom header, so with ``--no-auth`` nothing else would stop it."""
    _server, port, decks_dir = daemon
    before = sorted(p.name for p in decks_dir.iterdir())
    headers = {"Content-Type": content_type} if content_type else {}
    async with aiohttp.ClientSession(skip_auto_headers=["Content-Type"]) as http:
        async with http.request(
            method, f"http://127.0.0.1:{port}{path}", data=json.dumps(body), headers=headers
        ) as r:
            assert r.status == 415
    assert sorted(p.name for p in decks_dir.iterdir()) == before


async def test_json_with_charset_is_accepted(daemon) -> None:
    _server, port, decks_dir = daemon
    async with aiohttp.ClientSession() as http:
        async with http.post(
            f"http://127.0.0.1:{port}/decks",
            data=json.dumps({"id": "fresh", "match": ["fresh"], "widgets": []}),
            headers={"Content-Type": "application/json; charset=utf-8"},
        ) as r:
            assert r.status == 200, await r.text()
    assert (decks_dir / "fresh.yaml").exists()


async def test_allowed_origin_may_connect_and_read() -> None:
    server = Server(
        decks_dir=DECKS_DIR, host="127.0.0.1", port=0,
        allowed_origins=["http://Dev.Example:5173/"],
    )
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        status, headers = await _get(ts.port, "/diag", {"Origin": "http://dev.example:5173"})
        assert status == 200
        assert headers["Access-Control-Allow-Origin"] == "http://dev.example:5173"
        assert "Origin" in headers.get("Vary", "")
        async with websockets.connect(
            f"ws://127.0.0.1:{ts.port}/ws", origin="http://dev.example:5173"
        ) as ws:
            assert json.loads(await asyncio.wait_for(ws.recv(), timeout=2))["type"] == "deck"
        assert (await _get(ts.port, "/diag", {"Origin": "http://dev.example:5174"}))[0] == 403
    finally:
        await ts.close()
        await server.scroll.close()


def test_parse_origin() -> None:
    assert parse_origin("https://Host.Example") == ("https", "host.example", 443)
    assert parse_origin("http://[::1]:8765") == ("http", "::1", 8765)
    assert parse_origin("null") is None
    assert parse_origin("ws://127.0.0.1:8865") is None
    assert parse_origin("http://host/path") is None


def test_same_origin_defaults_the_host_port_from_the_origin_scheme() -> None:
    assert is_same_origin(("https", "h.ts.net", 443), {"Host": "h.ts.net"})
    assert is_same_origin(("http", "::1", 8765), {"Host": "[::1]:8765"})
    assert not is_same_origin(("http", "h", 80), {"Host": "h:8765"})
    assert not is_same_origin(("http", "h", 80), {})


def test_bad_allowed_origin_is_rejected() -> None:
    with pytest.raises(ValueError, match="--allow-origin"):
        normalize_allowed_origins(["192.168.1.5:5173"])


def test_cli_allow_origin_is_repeatable_and_validated(capsys) -> None:
    from deckd.__main__ import parse_args

    args = parse_args(["--allow-origin", "http://a:1", "--allow-origin", "https://b"])
    assert args.allow_origin == ["http://a:1", "https://b"]
    with pytest.raises(SystemExit) as exc:
        parse_args(["--allow-origin", "nope"])
    assert exc.value.code == 2
    assert "--allow-origin" in capsys.readouterr().err
