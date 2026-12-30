from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

import aiohttp
import pytest
import websockets

from conftest import FakeFocusBackend, ServerHandle
from deckd.platform import AppInfo

SIDE_EFFECT_WAIT = 0.05
DECK_TIMEOUT = 2.0


FIREFOX_YAML = """
match:
  - firefox
widgets:
  - id: back
    kind: button
    label: Back
    action:
      key: "alt+Left"
  - id: forward
    kind: button
    label: Forward
    action:
      key: "alt+Right"
"""

TERMINAL_YAML = """
match:
  - org.gnome.Console
widgets:
  - id: new-tab
    kind: button
    label: New tab
    action:
      key: "ctrl+shift+t"
"""

DEFAULT_YAML = """
match:
  - default
widgets:
  - id: home
    kind: button
    label: Home
    action:
      shell: "xdg-open https://example.com"
"""


def _seed_decks(tmp_path: Path) -> Path:
    (tmp_path / "firefox.yaml").write_text(FIREFOX_YAML)
    (tmp_path / "terminal.yaml").write_text(TERMINAL_YAML)
    (tmp_path / "default.yaml").write_text(DEFAULT_YAML)
    return tmp_path


async def _recv_deck(ws) -> dict:
    msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=DECK_TIMEOUT))
    assert msg["type"] == "deck", f"expected deck, got {msg}"
    return msg


async def _recv_eventual_deck(ws) -> dict:
    deadline = asyncio.get_event_loop().time() + DECK_TIMEOUT
    while True:
        remaining = deadline - asyncio.get_event_loop().time()
        if remaining <= 0:
            raise AssertionError("timed out waiting for deck message")
        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=remaining))
        if msg.get("type") == "deck":
            return msg


@pytest.fixture
def focus_decks_dir(tmp_path: Path) -> Path:
    return _seed_decks(tmp_path)


@asynccontextmanager
async def _focus_srv(
    monkeypatch,
    decks_dir: Path,
    *,
    initial_focus: str = "firefox",
) -> AsyncIterator[tuple[ServerHandle, FakeFocusBackend]]:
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

    focus = FakeFocusBackend()
    server, scroll, key_sink, dbus_factory = make_test_server(
        decks_dir=decks_dir, focus_backend=focus
    )
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()

    handle = ServerHandle(
        server=server,
        scroll_sink=scroll,
        key_sink=key_sink,
        called=called,
        port=test_server.port or 0,
        dbus_buses=dbus_factory.buses,
        dbus_calls=dbus_factory.calls,
    )
    # deckd-window detection looks for the daemon's own port, which TestServer picks after construction.
    server.port = test_server.port or 0
    if initial_focus == "firefox":
        await focus.push(AppInfo(app_id="firefox", wm_class="firefox"))
    elif initial_focus == "terminal":
        await focus.push(AppInfo(app_id="org.gnome.Console", wm_class="org.gnome.Console"))
    elif initial_focus == "default":
        await focus.push(AppInfo(app_id=None, wm_class="totally.unknown.app"))
    else:
        raise ValueError(initial_focus)
    watcher = asyncio.create_task(server.run_focus_watcher())

    try:
        yield handle, focus
    finally:
        watcher.cancel()
        try:
            await watcher
        except (asyncio.CancelledError, Exception):
            pass
        await test_server.close()
        await server.scroll.close()


async def test_new_client_receives_firefox_deck(
    monkeypatch, focus_decks_dir: Path
) -> None:
    async with _focus_srv(monkeypatch, focus_decks_dir, initial_focus="firefox") as (srv, _focus):
        async with websockets.connect(srv.ws_url) as ws:
            deck = await _recv_deck(ws)
    assert deck["app"] == "firefox"
    ids = [w["id"] for w in deck["widgets"]]
    assert "back" in ids
    assert "forward" in ids


async def test_new_client_receives_default_when_focus_unmatched(
    monkeypatch, focus_decks_dir: Path
) -> None:
    async with _focus_srv(monkeypatch, focus_decks_dir, initial_focus="default") as (srv, _focus):
        async with websockets.connect(srv.ws_url) as ws:
            deck = await _recv_deck(ws)
    assert deck["app"] == "default"
    ids = [w["id"] for w in deck["widgets"]]
    assert "home" in ids


