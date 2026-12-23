"""The daemon serving the built client (``--client-dist``).

The client routes by URL path, so reloading ``/trackpad`` must get
``index.html`` back; real files and the daemon's own endpoints must not.
"""
from __future__ import annotations

from pathlib import Path
from typing import AsyncIterator

import aiohttp
import pytest
from aiohttp.test_utils import TestServer

from conftest import DECKS_DIR, make_test_server

from deckd.__main__ import serve_client

INDEX = "<!doctype html><title>deckd-client</title>"


@pytest.fixture
async def base_url(tmp_path: Path) -> AsyncIterator[str]:
    dist = tmp_path / "web"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(INDEX)
    (dist / "assets" / "app.js").write_text("console.log('app')")
    (dist / "manifest.webmanifest").write_text("{}")
    (tmp_path / "secret.txt").write_text("outside the dist")

    server, *_ = make_test_server(decks_dir=DECKS_DIR)
    serve_client(server.app, dist)
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        yield f"http://127.0.0.1:{ts.port}"
    finally:
        await ts.close()
        await server.scroll.close()


async def _get(url: str) -> tuple[int, str, str]:
    async with aiohttp.ClientSession() as http:
        async with http.get(url) as r:
            return r.status, r.content_type, await r.text()


@pytest.mark.parametrize("path", ["/", "/trackpad", "/editor", "/now-playing", "/help"])
async def test_client_views_serve_index(base_url: str, path: str) -> None:
    assert await _get(base_url + path) == (200, "text/html", INDEX)


async def test_built_files_are_served_as_themselves(base_url: str) -> None:
    status, ctype, body = await _get(base_url + "/assets/app.js")
    assert status == 200
    assert "javascript" in ctype
    assert body == "console.log('app')"
    status, _ctype, body = await _get(base_url + "/manifest.webmanifest")
    assert (status, body) == (200, "{}")


async def test_missing_asset_is_404_not_index(base_url: str) -> None:
    status, _ctype, _body = await _get(base_url + "/assets/gone.js")
    assert status == 404


async def test_daemon_endpoints_win_over_the_client(base_url: str) -> None:
    status, ctype, _body = await _get(base_url + "/health")
    assert (status, ctype) == (200, "application/json")


async def test_paths_cannot_escape_the_dist(base_url: str) -> None:
    status, _ctype, body = await _get(base_url + "/%2e%2e/secret.txt")
    assert status == 404
    assert "outside" not in body
