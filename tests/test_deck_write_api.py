"""HTTP write API tests for ``PUT /decks/{id}`` (save) and ``POST /decks``
(create) — issue #99, mirroring the #94 PUT contract.

Black-box at the aiohttp boundary (seam S4): auth gate, structured sanitized
``400``s, ``404`` unknown id, ``409`` rename / collision, and the ``200``
canonical re-read echo. A final test exercises the ``watchfiles`` watcher so
an editor save round-trips into the live deck store.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import aiohttp
import pytest
from aiohttp.test_utils import TestServer

from conftest import make_test_server

PASSWORD = "s3cret"


def _default_yaml() -> str:
    return "match:\n  - default\nwidgets: []\n"


def _firefox_yaml() -> str:
    # The leading comment exercises comment preservation through a save.
    return (
        "# firefox deck — browser nav\n"
        "match:\n  - firefox\n"
        "widgets:\n"
        "  - id: back\n    kind: button\n    label: Back\n"
        "    action:\n      shell: echo back\n"
    )


def _firefox_snapshot(label: str = "Back") -> dict:
    return {
        "match": ["firefox"],
        "widgets": [
            {
                "id": "back",
                "kind": "button",
                "label": label,
                "action": {"shell": "echo back"},
            }
        ],
    }


async def _serve(tmp_path: Path, *, password: str | None = None):
    (tmp_path / "default.yaml").write_text(_default_yaml())
    (tmp_path / "firefox.yaml").write_text(_firefox_yaml())
    server, _scroll, _key, _dbus = make_test_server(
        decks_dir=tmp_path, password=password
    )
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    return server, ts


# ---------------------------------------------------------------------------
# PUT /decks/{id} — save
# ---------------------------------------------------------------------------


async def test_put_save_canonical_re_read(tmp_path: Path) -> None:
    server, ts = await _serve(tmp_path)
    port = ts.port
    try:
        async with aiohttp.ClientSession() as http:
            async with http.put(
                f"http://127.0.0.1:{port}/decks/firefox",
                json=_firefox_snapshot(label="Backward"),
            ) as r:
                assert r.status == 200
                body = await r.json()
        assert body["ok"] is True
        assert body["deck"]["id"] == "firefox"
        assert body["deck"]["match"] == ["firefox"]
        assert body["deck"]["widgets"][0]["label"] == "Backward"

        # Comment preserved through the reconcile-and-write round-trip.
        text = (tmp_path / "firefox.yaml").read_text()
        assert "# firefox deck — browser nav" in text
        # The live store reloaded the edit (the watcher does this in
        # production; here we drive the same reload the watcher would).
        server.reload_decks()
        assert server.decks["firefox"].widgets[0].label == "Backward"
    finally:
        await ts.close()
        await server.scroll.close()


async def test_put_save_adds_and_removes_extra_match_patterns(tmp_path: Path) -> None:
    """The editor's pattern list: ``match[0]`` stays (it is the id), the
    rest is a full replace. An added ``title:`` pattern takes effect."""
    from deckd.decks import resolve_deck
    from deckd.platform import AppInfo

    server, ts = await _serve(tmp_path)
    url = f"http://127.0.0.1:{ts.port}/decks/firefox"
    try:
        async with aiohttp.ClientSession() as http:
            snap = {**_firefox_snapshot(), "match": ["firefox", "title:*Apple TV*"]}
            async with http.put(url, json=snap) as r:
                assert r.status == 200
                assert (await r.json())["deck"]["match"] == ["firefox", "title:*Apple TV*"]
            server.reload_decks()
            tab = AppInfo(app_id="chromium", wm_class="chromium", title="Watch Dark Matter - Apple\u00a0TV")
            assert resolve_deck(server.decks, tab).id == "firefox"

            async with http.put(url, json=_firefox_snapshot()) as r:
                assert r.status == 200
            server.reload_decks()
            assert server.decks["firefox"].match == ["firefox"]
    finally:
        await ts.close()
        await server.scroll.close()


async def test_put_save_404_unknown_id(tmp_path: Path) -> None:
    server, ts = await _serve(tmp_path)
    port = ts.port
    try:
        async with aiohttp.ClientSession() as http:
            async with http.put(
                f"http://127.0.0.1:{port}/decks/ghost",
                json={"match": ["ghost"], "widgets": []},
            ) as r:
                assert r.status == 404
                body = await r.json()
        assert body["ok"] is False
        assert "unknown" in body["error"]
    finally:
        await ts.close()
        await server.scroll.close()


async def test_put_save_changing_match0_keeps_the_deck_id(tmp_path: Path) -> None:
    """ADR-0015: the id is the file name, so a new first pattern is a plain
    edit (it used to be a 409 rename)."""
    server, ts = await _serve(tmp_path)
    port = ts.port
    try:
        async with aiohttp.ClientSession() as http:
            async with http.put(
                f"http://127.0.0.1:{port}/decks/firefox",
                json={"match": ["chrome"], "widgets": []},
            ) as r:
                assert r.status == 200
                assert (await r.json())["deck"]["id"] == "firefox"
        assert "- chrome" in (tmp_path / "firefox.yaml").read_text()
        assert (tmp_path / "chrome.yaml").exists() is False
    finally:
        await ts.close()
        await server.scroll.close()


async def test_put_save_400_sanitized_validation_errors(tmp_path: Path) -> None:
    server, ts = await _serve(tmp_path)
    port = ts.port
    try:
        async with aiohttp.ClientSession() as http:
            async with http.put(
                f"http://127.0.0.1:{port}/decks/firefox",
                json={
                    "match": ["firefox"],
                    "widgets": [
                        {"id": "w", "kind": "button"},
                        {"id": "w", "kind": "button"},
                    ],
                },
            ) as r:
                assert r.status == 400
                body = await r.json()
        assert body["ok"] is False
        assert body["error"] == "validation failed"
        assert isinstance(body["details"], list)
        assert body["details"]
        # Sanitization: only loc/msg/type, never the offending payload.
        detail = body["details"][0]
        assert set(detail.keys()) == {"loc", "msg", "type"}
        assert "duplicate widget id" in detail["msg"]
    finally:
        await ts.close()
        await server.scroll.close()


async def test_put_save_400_rejects_unknown_field_sanitized(tmp_path: Path) -> None:
    server, ts = await _serve(tmp_path)
    port = ts.port
    try:
        async with aiohttp.ClientSession() as http:
            async with http.put(
                f"http://127.0.0.1:{port}/decks/firefox",
                json={"match": ["firefox"], "widgets": [], "bogus": 1},
            ) as r:
                assert r.status == 400
                body = await r.json()
        assert body["ok"] is False
        assert body["error"] == "validation failed"
        detail = body["details"][0]
        assert set(detail.keys()) == {"loc", "msg", "type"}
    finally:
        await ts.close()
        await server.scroll.close()


async def test_put_save_401_when_auth_configured(tmp_path: Path) -> None:
    server, ts = await _serve(tmp_path, password=PASSWORD)
    port = ts.port
    try:
        async with aiohttp.ClientSession() as http:
            async with http.put(
                f"http://127.0.0.1:{port}/decks/firefox",
                json=_firefox_snapshot(),
            ) as r:
                assert r.status == 401
    finally:
        await ts.close()
        await server.scroll.close()


async def test_put_save_200_with_auth_header(tmp_path: Path) -> None:
    server, ts = await _serve(tmp_path, password=PASSWORD)
    port = ts.port
    try:
        async with aiohttp.ClientSession() as http:
            async with http.put(
                f"http://127.0.0.1:{port}/decks/firefox",
                json=_firefox_snapshot(),
                headers={"X-Deckd-Password": PASSWORD},
            ) as r:
                assert r.status == 200
                body = await r.json()
        assert body["ok"] is True
    finally:
        await ts.close()
        await server.scroll.close()


# ---------------------------------------------------------------------------
# POST /decks — create
# ---------------------------------------------------------------------------


def _slack_snapshot(label: str = "Snooze") -> dict:
    return {
        "match": ["Slack"],
        "widgets": [
            {"id": "snooze", "kind": "button", "label": label, "action": {"shell": "echo snooze"}}
        ],
    }


async def test_post_create_writes_new_file_canonical(tmp_path: Path) -> None:
    server, ts = await _serve(tmp_path)
    port = ts.port
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                f"http://127.0.0.1:{port}/decks", json=_slack_snapshot()
            ) as r:
                assert r.status == 200
                body = await r.json()
        assert body["ok"] is True
        # Filename derived from slugified match[0] (Slack -> slack.yaml);
        # the id is the file name (ADR-0015).
        assert body["deck"]["id"] == "slack"
        assert body["deck"]["match"] == ["Slack"]
        on_disk = (tmp_path / "slack.yaml").read_text()
        assert "match:" in on_disk
        assert "- Slack" in on_disk
        # No stored id key — it's derived from match[0] on re-read.
        assert "\nid:" not in on_disk
    finally:
        await ts.close()
        await server.scroll.close()


async def test_post_create_409_on_existing_id(tmp_path: Path) -> None:
    server, ts = await _serve(tmp_path)
    port = ts.port
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                f"http://127.0.0.1:{port}/decks",
                json=_firefox_snapshot(),
            ) as r:
                assert r.status == 409
                body = await r.json()
        assert body["ok"] is False
        assert "already exists" in body["error"]
        # Rejected create must not write or clobber a file.
        assert (tmp_path / "firefox.yaml").read_text() == _firefox_yaml()
    finally:
        await ts.close()
        await server.scroll.close()


async def test_post_create_409_on_slug_collision_different_case(tmp_path: Path) -> None:
    # Existing id `Slack` (from a prior create) and a new `slack` slugify to the
    # same filename — the file-existence check catches it even though the ids
    # differ.
    server, ts = await _serve(tmp_path)
    port = ts.port
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                f"http://127.0.0.1:{port}/decks", json=_slack_snapshot()
            ) as r:
                assert r.status == 200  # first create ok
            async with http.post(
                f"http://127.0.0.1:{port}/decks",
                json={
                    "match": ["slack"],
                    "widgets": [],
                },
            ) as r:
                assert r.status == 409
    finally:
        await ts.close()
        await server.scroll.close()


async def test_post_create_400_empty_match(tmp_path: Path) -> None:
    server, ts = await _serve(tmp_path)
    port = ts.port
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                f"http://127.0.0.1:{port}/decks",
                json={"match": [], "widgets": []},
            ) as r:
                assert r.status == 400
                body = await r.json()
        # Mirrors PUT's sanitized structured 400 (issue #88): a derivation
        # failure rides the same {ok, error, details} envelope.
        assert body["ok"] is False
        assert body["error"] == "validation failed"
        assert set(body["details"][0].keys()) == {"loc", "msg", "type"}
        assert body["details"][0]["loc"] == ["match"]
        assert "match" in body["details"][0]["msg"]
    finally:
        await ts.close()
        await server.scroll.close()


async def test_post_create_400_unslugifiable_match_token(tmp_path: Path) -> None:
    server, ts = await _serve(tmp_path)
    port = ts.port
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                f"http://127.0.0.1:{port}/decks",
                json={"match": ["***"], "widgets": []},
            ) as r:
                assert r.status == 400
                body = await r.json()
        assert body["error"] == "validation failed"
        detail = body["details"][0]
        assert set(detail.keys()) == {"loc", "msg", "type"}
        assert detail["loc"] == ["match", 0]
    finally:
        await ts.close()
        await server.scroll.close()


async def test_post_create_400_sanitized_validation_errors(tmp_path: Path) -> None:
    server, ts = await _serve(tmp_path)
    port = ts.port
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                f"http://127.0.0.1:{port}/decks",
                json={"match": ["slack"], "bogus": 1},
            ) as r:
                assert r.status == 400
                body = await r.json()
        assert body["error"] == "validation failed"
        assert set(body["details"][0].keys()) == {"loc", "msg", "type"}
    finally:
        await ts.close()
        await server.scroll.close()


async def test_post_create_401_when_auth_configured(tmp_path: Path) -> None:
    server, ts = await _serve(tmp_path, password=PASSWORD)
    port = ts.port
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                f"http://127.0.0.1:{port}/decks", json=_slack_snapshot()
            ) as r:
                assert r.status == 401
        # Auth'd create still succeeds with the header.
        async with aiohttp.ClientSession() as http:
            async with http.post(
                f"http://127.0.0.1:{port}/decks",
                json=_slack_snapshot(),
                headers={"X-Deckd-Password": PASSWORD},
            ) as r:
                assert r.status == 200
    finally:
        await ts.close()
        await server.scroll.close()


async def test_post_create_reloads_via_watchfiles(tmp_path: Path) -> None:
    """A save round-trips through the watchfiles watcher into the live store."""
    server, ts = await _serve(tmp_path)
    port = ts.port
    server.start_decks_watcher()
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                f"http://127.0.0.1:{port}/decks", json=_slack_snapshot()
            ) as r:
                assert r.status == 200
        # The watcher reloads asynchronously; poll for at most a couple seconds.
        for _ in range(40):
            if "slack" in server.decks:
                break
            await asyncio.sleep(0.05)
        assert "slack" in server.decks
        assert server.decks["slack"].widgets[0].label == "Snooze"
    finally:
        await server.stop()
        await ts.close()
        await server.scroll.close()