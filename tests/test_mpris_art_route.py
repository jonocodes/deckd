"""The proxy serves only the URL the backend cached for the row, never one the
client supplies."""
from __future__ import annotations

import base64
import sys
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).parent.parent / "daemon"))

from deckd.input import ScrollController
from deckd.decks import Deck, Widget
from deckd.mpris import FakeMprisBackend
from deckd.server import Server

from conftest import FakeScrollSink, DECKS_DIR


@dataclass
class _MprisArtFixture:
    client: TestClient
    backend: FakeMprisBackend
    resolver: dict[str, tuple[str, bytes]]


def _nowplaying_deck() -> Deck:
    return Deck(
        id="mpris",
        widgets=[Widget(id="browser", kind="nowplaying", size=[4, 2])],
    )


class _FakeMprisWithArt(FakeMprisBackend):
    def __init__(self) -> None:
        super().__init__()
        self._row_ids_override: list[str] | None = None

    def set_row_art(self, row_id: str, url: str) -> None:
        self.art_urls[row_id] = url

    def row_ids(self) -> list[str]:
        if self._row_ids_override is not None:
            return list(self._row_ids_override)
        return list(self.states)


@pytest_asyncio.fixture
async def mpris_art_client() -> AsyncIterator[_MprisArtFixture]:
    backend = _FakeMprisWithArt()
    # A dict-backed resolver so the suite never reads a real file or socket.
    resolver_table: dict[str, tuple[str, bytes]] = {}

    async def _resolver(url: str | None) -> tuple[str, bytes] | None:
        if url is None:
            return None
        return resolver_table.get(url)

    server = Server(
        decks_dir=DECKS_DIR,
        host="127.0.0.1",
        port=0,
        scroll=ScrollController(FakeScrollSink()),
        mpris_backend=backend,
        mpris_art_resolver=_resolver,
    )
    deck = _nowplaying_deck()
    server.focus.override(deck.id, deck)
    client = TestClient(TestServer(server.app))
    await client.start_server()
    try:
        yield _MprisArtFixture(
            client=client, backend=backend, resolver=resolver_table
        )
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_mpris_art_route_streams_file_url_bytes(
    mpris_art_client: _MprisArtFixture,
) -> None:
    mpris_art_client.backend.set_row_art(
        "vlc", "file:///tmp/some-fake-path.png"
    )
    mpris_art_client.resolver["file:///tmp/some-fake-path.png"] = (
        "image/png",
        b"PNGDATA",
    )
    resp = await mpris_art_client.client.get("/mpris/vlc/art?token=abc")
    assert resp.status == 200
    assert resp.headers["Content-Type"] == "image/png"
    assert "immutable" in resp.headers.get("Cache-Control", "")
    assert await resp.read() == b"PNGDATA"


@pytest.mark.asyncio
async def test_mpris_art_route_streams_http_url_bytes(
    mpris_art_client: _MprisArtFixture,
) -> None:
    mpris_art_client.backend.set_row_art(
        "spotify", "https://example.com/cover.jpg"
    )
    mpris_art_client.resolver["https://example.com/cover.jpg"] = (
        "image/jpeg",
        b"JPEGBYTES",
    )
    resp = await mpris_art_client.client.get("/mpris/spotify/art?token=def")
    assert resp.status == 200
    assert resp.headers["Content-Type"] == "image/jpeg"
    assert "immutable" in resp.headers.get("Cache-Control", "")
    assert await resp.read() == b"JPEGBYTES"


@pytest.mark.asyncio
async def test_mpris_art_route_streams_data_url_bytes(
    mpris_art_client: _MprisArtFixture,
) -> None:
    payload = base64.b64encode(b"INLINEPNG").decode()
    mpris_art_client.backend.set_row_art(
        "firefox", f"data:image/png;base64,{payload}"
    )
    mpris_art_client.resolver[f"data:image/png;base64,{payload}"] = (
        "image/png",
        b"INLINEPNG",
    )
    resp = await mpris_art_client.client.get("/mpris/firefox/art?token=ghi")
    assert resp.status == 200
    assert resp.headers["Content-Type"] == "image/png"
    assert await resp.read() == b"INLINEPNG"


@pytest.mark.asyncio
async def test_mpris_art_route_404_for_unknown_row(
    mpris_art_client: _MprisArtFixture,
) -> None:
    resp = await mpris_art_client.client.get("/mpris/nope/art?token=anything")
    assert resp.status == 404


@pytest.mark.asyncio
async def test_mpris_art_route_404_for_row_with_no_art(
    mpris_art_client: _MprisArtFixture,
) -> None:
    mpris_art_client.backend._row_ids_override = ["vlc"]
    resp = await mpris_art_client.client.get("/mpris/vlc/art")
    assert resp.status == 404


@pytest.mark.asyncio
async def test_mpris_art_route_does_not_serve_client_supplied_url(
    mpris_art_client: _MprisArtFixture,
) -> None:
    # vlc is known but has no artUrl, so serving the query's URL would be the bug.
    mpris_art_client.backend._row_ids_override = ["vlc"]
    resp = await mpris_art_client.client.get(
        "/mpris/vlc/art?file=file:///etc/passwd"
    )
    assert resp.status == 404


@pytest.mark.asyncio
async def test_mpris_art_route_prefers_art_url_over_the_fallback(
    mpris_art_client: _MprisArtFixture,
) -> None:
    hd = "https://i.ytimg.com/vi/aqz-KE-bpKQ/maxresdefault.jpg"
    own = "file:///home/u/.config/mozilla/firefox/firefox-mpris/20_0.png"
    mpris_art_client.backend.set_row_art("firefox", hd)
    mpris_art_client.backend.art_fallback_urls["firefox"] = own
    mpris_art_client.resolver[hd] = ("image/jpeg", b"HD")
    mpris_art_client.resolver[own] = ("image/png", b"SMALL")
    resp = await mpris_art_client.client.get("/mpris/firefox/art?token=hd")
    assert resp.status == 200
    assert await resp.read() == b"HD"


@pytest.mark.asyncio
async def test_mpris_art_route_falls_back_when_art_url_cannot_be_fetched(
    mpris_art_client: _MprisArtFixture,
) -> None:
    """An old video has no HD thumbnail: YouTube answers 404."""
    hd = "https://i.ytimg.com/vi/jNQXAC9IVRw/maxresdefault.jpg"
    own = "file:///home/u/.config/mozilla/firefox/firefox-mpris/20_0.png"
    mpris_art_client.backend.set_row_art("firefox", hd)
    mpris_art_client.backend.art_fallback_urls["firefox"] = own
    mpris_art_client.resolver[own] = ("image/png", b"SMALL")
    resp = await mpris_art_client.client.get("/mpris/firefox/art?token=old")
    assert resp.status == 200
    assert resp.headers["Content-Type"] == "image/png"
    assert await resp.read() == b"SMALL"
