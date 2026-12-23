from __future__ import annotations

import asyncio
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

import aiohttp
import pytest
import websockets

from conftest import ServerHandle, requires_dbus

# Time to wait for a fire-and-forget side effect (shell dispatch, scroll emit).
SIDE_EFFECT_WAIT = 0.05


@asynccontextmanager
async def ws_connected(srv: ServerHandle) -> AsyncIterator[tuple[websockets.WebSocketClientProtocol, dict]]:
    async with websockets.connect(srv.ws_url) as ws:
        deck = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
        yield ws, deck


async def test_health(srv: ServerHandle) -> None:
    async with aiohttp.ClientSession() as http:
        async with http.get(f"{srv.http_url}/health") as r:
            body = await r.json()

    assert body["ok"] is True
    assert "sessions" in body
    # Values are environment-dependent.
    for field in ("hostname", "os", "desktop"):
        assert field in body, f"/health missing {field!r}"
        assert isinstance(body[field], str) and body[field]


async def test_health_reports_the_package_version(srv: ServerHandle) -> None:
    # ADR-0013: readable before auth, for bug reports.
    import deckd

    async with aiohttp.ClientSession() as http:
        async with http.get(f"{srv.http_url}/health") as r:
            body = await r.json()
    assert body["version"] == deckd.__version__


def test_cli_version_flag(capsys) -> None:
    import deckd
    from deckd.__main__ import parse_args

    with pytest.raises(SystemExit) as exc:
        parse_args(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"deckd {deckd.__version__}"


async def test_deck_push_on_connect(srv: ServerHandle) -> None:
    async with ws_connected(srv) as (_, deck):
        pass

    assert deck["type"] == "deck"
    assert isinstance(deck["widgets"], list)
    assert len(deck["widgets"]) > 0


async def test_press_shell(srv: ServerHandle) -> None:
    async with ws_connected(srv) as (ws, _):
        await ws.send(json.dumps({"type": "press", "id": "open-url"}))
        await asyncio.sleep(SIDE_EFFECT_WAIT)

    assert any(kind == "shell" and "example.com" in val for kind, val in srv.called)


async def test_press_terminal_auto(monkeypatch, tmp_path: Path) -> None:
    import deckd.actions as actions_mod
    from aiohttp.test_utils import TestServer
    from conftest import make_test_server

    called: list[tuple[str, str]] = []

    async def fake_shell(cmd: str) -> None:
        called.append(("shell", cmd))

    async def fake_terminal(target: bool | str = True) -> None:
        called.append(("terminal", str(target)))

    monkeypatch.setattr(actions_mod, "_run_shell", fake_shell)
    monkeypatch.setattr(actions_mod, "run_terminal", fake_terminal)

    (tmp_path / "default.yaml").write_text(
        """
match:
  - default
widgets:
  - id: open-terminal
    kind: button
    label: Open terminal
    action:
      terminal: true
"""
    )

    server, _scroll, _key, _dbus = make_test_server(decks_dir=tmp_path)
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    port = ts.port or 0
    try:
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as ws:
            await asyncio.wait_for(ws.recv(), timeout=2)  # initial deck
            await ws.send(json.dumps({"type": "press", "id": "open-terminal"}))
            await asyncio.sleep(SIDE_EFFECT_WAIT)
    finally:
        await ts.close()
        await server.scroll.close()

    assert any(kind == "terminal" for kind, _ in called)


async def test_press_terminal_true(srv: ServerHandle) -> None:
    async with ws_connected(srv) as (ws, _):
        await ws.send(json.dumps({"type": "press", "id": "open-terminal"}))
        await asyncio.sleep(SIDE_EFFECT_WAIT)

    assert ("terminal", "True") in srv.called


async def test_jog_emits_scroll(srv: ServerHandle) -> None:
    async with ws_connected(srv) as (ws, _):
        await ws.send(json.dumps({"type": "jog", "id": "scroll-strip", "delta": 42}))
        await ws.send(json.dumps({"type": "jog_end", "id": "scroll-strip", "velocity": 0}))
        await asyncio.sleep(SIDE_EFFECT_WAIT)

    assert 42 in srv.scroll_sink.deltas


async def test_reload_pushes_deck(srv: ServerHandle) -> None:
    async with ws_connected(srv) as (ws, _):
        async with aiohttp.ClientSession() as http:
            async with http.post(f"{srv.http_url}/reload") as r:
                result = await r.json()

        pushed = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))

    assert result["ok"] is True
    assert pushed["type"] == "deck"


