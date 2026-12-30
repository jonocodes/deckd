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

        text = (tmp_path / "firefox.yaml").read_text()
        assert "# firefox deck — browser nav" in text
        # Stands in for the watcher.
        server.reload_decks()
        assert server.decks["firefox"].widgets[0].label == "Backward"
    finally:
        await ts.close()
        await server.scroll.close()


async def test_put_save_adds_and_removes_extra_match_patterns(tmp_path: Path) -> None:
    """``match[0]`` is the id and stays; the rest is a full replace."""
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
    """ADR-0016: the id is the file name, so a new first pattern is a plain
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
        # Never echo the offending payload.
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
        assert body["deck"]["id"] == "slack"
        assert body["deck"]["match"] == ["Slack"]
        on_disk = (tmp_path / "slack.yaml").read_text()
        assert "match:" in on_disk
        assert "- Slack" in on_disk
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
        assert (tmp_path / "firefox.yaml").read_text() == _firefox_yaml()
    finally:
        await ts.close()
        await server.scroll.close()


async def test_post_create_409_on_slug_collision_different_case(tmp_path: Path) -> None:
    # The ids differ but slugify to the same filename.
    server, ts = await _serve(tmp_path)
    port = ts.port
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                f"http://127.0.0.1:{port}/decks", json=_slack_snapshot()
            ) as r:
                assert r.status == 200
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
    server, ts = await _serve(tmp_path)
    port = ts.port
    server.start_decks_watcher()
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                f"http://127.0.0.1:{port}/decks", json=_slack_snapshot()
            ) as r:
                assert r.status == 200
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

async def test_editor_round_trip_keeps_the_raise_key(tmp_path: Path) -> None:
    server, ts = await _serve(tmp_path)
    (tmp_path / "firefox.yaml").write_text(
        "match:\n  - firefox\n"
        "widgets:\n"
        "  - id: go\n    kind: button\n    label: Go\n"
        "    action:\n      raise: firefox\n"
    )
    server.reload_decks()
    try:
        async with aiohttp.ClientSession() as http:
            async with http.get(f"http://127.0.0.1:{ts.port}/decks") as r:
                snapshot = await r.json()
            deck = next(d for d in snapshot["decks"] if d["id"] == "firefox")
            assert deck["widgets"][0]["action"] == {"raise": "firefox"}
            # What the editor sends back: the snapshot widget minus its summary fields.
            widgets = [
                {k: v for k, v in w.items() if k not in ("has_action", "kind_specific")}
                for w in deck["widgets"]
            ]
            async with http.put(
                f"http://127.0.0.1:{ts.port}/decks/firefox",
                json={"match": deck["match"], "widgets": widgets},
            ) as r:
                assert r.status == 200, await r.text()
        text = (tmp_path / "firefox.yaml").read_text()
        assert "raise: firefox" in text
        assert "raise_" not in text
    finally:
        await ts.close()


async def test_saving_repairs_a_raise_key_an_older_client_wrote(tmp_path: Path) -> None:
    server, ts = await _serve(tmp_path)
    (tmp_path / "firefox.yaml").write_text(
        "match:\n  - firefox\n"
        "widgets:\n"
        "  - id: go\n    kind: button\n    label: Go\n"
        "    action:\n      raise_: firefox\n"
    )
    server.reload_decks()
    try:
        async with aiohttp.ClientSession() as http:
            async with http.put(
                f"http://127.0.0.1:{ts.port}/decks/firefox",
                json={
                    "match": ["firefox"],
                    "widgets": [
                        {"id": "go", "kind": "button", "label": "Go", "action": {"raise_": "firefox"}}
                    ],
                },
            ) as r:
                assert r.status == 200, await r.text()
        text = (tmp_path / "firefox.yaml").read_text()
        assert "raise: firefox" in text
        assert "raise_" not in text
    finally:
        await ts.close()


async def test_put_save_over_a_merge_key_reads_back_as_sent(tmp_path: Path) -> None:
    """The snapshot drops fields ``<<: *base`` supplies to ``b``; the save
    must not let the merge hand them back."""
    server, ts = await _serve(tmp_path)
    (tmp_path / "firefox.yaml").write_text(
        "match:\n  - firefox\n"
        "widgets:\n"
        "  - &base\n    id: a\n    kind: button\n    label: A\n"
        "  - <<: *base\n    id: b\n"
    )
    server.reload_decks()
    try:
        async with aiohttp.ClientSession() as http:
            async with http.put(
                f"http://127.0.0.1:{ts.port}/decks/firefox",
                json={
                    "match": ["firefox"],
                    "widgets": [
                        {"id": "a", "kind": "button", "label": "A"},
                        {"id": "b", "kind": "blank"},
                    ],
                },
            ) as r:
                assert r.status == 200, await r.text()
                body = await r.json()
        assert body["deck"]["widgets"][1]["kind"] == "blank"
        assert body["deck"]["widgets"][1]["label"] is None
        assert "  - &base\n    id: a\n" in (tmp_path / "firefox.yaml").read_text()
    finally:
        await ts.close()
        await server.scroll.close()


async def test_put_save_400_when_the_written_file_would_not_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Saves are validated as written, so a write that wouldn't load comes
    back as the same 400 a bad snapshot gets."""
    from pydantic import ValidationError

    import deckd.server
    from deckd.decks import Deck, DeckLoadError

    def refuse(path: Path, snapshot: dict) -> Deck:
        try:
            Deck.model_validate({"widgets": [{"id": "b", "kind": "blank", "label": "B"}]})
        except ValidationError as exc:
            raise DeckLoadError(str(exc)) from exc
        raise AssertionError("expected a validation error")

    monkeypatch.setattr(deckd.server, "reconcile_and_write_deck", refuse)
    server, ts = await _serve(tmp_path)
    try:
        async with aiohttp.ClientSession() as http:
            async with http.put(
                f"http://127.0.0.1:{ts.port}/decks/firefox", json=_firefox_snapshot()
            ) as r:
                assert r.status == 400, await r.text()
                body = await r.json()
        assert body["ok"] is False
        assert body["error"] == "validation failed"
        detail = body["details"][0]
        assert set(detail.keys()) == {"loc", "msg", "type"}
        assert detail["loc"][:2] == ["widgets", 0]
        assert "blank widgets take only 'size'" in detail["msg"]
        assert (tmp_path / "firefox.yaml").read_text() == _firefox_yaml()
    finally:
        await ts.close()
        await server.scroll.close()