async def test_focus_change_pushes_new_deck_to_existing_clients(
    monkeypatch, focus_decks_dir: Path
) -> None:

    async with _focus_srv(monkeypatch, focus_decks_dir, initial_focus="firefox") as (srv, focus):
        async with websockets.connect(srv.ws_url) as ws:
            first = await _recv_deck(ws)
            assert first["app"] == "firefox"

            await focus.push(AppInfo(app_id="org.gnome.Console", wm_class="org.gnome.Console"))
            pushed = await _recv_eventual_deck(ws)
            assert pushed["app"] == "terminal"
            ids = [w["id"] for w in pushed["widgets"]]
            assert "new-tab" in ids


async def test_focus_change_pushes_default_when_no_match(
    monkeypatch, focus_decks_dir: Path
) -> None:

    async with _focus_srv(monkeypatch, focus_decks_dir, initial_focus="firefox") as (srv, focus):
        async with websockets.connect(srv.ws_url) as ws:
            first = await _recv_deck(ws)
            assert first["app"] == "firefox"

            await focus.push(AppInfo(app_id="org.kde.dolphin", wm_class="dolphin"))
            pushed = await _recv_eventual_deck(ws)
            assert pushed["app"] == "default"


async def test_focus_change_pushes_to_multiple_clients(
    monkeypatch, focus_decks_dir: Path
) -> None:

    async with _focus_srv(monkeypatch, focus_decks_dir, initial_focus="firefox") as (srv, focus):
        async with websockets.connect(srv.ws_url) as ws_a, websockets.connect(srv.ws_url) as ws_b:
            await _recv_deck(ws_a)
            await _recv_deck(ws_b)

            await focus.push(AppInfo(app_id="org.gnome.Console", wm_class="org.gnome.Console"))

            pushed_a = await _recv_eventual_deck(ws_a)
            pushed_b = await _recv_eventual_deck(ws_b)

    assert pushed_a["app"] == "terminal"
    assert pushed_b["app"] == "terminal"


async def test_no_push_when_deck_unchanged(
    monkeypatch, focus_decks_dir: Path
) -> None:

    async with _focus_srv(monkeypatch, focus_decks_dir, initial_focus="firefox") as (srv, focus):
        async with websockets.connect(srv.ws_url) as ws:
            first = await _recv_deck(ws)
            assert first["app"] == "firefox"

            # Same deck via a different identity key.
            await focus.push(AppInfo(app_id=None, wm_class="firefox"))
            await asyncio.sleep(0.1)

            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(ws.recv(), timeout=0.3)


async def test_no_focus_backend_serves_default_deck(
    monkeypatch, focus_decks_dir: Path
) -> None:
    """``--no-focus`` mode and the smoke test run without a backend."""
    import deckd.actions as actions_mod
    from aiohttp.test_utils import TestServer
    from conftest import make_test_server

    called: list[tuple[str, str]] = []

    async def fake_shell(cmd: str) -> None:
        called.append(("shell", cmd))

    monkeypatch.setattr(actions_mod, "_run_shell", fake_shell)

    server, _scroll, _key, _dbus = make_test_server(
        decks_dir=focus_decks_dir, focus_backend=None
    )
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    port = test_server.port
    try:
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as ws:
            deck = await _recv_deck(ws)
    finally:
        await test_server.close()
        await server.scroll.close()

    assert deck["app"] == "default"
    assert server.current_app_id == "default"


async def test_start_failure_keeps_daemon_alive_on_default_deck(
    monkeypatch, focus_decks_dir: Path
) -> None:
    """e.g. the KDE backend failing to own its session-bus name."""
    import deckd.actions as actions_mod
    from aiohttp.test_utils import TestServer
    from conftest import make_test_server

    called: list[tuple[str, str]] = []
    monkeypatch.setattr(actions_mod, "_run_shell", lambda cmd: called.append(("shell", cmd)))

    from deckd.platform import FocusBackendUnavailable

    class CantStartBackend:
        async def start(self) -> None:
            raise FocusBackendUnavailable(
                "test failure: cannot own bus", hint="install the KWin script"
            )

        async def stop(self) -> None:
            pass

        async def watch_active_app(self, *, interval_s: float = 0.1):
            return
            yield  # pragma: no cover

    server, _scroll, _key, _dbus = make_test_server(
        decks_dir=focus_decks_dir, focus_backend=CantStartBackend()
    )
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    port = test_server.port
    watcher = asyncio.create_task(server.run_focus_watcher())
    try:
        await asyncio.sleep(0)
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as ws:
            deck = await _recv_deck(ws)
        assert deck["app"] == "default"
        assert server.current_app_id == "default"
    finally:
        watcher.cancel()
        try:
            await watcher
        except (asyncio.CancelledError, Exception):
            pass
        await test_server.close()
        await server.scroll.close()


