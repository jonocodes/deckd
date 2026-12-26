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

from deckd.__main__ import client_build_id, serve_client
from deckd.protocol import CLIENT_BUILD_META

INDEX = "<!doctype html><html><head><title>deckd-client</title></head><body></body></html>"


@pytest.fixture
async def base_url(tmp_path: Path) -> AsyncIterator[str]:
    dist = tmp_path / "web"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(INDEX)
    (dist / "assets" / "app.js").write_text("console.log('app')")
    (dist / "manifest.webmanifest").write_text("{}")
    (tmp_path / "secret.txt").write_text("outside the dist")

    server, *_ = make_test_server(decks_dir=DECKS_DIR)
    serve_client(server, dist)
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


async def _cache_control(url: str) -> str | None:
    async with aiohttp.ClientSession() as http:
        async with http.get(url) as r:
            return r.headers.get("Cache-Control")


async def _health(url: str) -> dict:
    async with aiohttp.ClientSession() as http:
        async with http.get(url + "/health") as r:
            return await r.json()


@pytest.mark.parametrize(
    "path", ["/", "/index.html", "/trackpad", "/editor", "/now-playing", "/help"]
)
async def test_client_views_serve_index(base_url: str, path: str) -> None:
    status, ctype, body = await _get(base_url + path)
    assert (status, ctype) == (200, "text/html")
    assert "<title>deckd-client</title>" in body


@pytest.mark.parametrize("path", ["/", "/index.html", "/trackpad"])
async def test_shell_is_never_stored(base_url: str, path: str) -> None:
    assert await _cache_control(base_url + path) == "no-store"


async def test_hashed_assets_are_immutable(base_url: str) -> None:
    assert await _cache_control(base_url + "/assets/app.js") == (
        "public, max-age=31536000, immutable"
    )


async def test_other_files_revalidate(base_url: str) -> None:
    assert await _cache_control(base_url + "/manifest.webmanifest") == "no-cache"


async def test_shell_carries_the_build_health_reports(base_url: str) -> None:
    build = (await _health(base_url))["client_build"]
    assert isinstance(build, str) and build
    _status, _ctype, body = await _get(base_url + "/trackpad")
    assert f'<meta name="{CLIENT_BUILD_META}" content="{build}">' in body


async def test_health_reports_no_build_without_a_dist() -> None:
    server, *_ = make_test_server(decks_dir=DECKS_DIR)
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        assert (await _health(f"http://127.0.0.1:{ts.port}"))["client_build"] is None
    finally:
        await ts.close()
        await server.scroll.close()


def _dist(root: Path) -> Path:
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text(INDEX)
    (root / "assets" / "app-abc.js").write_text("a")
    (root / "manifest.json").write_text("{}")
    return root


@pytest.mark.parametrize(
    "change",
    [
        lambda d: (d / "assets" / "app-abc.js").write_text("b"),
        lambda d: (d / "manifest.json").write_text('{"name": "x"}'),
        lambda d: (d / "index.html").write_text(INDEX + " "),
        lambda d: (d / "assets" / "new.css").write_text(""),
        lambda d: (d / "assets" / "app-abc.js").rename(d / "assets" / "app-def.js"),
        lambda d: (d / "manifest.json").unlink(),
    ],
)
def test_client_build_changes_when_any_dist_file_changes(tmp_path: Path, change) -> None:
    dist = _dist(tmp_path / "web")
    before = client_build_id(dist)
    change(dist)
    assert client_build_id(dist) != before


def test_client_build_is_stable_for_the_same_files(tmp_path: Path) -> None:
    assert client_build_id(_dist(tmp_path / "a")) == client_build_id(_dist(tmp_path / "b"))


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