async def test_editor_icon_change_on_a_shipped_deck_touches_only_that_icon(
    tmp_path: Path,
) -> None:
    server, ts = await _serve(tmp_path)
    shipped = (Path(__file__).parent.parent / "decks" / "firefox.yaml").read_text()
    path = tmp_path / "firefox.yaml"
    path.write_text(shipped)
    path.chmod(0o644)
    server.reload_decks()
    try:
        async with aiohttp.ClientSession() as http:
            async with http.get(f"http://127.0.0.1:{ts.port}/decks") as r:
                listing = await r.json()
            deck = next(d for d in listing["decks"] if d["id"] == "firefox")
            widgets = [
                {k: v for k, v in w.items() if k not in ("has_action", "kind_specific")}
                for w in deck["widgets"]
            ]
            back = next(w for w in widgets if w["id"] == "back")
            back["icon"] = {"source": "lucide", "name": "chevron-left"}
            # The body Editor.tsx's handleSave PUTs.
            body = {
                "match": deck["match"],
                "widgets": widgets,
                "overflow": deck["overflow"],
                "display_name": deck["display_name"],
                "theme": deck["theme"],
                "icon": deck["icon"],
                "jogstrip": deck["jogstrip"],
            }
            async with http.put(f"http://127.0.0.1:{ts.port}/decks/firefox", json=body) as r:
                assert r.status == 200, await r.text()
        assert path.read_text() == shipped.replace(
            "      name: arrow-left\n", "      name: chevron-left\n", 1
        )
        assert path.stat().st_mode & 0o777 == 0o644
    finally:
        await ts.close()