async def test_reload_picks_up_new_deck_files(
    monkeypatch, focus_decks_dir: Path
) -> None:
    import deckd.actions as actions_mod
    from aiohttp.test_utils import TestServer
    from conftest import make_test_server

    called: list[tuple[str, str]] = []

    async def fake_shell(cmd: str) -> None:
        called.append(("shell", cmd))

    monkeypatch.setattr(actions_mod, "_run_shell", fake_shell)

    server, _scroll, _key, _dbus = make_test_server(
        decks_dir=focus_decks_dir, focus_backend=None
    )
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    port = test_server.port
    try:
        (focus_decks_dir / "new-app.yaml").write_text(
            """
match:
  - totally-new-app
widgets:
  - id: brand-new
    kind: button
    label: Brand new
"""
        )
        async with aiohttp.ClientSession() as http:
            async with http.post(f"http://127.0.0.1:{port}/reload") as r:
                body = await r.json()
        assert body["ok"] is True
        assert "new-app" in server.decks
    finally:
        await test_server.close()
        await server.scroll.close()


async def test_reload_falls_back_to_default_when_current_app_removed(
    monkeypatch, focus_decks_dir: Path
) -> None:
    import deckd.actions as actions_mod
    from aiohttp.test_utils import TestServer
    from conftest import make_test_server

    called: list[tuple[str, str]] = []

    async def fake_shell(cmd: str) -> None:
        called.append(("shell", cmd))

    monkeypatch.setattr(actions_mod, "_run_shell", fake_shell)

    server, _scroll, _key, _dbus = make_test_server(
        decks_dir=focus_decks_dir, focus_backend=None
    )
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    port = test_server.port
    try:
        server.focus.override("firefox", server.decks["firefox"])

        (focus_decks_dir / "firefox.yaml").unlink()

        async with aiohttp.ClientSession() as http:
            async with http.post(f"http://127.0.0.1:{port}/reload") as r:
                body = await r.json()

        assert body["ok"] is True
        assert server.current_app_id == "default"
    finally:
        await test_server.close()
        await server.scroll.close()


# ``POST /deck/<name>`` overrides until the next genuine (non-deckd-window) focus change.
async def test_deck_override_then_genuine_focus_clears_it(
    monkeypatch, focus_decks_dir: Path
) -> None:
    import aiohttp

    async with _focus_srv(monkeypatch, focus_decks_dir, initial_focus="firefox") as (srv, focus):
        async with websockets.connect(srv.ws_url) as ws:
            first = await _recv_deck(ws)
            assert first["app"] == "firefox"

            async with aiohttp.ClientSession() as http:
                async with http.post(f"{srv.http_url}/deck/default") as r:
                    assert r.status == 200
            override_push = await _recv_eventual_deck(ws)
            assert override_push["app"] == "default"

            await focus.push(
                AppInfo(app_id="org.gnome.Console", wm_class="org.gnome.Console")
            )
            pushed = await _recv_eventual_deck(ws)
            assert pushed["app"] == "terminal"
            assert srv.server.current_app_id == "terminal"


async def test_deck_override_held_while_deckd_window_focused(
    monkeypatch, focus_decks_dir: Path
) -> None:
    import aiohttp

    async with _focus_srv(monkeypatch, focus_decks_dir, initial_focus="firefox") as (srv, focus):
        async with websockets.connect(srv.ws_url) as ws:
            await _recv_deck(ws)

            async with aiohttp.ClientSession() as http:
                async with http.post(f"{srv.http_url}/deck/default") as r:
                    assert r.status == 200
            override_push = await _recv_eventual_deck(ws)
            assert override_push["app"] == "default"

            await focus.push(_deckd_window_app(srv))
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(ws.recv(), timeout=0.3)
            assert srv.server.current_app_id == "default"


# The deckd client window is recognised by the daemon's own port in its title.
def _deckd_window_app(srv: ServerHandle) -> AppInfo:
    port = srv.server.port
    return AppInfo(
        app_id="org.gnome.Epiphany",
        wm_class="epiphany",
        title=f"deckd · http://lute:{port}",
        pid=4242,
    )


