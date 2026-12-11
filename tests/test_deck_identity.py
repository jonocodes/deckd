"""A deck's id is its file name, not ``match[0]`` (ADR-0015, issue #220)."""

from __future__ import annotations

import logging
from pathlib import Path

import aiohttp
import pytest
from aiohttp.test_utils import TestServer

from conftest import make_test_server
from deckd.decks import load_decks, resolve_deck
from deckd.platform import AppInfo

REPO_DECKS = Path(__file__).resolve().parent.parent / "decks"
PASSWORD = "s3cret"


def _write(d: Path, name: str, text: str) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    p.write_text(text)
    return p


DEFAULT = "match:\n  - default\nwidgets: []\n"
FIREFOX = "# browser deck\nmatch:\n  - firefox\n  - Firefox\nwidgets: []\n"


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------


def test_every_shipped_deck_id_is_its_file_name() -> None:
    store = load_decks(REPO_DECKS)
    for deck in store.decks:
        assert store.source_path(deck.id).stem == deck.id


def test_a_site_deck_resolves_to_its_file_name() -> None:
    store = load_decks(REPO_DECKS)
    tab = AppInfo(app_id="firefox", wm_class="firefox", title="Some Video - YouTube — Mozilla Firefox")
    assert resolve_deck(store, tab).id == "youtube"


def test_old_match_ids_and_display_names_still_resolve() -> None:
    store = load_decks(REPO_DECKS)
    assert store.resolve_id("title:*- YouTube*") == "youtube"
    assert store.resolve_id("YouTube") == "youtube"
    assert store.resolve_id("com.gexperts.Tilix") == "tilix"
    assert store.resolve_id("youtube") == "youtube"


def test_two_decks_may_share_a_first_pattern(tmp_path: Path) -> None:
    _write(tmp_path, "default.yaml", DEFAULT)
    _write(tmp_path, "firefox-home.yaml", FIREFOX)
    _write(tmp_path, "firefox-work.yaml", FIREFOX)
    store = load_decks(tmp_path)
    assert {"firefox-home", "firefox-work"} <= {d.id for d in store.decks}
    # First by file name wins, as for overlapping site decks.
    assert resolve_deck(store, AppInfo(app_id="firefox", wm_class="firefox", title="x")).id == "firefox-home"


def test_a_deck_with_no_patterns_loads_and_is_addressable(tmp_path: Path) -> None:
    _write(tmp_path, "default.yaml", DEFAULT)
    _write(tmp_path, "scratch.yaml", "match: []\nwidgets: []\n")
    store = load_decks(tmp_path)
    assert "scratch" in store
    assert store.resolve_id("scratch") == "scratch"


def test_overlay_shadows_the_base_deck_with_the_same_file_name(tmp_path: Path) -> None:
    base, overlay = tmp_path / "decks", tmp_path / "decks.macos"
    _write(base, "default.yaml", DEFAULT)
    _write(base, "firefox.yaml", FIREFOX)
    _write(overlay, "firefox.yaml", "match:\n  - org.mozilla.firefox\nwidgets: []\n")
    store = load_decks(base, overlay)
    assert [d.match for d in store.decks if d.id == "firefox"] == [["org.mozilla.firefox"]]
    assert store.source_path("firefox") == overlay / "firefox.yaml"


