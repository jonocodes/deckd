from __future__ import annotations

import asyncio
import json

import pytest
import websockets

from conftest import ServerHandle


async def _first_frame(ws: websockets.WebSocketClientProtocol) -> dict:
    raw = await asyncio.wait_for(ws.recv(), timeout=2)
    return json.loads(raw)


@pytest.fixture
async def srv_with_focus(monkeypatch):
    from aiohttp.test_utils import TestServer
    from conftest import (
        FakeDbusBusFactory,
        FakeFocusBackend,
        FakePointerSink,
        FakeScrollSink,
        DECKS_DIR,
    )
    from deckd.input import ScrollController
    from deckd.server import Server

    import deckd.actions as actions_mod

    called: list[tuple[str, str]] = []

    async def fake_shell(cmd: str) -> None:
        called.append(("shell", cmd))

    async def fake_terminal(target: bool | str = True) -> None:
        called.append(("terminal", str(target)))

    monkeypatch.setattr(actions_mod, "_run_shell", fake_shell)
    monkeypatch.setattr(actions_mod, "run_terminal", fake_terminal)

    backend = FakeFocusBackend()
    server = Server(
        decks_dir=DECKS_DIR,
        host="127.0.0.1",
        port=0,
        scroll=ScrollController(FakeScrollSink()),
        key_sink=FakePointerSink(),
        dbus_bus_factory=FakeDbusBusFactory(),
        focus_backend=backend,
    )
    server.start_focus_watcher()
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    handle = ServerHandle(
        server=server,
        scroll_sink=FakeScrollSink(),
        key_sink=FakePointerSink(),
        called=called,
        port=ts.port or 0,
        dbus_buses=[],
        dbus_calls=[],
    )
    try:
        yield handle, backend
    finally:
        await ts.close()
        await server.scroll.close()


async def test_enable_events_receives_focus_change(srv_with_focus) -> None:
    from deckd.platform import AppInfo

    srv, backend = srv_with_focus
    async with websockets.connect(srv.ws_url) as ws:
        await _first_frame(ws)
        await ws.send(json.dumps({"type": "enable_events"}))
        # Let the dispatcher subscribe the session before the push fires.
        await asyncio.sleep(0.05)
        await backend.push(AppInfo(app_id="firefox", wm_class="firefox"))
        deadline = asyncio.get_event_loop().time() + 2.0
        saw_event = False
        while asyncio.get_event_loop().time() < deadline and not saw_event:
            raw = await asyncio.wait_for(ws.recv(), timeout=1)
            data = json.loads(raw)
            if data.get("type") == "event" and data["name"] == "focus_change":
                assert data["data"]["app_id"] == "firefox"
                assert data["data"]["new_deck_id"] == "firefox"
                assert "ts" in data
                saw_event = True
        assert saw_event, "expected a focus_change event within 2s"


async def test_disable_events_silences_stream(srv_with_focus) -> None:
    from deckd.platform import AppInfo

    srv, backend = srv_with_focus
    async with websockets.connect(srv.ws_url) as ws:
        await _first_frame(ws)
        await ws.send(json.dumps({"type": "enable_events"}))
        await ws.send(json.dumps({"type": "disable_events"}))
        await asyncio.sleep(0.05)
        await backend.push(AppInfo(app_id="firefox", wm_class="firefox"))
        # The focus change still pushes a deck; drain it.
        await asyncio.wait_for(ws.recv(), timeout=1)
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(ws.recv(), timeout=0.5)


async def test_enable_events_with_allow_list(srv_with_focus) -> None:
    from deckd.platform import AppInfo

    srv, backend = srv_with_focus
    async with websockets.connect(srv.ws_url) as ws:
        await _first_frame(ws)
        await ws.send(
            json.dumps({"type": "enable_events", "events": ["deck_reload"]})
        )
        await asyncio.sleep(0.05)
        await backend.push(AppInfo(app_id="firefox", wm_class="firefox"))
        # Drain the deck push; focus_change is not on the allow-list.
        await asyncio.wait_for(ws.recv(), timeout=1)
        import aiohttp

        async with aiohttp.ClientSession() as http:
            await http.post(f"{srv.http_url}/reload")
        deadline = asyncio.get_event_loop().time() + 2.0
        saw = False
        while asyncio.get_event_loop().time() < deadline and not saw:
            raw = await asyncio.wait_for(ws.recv(), timeout=1)
            data = json.loads(raw)
            if data.get("type") == "event" and data["name"] == "deck_reload":
                saw = True
        assert saw, "expected a deck_reload event after /reload"