async def test_press_key(srv: ServerHandle) -> None:
    async with ws_connected(srv) as (ws, _):
        await ws.send(json.dumps({"type": "press", "id": "send-key"}))
        await asyncio.sleep(SIDE_EFFECT_WAIT)

    assert len(srv.key_sink.events) == 1
    event = srv.key_sink.events[0]
    assert event["type"] == "key"
    assert event["keycodes"] == [29, 20]  # KEY_LEFTCTRL, KEY_T


@requires_dbus
async def test_press_dbus(srv: ServerHandle) -> None:
    async with ws_connected(srv) as (ws, _):
        await ws.send(json.dumps({"type": "press", "id": "audio-toggle"}))
        await asyncio.sleep(SIDE_EFFECT_WAIT)

    assert len(srv.dbus_calls) == 1
    call = srv.dbus_calls[0]
    assert call["destination"] == "org.mpris.MediaPlayer2.vlc"
    assert call["path"] == "/org/mpris/MediaPlayer2"
    assert call["interface"] == "org.mpris.MediaPlayer2.Player"
    assert call["method"] == "PlayPause"
    assert call["args"] == []
    bus = srv.dbus_buses[0]
    assert bus.connected is True
    assert bus.disconnected is True


async def test_press_url_opens_url(
    monkeypatch, srv: ServerHandle, as_linux: None,
) -> None:
    import deckd.actions as actions_mod

    calls: list[tuple] = []

    async def fake_exec(*args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(actions_mod.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(actions_mod.shutil, "which", lambda _name: "/usr/bin/xdg-open")

    async with ws_connected(srv) as (ws, _):
        await ws.send(json.dumps({"type": "press", "id": "press-url"}))
        await asyncio.sleep(SIDE_EFFECT_WAIT)

    assert len(calls) >= 1
    args, kwargs = calls[0]
    assert args[:2] == ("xdg-open", "https://example.com/hello?q=1")


async def test_press_text_simulate_emits_key_combos(srv: ServerHandle) -> None:
    async with ws_connected(srv) as (ws, _):
        await ws.send(json.dumps({"type": "press", "id": "press-text"}))
        await asyncio.sleep(SIDE_EFFECT_WAIT)

    assert len(srv.key_sink.events) == 5
    for e in srv.key_sink.events:
        assert e["type"] == "key"
    assert srv.key_sink.events[0]["keycodes"] == [35]  # h
    assert srv.key_sink.events[1]["keycodes"] == [18]  # e


async def test_deck_override_switches_clients_to_named_deck(
    srv: ServerHandle,
) -> None:
    async with ws_connected(srv) as (ws, initial):
        assert initial["app"] == "default"

        async with aiohttp.ClientSession() as http:
            async with http.post(f"{srv.http_url}/deck/firefox") as r:
                result = await r.json()

        pushed = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))

    assert result["ok"] is True
    assert pushed["type"] == "deck"
    assert pushed["app"] == "firefox"
    ids = [w["id"] for w in pushed["widgets"]]
    assert "back" in ids
    assert srv.server.current_app_id == "firefox"


async def test_deck_override_to_default(srv: ServerHandle) -> None:
    async with ws_connected(srv) as (ws, _):
        async with aiohttp.ClientSession() as http:
            async with http.post(f"{srv.http_url}/deck/default") as r:
                result = await r.json()

        pushed = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))

    assert result["ok"] is True
    assert pushed["app"] == "default"
    assert srv.server.current_app_id == "default"


