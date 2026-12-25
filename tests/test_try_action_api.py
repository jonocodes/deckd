"""Editor "Try it" and key-name endpoints.

``GET /keys`` lists the key names the daemon understands, so the editor
can flag a typo before save instead of the daemon silently dropping it.
``POST /actions/try`` runs an unsaved action once against whatever has
desktop focus, so a deck author can check a key works without saving and
pressing the real button.
"""

from __future__ import annotations

from pathlib import Path

import aiohttp
from aiohttp.test_utils import TestServer

from conftest import make_test_server
from deckd.input import PermissionDenied, parse_key_combo, unknown_key_tokens

PASSWORD = "s3cret"
AUTH = {"X-Deckd-Password": PASSWORD}


async def _serve(tmp_path: Path, *, password: str | None = None):
    (tmp_path / "default.yaml").write_text("match:\n  - default\nwidgets: []\n")
    server, _scroll, keys, _dbus = make_test_server(decks_dir=tmp_path, password=password)
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    return server, ts, keys


async def _close(server, ts) -> None:
    await ts.close()
    await server.scroll.close()


def test_unknown_key_tokens() -> None:
    assert unknown_key_tokens("ctrl+shift+t") == []
    assert unknown_key_tokens("Space") == []
    assert unknown_key_tokens("primary+z") == []
    assert unknown_key_tokens("ctrl+mute") == ["mute"]
    assert unknown_key_tokens("hyper+volumeup") == ["hyper", "volumeup"]
    assert unknown_key_tokens("") == [""]


async def test_keys_lists_modifiers_and_keys(tmp_path: Path) -> None:
    server, ts, _ = await _serve(tmp_path)
    try:
        async with aiohttp.ClientSession() as http:
            async with http.get(f"http://127.0.0.1:{ts.port}/keys") as r:
                assert r.status == 200
                body = await r.json()
        assert body["ok"] is True
        assert {"primary", "ctrl", "shift", "alt", "super"} <= set(body["modifiers"])
        assert {"space", "left", "right", "f", "escape", "f11"} <= set(body["keys"])
        # Every listed name parses: the list and the parser can't drift.
        for name in body["keys"] + body["modifiers"]:
            assert unknown_key_tokens(name) == [], name
    finally:
        await _close(server, ts)


async def test_try_runs_a_key_action(tmp_path: Path) -> None:
    server, ts, keys = await _serve(tmp_path)
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                f"http://127.0.0.1:{ts.port}/actions/try", json={"action": {"key": "ctrl+t"}}
            ) as r:
                assert r.status == 200
                assert (await r.json())["ok"] is True
        assert keys.events == [{"type": "key", "keycodes": parse_key_combo("ctrl+t")}]
        recent = server.recent_actions.snapshot()[-1]
        assert (recent.widget_id, recent.primitive, recent.outcome) == ("editor:try", "key", "ok")
    finally:
        await _close(server, ts)


async def test_try_refuses_unknown_keys_and_sends_nothing(tmp_path: Path) -> None:
    server, ts, keys = await _serve(tmp_path)
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                f"http://127.0.0.1:{ts.port}/actions/try", json={"action": {"key": "ctrl+mute"}}
            ) as r:
                assert r.status == 400
                body = await r.json()
        assert body["ok"] is False
        assert body["unknown_keys"] == ["mute"]
        assert keys.events == []
    finally:
        await _close(server, ts)


async def test_try_rejects_an_invalid_action(tmp_path: Path) -> None:
    server, ts, keys = await _serve(tmp_path)
    try:
        async with aiohttp.ClientSession() as http:
            for payload in ({"action": {"bogus": 1}}, {"action": "space"}, ["x"], {}):
                async with http.post(f"http://127.0.0.1:{ts.port}/actions/try", json=payload) as r:
                    assert r.status == 400, payload
                    assert (await r.json())["ok"] is False
        assert keys.events == []
    finally:
        await _close(server, ts)


async def test_try_and_keys_need_the_password(tmp_path: Path) -> None:
    server, ts, keys = await _serve(tmp_path, password=PASSWORD)
    base = f"http://127.0.0.1:{ts.port}"
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(f"{base}/actions/try", json={"action": {"key": "space"}}) as r:
                assert r.status == 401
            async with http.get(f"{base}/keys") as r:
                assert r.status == 401
            assert keys.events == []
            async with http.post(
                f"{base}/actions/try", json={"action": {"key": "space"}}, headers=AUTH
            ) as r:
                assert r.status == 200
            async with http.get(f"{base}/keys", headers=AUTH) as r:
                assert r.status == 200
        assert len(keys.events) == 1
    finally:
        await _close(server, ts)


async def test_try_is_refused_while_the_session_is_locked(tmp_path: Path) -> None:
    server, ts, keys = await _serve(tmp_path)
    server._session_locked = True
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                f"http://127.0.0.1:{ts.port}/actions/try", json={"action": {"key": "space"}}
            ) as r:
                assert r.status == 423
                assert (await r.json())["ok"] is False
        assert keys.events == []
    finally:
        await _close(server, ts)


async def test_try_reports_a_permission_refusal(tmp_path: Path) -> None:
    server, ts, keys = await _serve(tmp_path)

    def refuse(_codes: list[int]) -> None:
        raise PermissionDenied("accessibility", "Allow deckd under Accessibility.")

    keys.emit_key = refuse  # type: ignore[method-assign]
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                f"http://127.0.0.1:{ts.port}/actions/try", json={"action": {"key": "space"}}
            ) as r:
                assert r.status == 403
                body = await r.json()
        assert body == {"ok": False, "error": "Allow deckd under Accessibility."}
    finally:
        await _close(server, ts)