async def test_event_carries_trace_id(srv: ServerHandle) -> None:
    from deckd.events import DiagnosticEvent, correlation_id_var
    from deckd.mpris import FakeMprisBackend
    from deckd.media import MediaState

    fake = FakeMprisBackend(states={"vlc": MediaState(available=True)})
    srv.server.mpris = fake
    fake.set_diagnostic_listener(srv.server._on_mpris_diagnostic_event)

    async with websockets.connect(srv.ws_url) as ws:
        await _first_frame(ws)
        await ws.send(
            json.dumps(
                {"type": "enable_events", "events": ["player_added"]}
            )
        )
        # Let the dispatcher register the session's subscriber.
        await asyncio.sleep(0.05)
        token = correlation_id_var.set("trace-abc")
        try:
            await srv.server.events.emit(
                DiagnosticEvent(
                    name="player_added",
                    ts=0.0,
                    data={"row_id": "vlc"},
                    correlation_id="trace-abc",
                )
            )
        finally:
            correlation_id_var.reset(token)
        deadline = asyncio.get_event_loop().time() + 2.0
        saw_event = False
        while asyncio.get_event_loop().time() < deadline and not saw_event:
            raw = await asyncio.wait_for(ws.recv(), timeout=1)
            data = json.loads(raw)
            if data.get("type") == "event" and data["name"] == "player_added":
                assert data.get("trace_id") == "trace-abc"
                saw_event = True
        assert saw_event


async def test_unknown_event_is_ignored_by_other_clients(srv_with_focus) -> None:
    from deckd.platform import AppInfo

    srv, backend = srv_with_focus
    async with websockets.connect(srv.ws_url) as ws_a, websockets.connect(
        srv.ws_url
    ) as ws_b:
        await _first_frame(ws_a)
        await _first_frame(ws_b)
        await ws_a.send(json.dumps({"type": "enable_events"}))
        await asyncio.sleep(0.05)
        await backend.push(AppInfo(app_id="firefox", wm_class="firefox"))
        # Both sessions get the deck push; ws_a also gets the event.
        await asyncio.wait_for(ws_b.recv(), timeout=1)
        deadline = asyncio.get_event_loop().time() + 1.0
        while asyncio.get_event_loop().time() < deadline:
            try:
                raw = await asyncio.wait_for(ws_a.recv(), timeout=0.2)
                json.loads(raw)
            except asyncio.TimeoutError:
                break
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(ws_b.recv(), timeout=0.5)


async def test_session_trace_id_is_set_on_connect(srv: ServerHandle) -> None:
    async with websockets.connect(srv.ws_url) as ws:
        await _first_frame(ws)
        sessions = list(srv.server._sessions)
        assert len(sessions) == 1
        assert sessions[0].trace_id
        assert len(sessions[0].trace_id) == 12


async def test_session_trace_id_respects_hello_field(srv: ServerHandle) -> None:
    """On a no-auth server the hello arrives after the initial push, so the
    dispatcher re-stamps the session's trace id."""
    async with websockets.connect(srv.ws_url) as ws:
        await _first_frame(ws)
        await ws.send(json.dumps({"type": "hello", "client": "test", "trace": "abc"}))
        # Let the dispatcher handle the hello.
        await asyncio.sleep(0.05)
        sessions = list(srv.server._sessions)
        assert sessions[0].trace_id == "abc"


async def test_mpris_diagnostic_listener_emits_event(srv: ServerHandle) -> None:
    from deckd.events import EventBus
    from deckd.media import MediaState
    from deckd.mpris import FakeMprisBackend

    fake = FakeMprisBackend(states={"vlc": MediaState(available=True)})
    srv.server.mpris = fake
    fake.set_diagnostic_listener(srv.server._on_mpris_diagnostic_event)

    bus: EventBus = srv.server.events
    seen: list[dict] = []

    async def _capture(event) -> None:
        seen.append({"name": event.name, "data": event.data})

    unsubscribe = bus.subscribe(_capture)
    try:
        srv.server._on_mpris_diagnostic_event(
            "player_added", "vlc", {"playing": True}
        )
        # The emit is scheduled as a task.
        for _ in range(20):
            await asyncio.sleep(0.01)
            if seen:
                break
    finally:
        unsubscribe()

    assert seen, "expected an mpris event after _on_mpris_diagnostic_event"
    evt = seen[0]
    assert evt["name"] == "mpris"
    assert evt["data"]["kind"] == "player_added"
    assert evt["data"]["row_id"] == "vlc"
    assert evt["data"]["playing"] is True
    # The ring buffer behind ``/mpris/events/recent`` still records it.
    assert len(srv.server.mpris_events.snapshot()) == 1