async def test_deck_override_unknown_name_returns_error(srv: ServerHandle) -> None:
    async with aiohttp.ClientSession() as http:
        async with http.post(f"{srv.http_url}/deck/nonexistent") as r:
            assert r.status == 404
            body = await r.json()

    assert body["ok"] is False
    assert "nonexistent" in body["error"]


# Demo pin (``?deck=``): the ``hello`` frame pins that one session, regardless of focus.
async def test_demo_pin_switches_session_to_named_deck(srv: ServerHandle) -> None:
    async with websockets.connect(srv.ws_url) as ws:
        initial = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
        assert initial["app"] == "default"
        # No-auth path: the hello arrives after the initial push, so the daemon re-pushes.
        await ws.send(
            json.dumps({"type": "hello", "client": "web", "deck": "firefox"})
        )
        pinned = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))

    assert pinned["app"] == "firefox"
    assert "back" in [w["id"] for w in pinned["widgets"]]
    assert srv.server.current_app_id == "default"


async def test_demo_pin_survives_deck_broadcast(srv: ServerHandle) -> None:
    """A global override (or focus change) must not move a pinned session."""
    async with websockets.connect(srv.ws_url) as ws:
        await asyncio.wait_for(ws.recv(), timeout=2)  # initial default
        await ws.send(
            json.dumps({"type": "hello", "client": "web", "deck": "firefox"})
        )
        assert json.loads(await asyncio.wait_for(ws.recv(), timeout=2))["app"] == "firefox"

        async with aiohttp.ClientSession() as http:
            async with http.post(f"{srv.http_url}/deck/default") as r:
                assert (await r.json())["ok"] is True

        pushed = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))

    assert pushed["app"] == "firefox"


async def test_demo_pin_resolves_friendly_name_case_insensitively(
    srv: ServerHandle,
) -> None:
    async with websockets.connect(srv.ws_url) as ws:
        await asyncio.wait_for(ws.recv(), timeout=2)  # initial default
        await ws.send(
            json.dumps({"type": "hello", "client": "web", "deck": "Firefox"})
        )
        pinned = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))

    assert pinned["app"] == "firefox"


async def test_demo_pin_unknown_name_is_ignored(srv: ServerHandle) -> None:
    async with websockets.connect(srv.ws_url) as ws:
        await asyncio.wait_for(ws.recv(), timeout=2)  # initial default
        await ws.send(
            json.dumps({"type": "hello", "client": "web", "deck": "nonexistent"})
        )
        # A followed broadcast proves the session was never pinned.
        async with aiohttp.ClientSession() as http:
            await http.post(f"{srv.http_url}/deck/firefox")
        pushed = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))

    assert pushed["app"] == "firefox"


# Presses on a pinned session must resolve against the deck that session renders.


async def _pin(ws, deck: str) -> dict:
    await ws.send(json.dumps({"type": "hello", "client": "web", "deck": deck}))
    return json.loads(await asyncio.wait_for(ws.recv(), timeout=2))


def _records(srv_server, widget_id: str) -> list:
    return [r for r in srv_server.recent_actions.snapshot() if r.widget_id == widget_id]


async def test_demo_pin_press_runs_pinned_deck_action(srv: ServerHandle) -> None:
    async with websockets.connect(srv.ws_url) as ws:
        await asyncio.wait_for(ws.recv(), timeout=2)  # initial default
        assert (await _pin(ws, "firefox"))["app"] == "firefox"
        await ws.send(json.dumps({"type": "press", "id": "back"}))
        await asyncio.sleep(SIDE_EFFECT_WAIT)

    assert [e for e in srv.key_sink.events if e["type"] == "key"], "alt+Left never sent"
    (record,) = _records(srv.server, "back")
    assert record.outcome == "ok"
    assert record.deck_id == "firefox"