async def test_deckd_window_focus_does_not_change_deck(
    monkeypatch, focus_decks_dir: Path
) -> None:
    async with _focus_srv(monkeypatch, focus_decks_dir, initial_focus="firefox") as (srv, focus):
        async with websockets.connect(srv.ws_url) as ws:
            first = await _recv_deck(ws)
            assert first["app"] == "firefox"

            await focus.push(_deckd_window_app(srv))

            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(ws.recv(), timeout=0.3)

            await focus.push(
                AppInfo(app_id="org.gnome.Console", wm_class="org.gnome.Console")
            )
            pushed = await _recv_eventual_deck(ws)
            assert pushed["app"] == "terminal"


async def test_deckd_window_detection_matches_own_port(
    monkeypatch, focus_decks_dir: Path
) -> None:

    async with _focus_srv(monkeypatch, focus_decks_dir, initial_focus="firefox") as (srv, focus):
        async with websockets.connect(srv.ws_url) as ws:
            await _recv_deck(ws)

            port = srv.server.port
            # No literal "deckd" in the title, so only the port branch can match.
            await focus.push(
                AppInfo(
                    app_id="org.gnome.Epiphany",
                    wm_class="epiphany",
                    title=f"http://127.0.0.1:{port}/",
                )
            )
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(ws.recv(), timeout=0.3)


async def test_other_port_in_title_does_not_trigger_ignore(
    monkeypatch, focus_decks_dir: Path
) -> None:

    async with _focus_srv(monkeypatch, focus_decks_dir, initial_focus="firefox") as (srv, focus):
        async with websockets.connect(srv.ws_url) as ws:
            await _recv_deck(ws)

            await focus.push(
                AppInfo(
                    app_id="org.gnome.Epiphany",
                    wm_class="epiphany",
                    title="http://127.0.0.1:9999/",
                )
            )
            pushed = await _recv_eventual_deck(ws)
            assert pushed["app"] == "default"


# Typing into the deckd window itself must not inject keys; trackpad still works.
async def test_type_and_key_dropped_while_deckd_window_focused(
    monkeypatch, focus_decks_dir: Path
) -> None:
    async with _focus_srv(monkeypatch, focus_decks_dir, initial_focus="firefox") as (srv, focus):
        async with websockets.connect(srv.ws_url) as ws:
            await _recv_deck(ws)
            await ws.send(json.dumps({"type": "type", "text": "a"}))
            await asyncio.sleep(SIDE_EFFECT_WAIT)
            keys = lambda: [e for e in srv.key_sink.events if e["type"] == "key"]
            assert keys() == [{"type": "key", "keycodes": [30]}]

            await focus.push(_deckd_window_app(srv))
            await asyncio.sleep(SIDE_EFFECT_WAIT)
            await ws.send(json.dumps({"type": "type", "text": "abc"}))
            await ws.send(json.dumps({"type": "key", "combo": "enter"}))
            await asyncio.sleep(SIDE_EFFECT_WAIT)
            assert keys() == [{"type": "key", "keycodes": [30]}]

            await ws.send(json.dumps({"type": "pad", "id": "trackpad", "dx": 1, "dy": 1}))
            await asyncio.sleep(SIDE_EFFECT_WAIT)
            assert any(e["type"] == "pointer" for e in srv.key_sink.events)

            await focus.push(
                AppInfo(app_id="firefox", wm_class="firefox", title="mozilla")
            )
            await asyncio.sleep(SIDE_EFFECT_WAIT)
            await ws.send(json.dumps({"type": "type", "text": "b"}))
            await asyncio.sleep(SIDE_EFFECT_WAIT)
            assert keys() == [
                {"type": "key", "keycodes": [30]},
                {"type": "key", "keycodes": [48]},
            ]


# ``is_default`` drives the client's ``DeckName (program)`` header suffix.
async def test_unmatched_focus_pushes_is_default_true(
    monkeypatch, focus_decks_dir: Path
) -> None:

    async with _focus_srv(monkeypatch, focus_decks_dir, initial_focus="firefox") as (srv, focus):
        async with websockets.connect(srv.ws_url) as ws:
            await _recv_deck(ws)
            await focus.push(AppInfo(app_id="org.xfce.Terminal", wm_class="xterm"))
            pushed = await _recv_eventual_deck(ws)

    assert pushed["app"] == "default"
    assert pushed["is_default"] is True
    assert pushed["focused_app"] is not None
    assert pushed["focused_app"]["wm_class"] == "xterm"
    assert pushed["focused_app"]["app_id"] == "org.xfce.Terminal"