def test_yaml_and_yml_with_the_same_name_collide(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    _write(tmp_path, "default.yaml", DEFAULT)
    _write(tmp_path, "app.yaml", "match:\n  - one\nwidgets: []\n")
    _write(tmp_path, "app.yml", "match:\n  - two\nwidgets: []\n")
    with caplog.at_level(logging.WARNING, logger="deckd"):
        store = load_decks(tmp_path)
    assert [d.match for d in store.decks if d.id == "app"] == [["one"]]
    assert "app.yml" in caplog.text


def test_the_default_deck_is_found_by_its_file_name(tmp_path: Path) -> None:
    # Its patterns are editable now; "default" may not be among them.
    _write(tmp_path, "default.yaml", "match: []\nwidgets: []\n")
    assert load_decks(tmp_path).default().id == "default"


# ---------------------------------------------------------------------------
# Write API
# ---------------------------------------------------------------------------


async def _serve(tmp_path: Path, *, password: str | None = None):
    _write(tmp_path, "default.yaml", DEFAULT)
    _write(tmp_path, "firefox.yaml", FIREFOX)
    server, _s, _k, _d = make_test_server(decks_dir=tmp_path, password=password)
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    return server, ts, f"http://127.0.0.1:{ts.port}"


async def _close(server, ts) -> None:
    await ts.close()
    await server.scroll.close()


async def test_put_may_change_or_drop_the_first_pattern(tmp_path: Path) -> None:
    server, ts, base = await _serve(tmp_path)
    try:
        async with aiohttp.ClientSession() as http:
            async with http.put(f"{base}/decks/firefox", json={"match": ["org.mozilla.firefox"], "widgets": []}) as r:
                assert r.status == 200
                body = await r.json()
            assert body["deck"]["id"] == "firefox"
            assert body["deck"]["match"] == ["org.mozilla.firefox"]
            async with http.put(f"{base}/decks/firefox", json={"match": [], "widgets": []}) as r:
                assert r.status == 200
        assert "# browser deck" in (tmp_path / "firefox.yaml").read_text()
    finally:
        await _close(server, ts)


@pytest.mark.parametrize(
    ("body", "stem"),
    [
        ({"match": ["title:*Apple TV*"], "display_name": "Apple TV"}, "apple-tv"),
        ({"match": ["org.example.App"]}, "org.example.app"),
        ({"match": ["title:*Apple TV*"], "display_name": "Apple TV", "id": "my-tv"}, "my-tv"),
    ],
)
async def test_post_names_the_file_from_id_display_name_or_first_pattern(
    tmp_path: Path, body: dict, stem: str
) -> None:
    server, ts, base = await _serve(tmp_path)
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(f"{base}/decks", json={**body, "widgets": []}) as r:
                assert r.status == 200, await r.text()
                assert (await r.json())["deck"]["id"] == stem
        assert (tmp_path / f"{stem}.yaml").exists()
        # The id is never written into the file.
        assert "id:" not in (tmp_path / f"{stem}.yaml").read_text().split("widgets")[0]
    finally:
        await _close(server, ts)


async def test_post_refuses_a_taken_name_and_a_nameless_deck(tmp_path: Path) -> None:
    server, ts, base = await _serve(tmp_path)
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(f"{base}/decks", json={"match": ["x"], "display_name": "Firefox", "widgets": []}) as r:
                assert r.status == 409
            async with http.post(f"{base}/decks", json={"match": [], "widgets": []}) as r:
                assert r.status == 400
    finally:
        await _close(server, ts)


async def test_rename_moves_the_file_and_keeps_the_deck_live(tmp_path: Path) -> None:
    server, ts, base = await _serve(tmp_path)
    server._current_app_id = "firefox"
    server._current_deck = server.decks["firefox"]
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(f"{base}/decks/firefox/rename", json={"id": "browser"}) as r:
                assert r.status == 200, await r.text()
                body = await r.json()
            assert body["deck"]["id"] == "browser"
            assert not (tmp_path / "firefox.yaml").exists()
            assert "# browser deck" in (tmp_path / "browser.yaml").read_text()
            assert "browser" in server.decks and "firefox" not in server.decks
            assert server._current_app_id == "browser"
            async with http.put(f"{base}/decks/firefox", json={"match": ["firefox"], "widgets": []}) as r:
                assert r.status == 404
    finally:
        await _close(server, ts)


async def test_rename_refusals(tmp_path: Path) -> None:
    server, ts, base = await _serve(tmp_path, password=PASSWORD)
    auth = {"X-Deckd-Password": PASSWORD}
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(f"{base}/decks/firefox/rename", json={"id": "browser"}) as r:
                assert r.status == 401
            async with http.post(f"{base}/decks/firefox/rename", json={"id": "default"}, headers=auth) as r:
                assert r.status == 409
            async with http.post(f"{base}/decks/nope/rename", json={"id": "x"}, headers=auth) as r:
                assert r.status == 404
            for bad in ("Has Spaces", "", "../x", 5):
                async with http.post(f"{base}/decks/firefox/rename", json={"id": bad}, headers=auth) as r:
                    assert r.status == 400, bad
            # The default deck is the fallback; it keeps its name.
            async with http.post(f"{base}/decks/default/rename", json={"id": "home"}, headers=auth) as r:
                assert r.status == 409
        assert (tmp_path / "firefox.yaml").exists()
    finally:
        await _close(server, ts)


async def test_set_deck_accepts_an_old_match_id(tmp_path: Path) -> None:
    server, ts, base = await _serve(tmp_path)
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(f"{base}/deck/Firefox") as r:
                assert r.status == 200
                assert (await r.json())["app"] == "firefox"
    finally:
        await _close(server, ts)