async def test_demo_pin_leaves_unpinned_session_presses_alone(
    srv: ServerHandle,
) -> None:
    async with websockets.connect(srv.ws_url) as pinned_ws:
        await asyncio.wait_for(pinned_ws.recv(), timeout=2)
        await _pin(pinned_ws, "firefox")
        async with ws_connected(srv) as (ws, deck):
            assert deck["app"] == "default"
            # ``back`` exists only on the pinned deck.
            await ws.send(json.dumps({"type": "press", "id": "back"}))
            await ws.send(json.dumps({"type": "press", "id": "open-url"}))
            await asyncio.sleep(SIDE_EFFECT_WAIT)

    assert not [e for e in srv.key_sink.events if e["type"] == "key"]
    assert [r.outcome for r in _records(srv.server, "back")] == ["no_widget"]
    assert any(kind == "shell" and "example.com" in val for kind, val in srv.called)
    (record,) = _records(srv.server, "open-url")
    assert record.deck_id == "default"


async def test_view_pin_press_runs_view_deck_action(srv: ServerHandle) -> None:
    async with ws_connected(srv) as (ws, _):
        await ws.send(json.dumps({"type": "select_view", "view": "firefox"}))
        pushed = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
        assert pushed["view"] == "firefox"
        await ws.send(json.dumps({"type": "press", "id": "back"}))
        await asyncio.sleep(SIDE_EFFECT_WAIT)

    assert [e for e in srv.key_sink.events if e["type"] == "key"], "alt+Left never sent"
    (record,) = _records(srv.server, "back")
    assert record.deck_id == "firefox"


async def test_demo_pin_action_context_names_the_pinned_deck(
    srv: ServerHandle, monkeypatch
) -> None:
    import deckd.server as server_mod

    seen: list = []

    async def fake_run_action(widget, ctx):
        seen.append((ctx.current_app, ctx.get_current_deck().id))

    monkeypatch.setattr(server_mod, "run_action", fake_run_action)
    async with websockets.connect(srv.ws_url) as ws:
        await asyncio.wait_for(ws.recv(), timeout=2)
        await _pin(ws, "firefox")
        await ws.send(json.dumps({"type": "press", "id": "back"}))
        await asyncio.sleep(SIDE_EFFECT_WAIT)

    assert seen == [("firefox", "firefox")]


_SHARED_ID_DECKS = {
    "default.yaml": """
match: [default]
widgets:
  - id: go
    kind: button
    label: Go
    action:
      shell: "echo from-default"
""",
    "other.yaml": """
match: [other]
widgets:
  - id: go
    kind: button
    label: Go
    action:
      shell: "echo from-other"
""",
}


@asynccontextmanager
async def _shared_id_server(
    monkeypatch, tmp_path: Path
) -> AsyncIterator[tuple[str, list[tuple[str, str]]]]:
    import deckd.actions as actions_mod
    from aiohttp.test_utils import TestServer
    from conftest import make_test_server

    called: list[tuple[str, str]] = []

    async def fake_shell(cmd: str) -> None:
        called.append(("shell", cmd))

    monkeypatch.setattr(actions_mod, "_run_shell", fake_shell)
    for name, text in _SHARED_ID_DECKS.items():
        (tmp_path / name).write_text(text)
    server, *_ = make_test_server(decks_dir=tmp_path)
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        yield f"127.0.0.1:{ts.port}", called
    finally:
        await ts.close()
        await server.scroll.close()


async def test_demo_pin_press_prefers_pinned_deck_on_shared_id(
    monkeypatch, tmp_path: Path
) -> None:
    async with _shared_id_server(monkeypatch, tmp_path) as (addr, called):
        async with websockets.connect(f"ws://{addr}/ws") as ws:
            await asyncio.wait_for(ws.recv(), timeout=2)
            assert (await _pin(ws, "other"))["app"] == "other"
            await ws.send(json.dumps({"type": "press", "id": "go"}))
            await asyncio.sleep(SIDE_EFFECT_WAIT)

    assert called == [("shell", "echo from-other")]