async def test_identity_matched_focus_pushes_is_default_false(
    monkeypatch, focus_decks_dir: Path
) -> None:

    async with _focus_srv(monkeypatch, focus_decks_dir, initial_focus="default") as (srv, focus):
        async with websockets.connect(srv.ws_url) as ws:
            await _recv_deck(ws)
            await focus.push(AppInfo(app_id="firefox", wm_class="firefox"))
            pushed = await _recv_eventual_deck(ws)

    assert pushed["app"] == "firefox"
    assert pushed["is_default"] is False
    # ``focused_app`` still rides along for the editor flow.
    assert pushed["focused_app"]["wm_class"] == "firefox"


async def test_pinned_view_forces_is_default_false(
    monkeypatch, focus_decks_dir: Path
) -> None:
    """A pin means "frozen, don't report what's underneath"."""

    async with _focus_srv(monkeypatch, focus_decks_dir, initial_focus="firefox") as (srv, _focus):
        async with websockets.connect(srv.ws_url) as ws:
            await _recv_deck(ws)
            await ws.send(json.dumps({"type": "select_view", "view": "default"}))
            pushed = await _recv_eventual_deck(ws)

    assert pushed["app"] == "default"
    assert pushed["view"] == "default"
    assert pushed["is_default"] is False


async def test_null_wm_class_falls_back_to_app_id(
    monkeypatch, focus_decks_dir: Path
) -> None:
    """X11 sometimes reports ``wm_class=None``; the client falls back to ``wm_class || app_id``."""

    async with _focus_srv(monkeypatch, focus_decks_dir, initial_focus="firefox") as (srv, focus):
        async with websockets.connect(srv.ws_url) as ws:
            await _recv_deck(ws)
            await focus.push(AppInfo(app_id="org.kde.dolphin", wm_class=None))
            pushed = await _recv_eventual_deck(ws)

    assert pushed["app"] == "default"
    assert pushed["is_default"] is True
    assert pushed["focused_app"]["wm_class"] is None
    assert pushed["focused_app"]["app_id"] == "org.kde.dolphin"


async def test_deckd_window_focus_does_not_carry_is_default(
    monkeypatch, focus_decks_dir: Path
) -> None:
    """The hold must not leak deckd's own identity into a ``Home (deckd)`` header."""

    async with _focus_srv(monkeypatch, focus_decks_dir, initial_focus="firefox") as (srv, focus):
        async with websockets.connect(srv.ws_url) as ws:
            await _recv_deck(ws)
            await focus.push(AppInfo(app_id="xterm", wm_class="xterm"))
            pushed = await _recv_eventual_deck(ws)
            assert pushed["app"] == "default"
            assert pushed["is_default"] is True
            await focus.push(_deckd_window_app(srv))
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(ws.recv(), timeout=0.3)
            assert srv.server.focus.is_default is True
            assert srv.server.current_app_id == "default"


async def test_wl_clipboard_helper_focus_neither_switches_deck_nor_drops_a_press(
    monkeypatch, focus_decks_dir: Path
) -> None:
    """Replays a ``text_mode: paste`` on GNOME: each wl-copy/wl-paste maps a
    helper surface that holds focus for ~5 ms between two real-app events."""
    helper = AppInfo(
        app_id=None,
        wm_class="io.github.bugaevc.wl-clipboard",
        title="wl-clipboard",
        pid=479287,
    )
    firefox = AppInfo(app_id="firefox", wm_class="firefox")

    async with _focus_srv(monkeypatch, focus_decks_dir, initial_focus="firefox") as (srv, focus):
        async with websockets.connect(srv.ws_url) as ws:
            first = await _recv_deck(ws)
            assert first["app"] == "firefox"
            switches_before = srv.server.metrics.focus_events_total

            await focus.push(helper)
            await asyncio.sleep(SIDE_EFFECT_WAIT)
            await ws.send(json.dumps({"type": "press", "id": "back"}))
            await asyncio.sleep(SIDE_EFFECT_WAIT)
            await focus.push(firefox)

            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(ws.recv(), timeout=0.3)
            assert srv.server.current_app_id == "firefox"
            assert srv.server.metrics.focus_events_total == switches_before
            assert any(e["type"] == "key" for e in srv.key_sink.events)