async def test_demo_pin_removed_on_reload_presses_follow_focus_deck(
    monkeypatch, tmp_path: Path
) -> None:
    """``push_current`` falls back to the focus deck when the pinned deck is gone."""
    async with _shared_id_server(monkeypatch, tmp_path) as (addr, called):
        async with websockets.connect(f"ws://{addr}/ws") as ws:
            await asyncio.wait_for(ws.recv(), timeout=2)
            await _pin(ws, "other")
            (tmp_path / "other.yaml").unlink()
            async with aiohttp.ClientSession() as http:
                async with http.post(f"http://{addr}/reload") as r:
                    assert (await r.json())["ok"] is True
            pushed = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
            assert pushed["app"] == "default"
            await ws.send(json.dumps({"type": "press", "id": "go"}))
            await asyncio.sleep(SIDE_EFFECT_WAIT)

    assert called == [("shell", "echo from-default")]


async def test_deck_message_defaults_jogstrip_enabled_true(
    srv: ServerHandle,
) -> None:
    async with ws_connected(srv) as (_, deck):
        assert deck["jogstrip_enabled"] is True


async def test_deck_message_names_the_host_platform(
    srv: ServerHandle,
) -> None:
    async with ws_connected(srv) as (_, deck):
        assert deck["host_platform"] == ("macos" if sys.platform == "darwin" else "linux")


async def test_deck_message_carries_jogstrip_enabled_false_when_suppressed(
    monkeypatch, tmp_path: Path
) -> None:
    import deckd.actions as actions_mod
    from aiohttp.test_utils import TestServer
    from conftest import make_test_server

    async def fake_shell(cmd: str) -> None:
        return None

    monkeypatch.setattr(actions_mod, "_run_shell", fake_shell)

    (tmp_path / "default.yaml").write_text(
        """
match:
  - default
widgets:
  - id: home
    kind: button
    label: Home
"""
    )
    (tmp_path / "nochrome.yaml").write_text(
        """
match:
  - nochrome
jogstrip: false
widgets:
  - id: scroll-own
    kind: button
    label: Scroll own
"""
    )

    server, _scroll, _key, _dbus = make_test_server(decks_dir=tmp_path)
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    port = test_server.port or 0
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(f"http://127.0.0.1:{port}/deck/nochrome") as r:
                assert r.status == 200

        async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as ws:
            deck = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
    finally:
        await test_server.close()
        await server.scroll.close()

    assert deck["type"] == "deck"
    assert deck["app"] == "nochrome"
    assert deck["jogstrip_enabled"] is False


# Badge fields are ``null``, not absent, when omitted so the client has a stable shape.
async def test_deck_message_relays_app_badge_when_set(
    monkeypatch, tmp_path: Path
) -> None:
    import deckd.actions as actions_mod
    from aiohttp.test_utils import TestServer
    from conftest import make_test_server

    async def fake_shell(cmd: str) -> None:
        return None

    monkeypatch.setattr(actions_mod, "_run_shell", fake_shell)

    (tmp_path / "default.yaml").write_text(
        """
match:
  - default
widgets:
  - id: home
    kind: button
"""
    )
    (tmp_path / "firefox.yaml").write_text(
        """
match:
  - firefox
display_name: Mozilla Firefox
theme: "#ff7139"
icon:
  source: simple-icons
  name: firefox
widgets:
  - id: back
    kind: button
"""
    )

    server, _scroll, _key, _dbus = make_test_server(decks_dir=tmp_path)
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    port = test_server.port or 0
    try:
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as ws:
            initial = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
            assert initial["app"] == "default"
            assert initial["display_name"] is None
            assert initial["theme"] is None
            assert initial["icon"] is None

            async with aiohttp.ClientSession() as http:
                async with http.post(f"http://127.0.0.1:{port}/deck/firefox") as r:
                    assert r.status == 200

            pushed = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
            assert pushed["app"] == "firefox"
            assert pushed["display_name"] == "Mozilla Firefox"
            assert pushed["theme"] == "#ff7139"
            assert pushed["icon"] == {"source": "simple-icons", "name": "firefox"}
    finally:
        await test_server.close()
        await server.scroll.close()


async def test_deck_message_app_badge_null_when_omitted(
    srv: ServerHandle,
) -> None:
    async with ws_connected(srv) as (_, deck):
        assert "display_name" in deck and deck["display_name"] is None
        assert "theme" in deck and deck["theme"] is None
        assert "icon" in deck and deck["icon"] is None


async def test_deck_message_carries_jogstrip_enabled_true_when_explicit(
    monkeypatch, tmp_path: Path
) -> None:
    import deckd.actions as actions_mod
    from aiohttp.test_utils import TestServer
    from conftest import make_test_server

    async def fake_shell(cmd: str) -> None:
        return None

    monkeypatch.setattr(actions_mod, "_run_shell", fake_shell)

    (tmp_path / "default.yaml").write_text(
        """
match:
  - default
jogstrip: true
widgets:
  - id: home
    kind: button
    label: Home
"""
    )

    server, _scroll, _key, _dbus = make_test_server(decks_dir=tmp_path)
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    port = test_server.port or 0
    try:
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as ws:
            deck = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
    finally:
        await test_server.close()
        await server.scroll.close()

    assert deck["jogstrip_enabled"] is True


async def test_pad_message_emits_pointer_delta(srv: ServerHandle) -> None:
    async with ws_connected(srv) as (ws, _):
        await ws.send(json.dumps({"type": "pad", "id": "trackpad", "dx": 5, "dy": -3}))
        await asyncio.sleep(SIDE_EFFECT_WAIT)

    events = [e for e in srv.key_sink.events if e["type"] == "pointer"]
    assert events == [{"type": "pointer", "dx": 5, "dy": -3}]


async def test_pad_tap_one_finger_emits_left_click(srv: ServerHandle) -> None:
    async with ws_connected(srv) as (ws, _):
        await ws.send(json.dumps({"type": "pad_tap", "id": "trackpad", "fingers": 1}))
        await asyncio.sleep(SIDE_EFFECT_WAIT)

    clicks = [e for e in srv.key_sink.events if e["type"] == "click"]
    assert clicks == [
        {"type": "click", "button": "left", "pressed": True},
        {"type": "click", "button": "left", "pressed": False},
    ]


async def test_pad_tap_two_fingers_emits_right_click(srv: ServerHandle) -> None:
    async with ws_connected(srv) as (ws, _):
        await ws.send(json.dumps({"type": "pad_tap", "id": "trackpad", "fingers": 2}))
        await asyncio.sleep(SIDE_EFFECT_WAIT)

    clicks = [e for e in srv.key_sink.events if e["type"] == "click"]
    assert clicks == [
        {"type": "click", "button": "right", "pressed": True},
        {"type": "click", "button": "right", "pressed": False},
    ]


async def test_pad_drag_start_presses_left_button(srv: ServerHandle) -> None:
    async with ws_connected(srv) as (ws, _):
        await ws.send(json.dumps({"type": "pad_drag", "id": "trackpad", "state": "start"}))
        await asyncio.sleep(SIDE_EFFECT_WAIT)

    clicks = [e for e in srv.key_sink.events if e["type"] == "click"]
    assert clicks == [{"type": "click", "button": "left", "pressed": True}]


async def test_pad_drag_end_releases_left_button(srv: ServerHandle) -> None:
    async with ws_connected(srv) as (ws, _):
        await ws.send(json.dumps({"type": "pad_drag", "id": "trackpad", "state": "end"}))
        await asyncio.sleep(SIDE_EFFECT_WAIT)

    clicks = [e for e in srv.key_sink.events if e["type"] == "click"]
    assert clicks == [{"type": "click", "button": "left", "pressed": False}]


async def test_pad_drag_full_sequence(srv: ServerHandle) -> None:
    async with ws_connected(srv) as (ws, _):
        await ws.send(json.dumps({"type": "pad_drag", "id": "trackpad", "state": "start"}))
        await ws.send(json.dumps({"type": "pad", "id": "trackpad", "dx": 4, "dy": 0}))
        await ws.send(json.dumps({"type": "pad", "id": "trackpad", "dx": 0, "dy": 6}))
        await ws.send(json.dumps({"type": "pad_drag", "id": "trackpad", "state": "end"}))
        await asyncio.sleep(SIDE_EFFECT_WAIT)

    types_in_order = [e["type"] for e in srv.key_sink.events]
    assert types_in_order == ["click", "pointer", "pointer", "click"]
    assert srv.key_sink.events[0] == {"type": "click", "button": "left", "pressed": True}
    assert srv.key_sink.events[-1] == {"type": "click", "button": "left", "pressed": False}


async def test_type_message_emits_per_char_keystrokes(srv: ServerHandle) -> None:
    async with ws_connected(srv) as (ws, _):
        await ws.send(json.dumps({"type": "type", "text": "aB!"}))
        await asyncio.sleep(SIDE_EFFECT_WAIT)

    keys = [e for e in srv.key_sink.events if e["type"] == "key"]
    assert keys == [
        {"type": "key", "keycodes": [30]},  # a
        {"type": "key", "keycodes": [42, 48]},  # B = Shift+b
        {"type": "key", "keycodes": [42, 2]},  # ! = Shift+1
    ]


async def test_type_message_drops_non_ascii(srv: ServerHandle) -> None:
    async with ws_connected(srv) as (ws, _):
        await ws.send(json.dumps({"type": "type", "text": "aéb"}))
        await asyncio.sleep(SIDE_EFFECT_WAIT)

    keys = [e for e in srv.key_sink.events if e["type"] == "key"]
    assert keys == [
        {"type": "key", "keycodes": [30]},
        {"type": "key", "keycodes": [48]},
    ]


async def test_key_message_emits_named_key(srv: ServerHandle) -> None:
    async with ws_connected(srv) as (ws, _):
        for combo in ("enter", "backspace", "tab", "esc", "up", "down", "left", "right"):
            await ws.send(json.dumps({"type": "key", "combo": combo}))
        await asyncio.sleep(SIDE_EFFECT_WAIT)

    keys = [e for e in srv.key_sink.events if e["type"] == "key"]
    assert keys == [
        {"type": "key", "keycodes": [28]},  # enter
        {"type": "key", "keycodes": [14]},  # backspace
        {"type": "key", "keycodes": [15]},  # tab
        {"type": "key", "keycodes": [1]},  # esc
        {"type": "key", "keycodes": [103]},  # up
        {"type": "key", "keycodes": [108]},  # down
        {"type": "key", "keycodes": [105]},  # left
        {"type": "key", "keycodes": [106]},  # right
    ]


# A bad edit keeps the last-good decks live but pushes ``error`` so the client can show it.
VALID_DEFAULT = """
match:
  - default
widgets:
  - id: home
    kind: button
    label: Home
"""

VALID_DEFAULT_V2 = """
match:
  - default
widgets:
  - id: home-v2
    kind: button
    label: Home v2
"""

INVALID_YAML = """
match:
  - default
widgets:
  - id: broken
    kind: button
    action:
      key: 42  # wrong type; schema says str
      unknown_field: nope
"""


@asynccontextmanager
async def _serve(monkeypatch, tmp_path: Path) -> AsyncIterator[tuple[int, "Server"]]:
    import deckd.actions as actions_mod
    from aiohttp.test_utils import TestServer
    from conftest import make_test_server

    async def _fake_shell(cmd: str) -> None:
        return None

    monkeypatch.setattr(actions_mod, "_run_shell", _fake_shell)

    server, _scroll, _key, _dbus = make_test_server(decks_dir=tmp_path)
    server.start_decks_watcher()
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        yield ts.port or 0, server
    finally:
        await server.stop()
        await ts.close()


async def _next_deck(ws, timeout: float = 3.0) -> dict:
    return json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))


async def test_reload_with_bad_yaml_keeps_daemon_alive_and_pushes_error(
    monkeypatch, tmp_path: Path
) -> None:
    (tmp_path / "default.yaml").write_text(VALID_DEFAULT)

    async with _serve(monkeypatch, tmp_path) as (port, _server):
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as ws:
            initial = await _next_deck(ws)
            assert initial["widgets"][0]["id"] == "home"
            assert initial.get("error") in (None, "")

            (tmp_path / "default.yaml").write_text(INVALID_YAML)

            async with aiohttp.ClientSession() as http:
                async with http.post(f"http://127.0.0.1:{port}/reload") as r:
                    body = await r.json()
                    assert r.status == 400
                    assert body["ok"] is False
                    assert "error" in body

            pushed = await _next_deck(ws)
            assert pushed["type"] == "deck"
            assert pushed["error"]
            assert pushed["widgets"] == []


async def test_reload_after_fixing_yaml_clears_error(
    monkeypatch, tmp_path: Path
) -> None:
    (tmp_path / "default.yaml").write_text(VALID_DEFAULT)

    async with _serve(monkeypatch, tmp_path) as (port, _server):
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as ws:
            await _next_deck(ws)  # initial

            (tmp_path / "default.yaml").write_text(INVALID_YAML)
            async with aiohttp.ClientSession() as http:
                async with http.post(f"http://127.0.0.1:{port}/reload") as r:
                    assert r.status == 400
            broken = await _next_deck(ws)
            assert broken["error"]

            (tmp_path / "default.yaml").write_text(VALID_DEFAULT_V2)
            async with aiohttp.ClientSession() as http:
                async with http.post(f"http://127.0.0.1:{port}/reload") as r:
                    assert r.status == 200

            fixed = await _next_deck(ws)
            assert fixed.get("error") in (None, "")
            assert fixed["widgets"][0]["id"] == "home-v2"


async def test_decks_watcher_reloads_on_yaml_edit(
    monkeypatch, tmp_path: Path
) -> None:
    (tmp_path / "default.yaml").write_text(VALID_DEFAULT)

    async with _serve(monkeypatch, tmp_path) as (port, _server):
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as ws:
            initial = await _next_deck(ws)
            assert initial["widgets"][0]["id"] == "home"

            (tmp_path / "default.yaml").write_text(VALID_DEFAULT_V2)

            # The watcher polls.
            pushed = await _next_deck(ws, timeout=5.0)
            assert pushed["type"] == "deck"
            assert pushed.get("error") in (None, "")
            assert pushed["widgets"][0]["id"] == "home-v2"


async def test_decks_watcher_bad_edit_pushes_error_not_crash(
    monkeypatch, tmp_path: Path
) -> None:
    (tmp_path / "default.yaml").write_text(VALID_DEFAULT)

    async with _serve(monkeypatch, tmp_path) as (port, _server):
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as ws:
            await _next_deck(ws)  # initial

            (tmp_path / "default.yaml").write_text(INVALID_YAML)
            pushed = await _next_deck(ws, timeout=5.0)
            assert pushed["error"]
            assert pushed["widgets"] == []

            (tmp_path / "default.yaml").write_text(VALID_DEFAULT_V2)
            recovered = await _next_deck(ws, timeout=5.0)
            assert recovered.get("error") in (None, "")
            assert recovered["widgets"][0]["id"] == "home-v2"


async def test_start_raises_port_in_use_not_raw_oserror(tmp_path: Path) -> None:
    """``__main__`` relies on this typed error to exit 1 with a find/stop hint
    instead of an asyncio traceback that reads as a crash."""
    import socket as _socket

    from conftest import make_test_server
    from deckd.server import PortInUseError

    (tmp_path / "default.yaml").write_text(
        "match:\n  - default\nwidgets: []\n"
    )

    blocker = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
    blocker.setsockopt(_socket.SOL_SOCKET, _socket.SO_REUSEADDR, 1)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    busy_port = blocker.getsockname()[1]

    try:
        server, *_ = make_test_server(decks_dir=tmp_path)
        # Bind exactly one address so it collides with the blocker.
        server._bind_specs = ("127.0.0.1",)
        server.host = "127.0.0.1"
        server.port = busy_port
        with pytest.raises(PortInUseError) as excinfo:
            await server.start()
        assert excinfo.value.port == busy_port
        assert "pkill -f bin/deckd" in str(excinfo.value)
        await server.stop()
    finally:
        blocker.close()
