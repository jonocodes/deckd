from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestServer

from deckd.platform import PlatformBackend, SessionState, UnimplementedCapability
from deckd.platform_gnome import GnomeShellFocusBackend

from conftest import DECKS_DIR, make_test_server


class FakeLink:
    """Stands in for one bus connection. ``scripted`` maps a member to its
    reply value, or to ``FAIL``; an unscripted call raises, which is the
    "not on the bus" failure the watcher has to survive."""

    def __init__(self, scripted: dict[str, object]) -> None:
        self.scripted = scripted

    async def call(self, destination, path, interface, member, signature="", body=()):
        key = body[-1] if member == "Get" else member
        if key not in self.scripted:
            raise RuntimeError(f"unexpected call: {interface}.{member} {body}")
        reply = self.scripted[key]
        if reply == "FAIL":
            raise RuntimeError("bus unreachable")
        # login1's LockedHint arrives as a variant.
        return [SimpleNamespace(value=reply) if member == "Get" else reply]

    def close(self) -> None:
        pass


class FakeBusBackend(GnomeShellFocusBackend):
    def __init__(self) -> None:
        super().__init__()
        self._session = FakeLink({"GetActive": False})  # type: ignore[assignment]
        self._system = FakeLink({})  # type: ignore[assignment]

    def script(self, *, GetActive: object = False, LockedHint: object = None) -> None:
        self._session.scripted = {"GetActive": GetActive}
        self._system.scripted = {} if LockedHint is None else {"LockedHint": LockedHint}


@pytest.fixture
def fake_bus():
    return FakeBusBackend()


async def test_default_backend_refuses_session_state() -> None:
    with pytest.raises(UnimplementedCapability):
        async for _ in PlatformBackend().watch_session_state():
            pass


async def test_gnome_session_state_once(fake_bus) -> None:
    state = await fake_bus._session_state_once()
    assert state == SessionState(locked=False, blanked=False)


async def test_gnome_blank_without_lock(fake_bus) -> None:
    """A single boolean would gate input on every screen blank and forfeit
    wake-from-phone."""
    fake_bus.script(GetActive=True, LockedHint=False)
    state = await fake_bus._session_state_once()
    assert state.blanked is True
    assert state.locked is False


async def test_gnome_locked(fake_bus) -> None:
    fake_bus.script(GetActive=True, LockedHint=True)
    state = await fake_bus._session_state_once()
    assert state.locked is True
    assert state.blanked is True


async def test_gnome_login1_failure_degrades_to_unlocked(fake_bus) -> None:
    """login1 unreachable → the lock half stays false, never an error."""
    fake_bus.script(GetActive=False)
    state = await fake_bus._session_state_once()
    assert state.locked is False


async def test_gnome_login1_failure_warns_once(fake_bus, caplog) -> None:
    """The warning is the only sign the lock gate is off; once, not every poll."""
    fake_bus.script(GetActive=False)
    with caplog.at_level("WARNING", logger="deckd.platform_gnome"):
        for _ in range(3):
            await fake_bus._session_state_once()
    assert len(caplog.records) == 1
    assert "LockedHint" in caplog.records[0].message


async def test_gnome_login1_warning_rearms_after_a_good_read(fake_bus, caplog) -> None:
    """A startup blip must not spend the only warning a later outage gets."""
    with caplog.at_level("WARNING", logger="deckd.platform_gnome"):
        fake_bus.script(GetActive=False)
        await fake_bus._session_state_once()
        fake_bus.script(GetActive=False, LockedHint=False)
        await fake_bus._session_state_once()
        fake_bus.script(GetActive=False)
        await fake_bus._session_state_once()
    assert len(caplog.records) == 2


async def test_gnome_non_boolean_reply_is_an_error(fake_bus) -> None:
    fake_bus.script(GetActive="yes")
    with pytest.raises(RuntimeError):
        await fake_bus._session_state_once()


async def test_gnome_screensaver_failure_survives(fake_bus) -> None:
    """No org.gnome.ScreenSaver on the bus → the probe raises, but the
    *watcher* keeps polling (failure model of every other watcher here:
    log once, sleep through, keep going)."""
    fake_bus.script(GetActive="FAIL")
    with pytest.raises(RuntimeError):
        await fake_bus._session_state_once()
    gen = fake_bus.watch_session_state(interval_s=0.01)
    # The broken tick is swallowed (yields nothing); the first real
    # snapshot arrives when the bus starts answering.
    fake_bus.script(GetActive=True, LockedHint=False)
    state = await gen.__anext__()
    assert state.blanked is True and state.locked is False


async def test_watch_session_state_yields_transitions(fake_bus) -> None:
    gen = fake_bus.watch_session_state(interval_s=0.01)
    first = await gen.__anext__()
    assert first == SessionState(locked=False, blanked=False)
    # Flip blanked on the bus (auto-lock off: blank, not locked)…
    fake_bus.script(GetActive=True, LockedHint=False)
    transition = await gen.__anext__()
    assert transition.blanked is True and transition.locked is False
    # …and lock it later.
    fake_bus.script(GetActive=True, LockedHint=True)
    transition = await gen.__anext__()
    assert transition.locked is True


def test_gnome_capabilities_advertise_both_session_flags() -> None:
    caps = GnomeShellFocusBackend().capabilities()
    assert {"session_lock", "session_blank"} <= caps


def test_base_backend_does_not_advertise_session_flags() -> None:
    caps = PlatformBackend().capabilities()
    assert "session_lock" not in caps
    assert "session_blank" not in caps


@asynccontextmanager
async def _boot_server(locked_backend=True, **kwargs):
    server, _, _, _ = make_test_server(decks_dir=DECKS_DIR, **kwargs)
    # A session-state-capable backend so the connect snapshot is live
    # (mirrors GNOME in production; a caps-less fake produces NO state
    # frame at all — see `test_no_capability_no_state_frame`).
    if locked_backend:
        server.focus_backend = SimpleNamespace(
            capabilities=lambda: frozenset({"watch_active_app", "session_lock", "session_blank"}),
        )
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        yield server, ts.port
    finally:
        await ts.close()


@asynccontextmanager
async def _connect(port: int):
    import websockets as _ws

    async with _ws.connect(f"ws://127.0.0.1:{port}/ws") as ws:
        deck = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
        state = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
        yield ws, deck, state


@asynccontextmanager
async def _ws_session(srv):
    import websockets as _ws

    async with _ws.connect(srv.ws_url) as ws:
        deck = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
        yield ws, deck


async def test_state_snapshot_on_connect() -> None:
    async with _boot_server() as (server, port):
        server.screen.locked = True
        async with _connect(port) as (_, deck, state):
            pass
        assert deck["type"] == "deck"
        assert state == {"type": "state", "locked": True, "blanked": False}


async def test_no_capability_no_state_frame() -> None:
    """A client that never receives ``state`` can never strand itself in a
    lock view."""
    async with _boot_server(locked_backend=False) as (server, port):
        import websockets as _ws

        async with _ws.connect(f"ws://127.0.0.1:{port}/ws") as ws:
            deck = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
            try:
                frame = json.loads(await asyncio.wait_for(ws.recv(), timeout=0.25))
            except TimeoutError:
                return
            assert frame["type"] != "state"


ORNAMENT_WAIT = 0.05


async def _recv(ws, timeout: float = 2.0) -> dict:
    return json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))


async def test_press_refused_while_locked(srv) -> None:
    async with _ws_session(srv) as (ws, _):
        srv.server.screen.locked = True
        await ws.send(json.dumps({"type": "press", "id": "open-url"}))
        reply = await _recv(ws)
        await asyncio.sleep(ORNAMENT_WAIT)
    assert reply == {"type": "error", "reason": "screen_locked", "detail": None}
    assert not any(kind == "shell" for kind, _ in srv.called)


async def test_press_allowed_while_unlocked(srv) -> None:
    async with _ws_session(srv) as (ws, _):
        await ws.send(json.dumps({"type": "press", "id": "open-url"}))
        await asyncio.sleep(ORNAMENT_WAIT)
    assert any(kind == "shell" for kind, _ in srv.called)


async def test_allow_while_locked_opt_out(srv) -> None:
    srv.server.screen.allow_while_locked = True
    srv.server.screen.locked = True
    async with _ws_session(srv) as (ws, _):
        await ws.send(json.dumps({"type": "press", "id": "open-url"}))
        await asyncio.sleep(ORNAMENT_WAIT)
    assert any(kind == "shell" for kind, _ in srv.called)


async def test_key_type_gated_while_locked(srv) -> None:
    async with _ws_session(srv) as (ws, _):
        srv.server.screen.locked = True
        await ws.send(json.dumps({"type": "key", "combo": "ctrl+l"}))
        reply = await _recv(ws)
        await ws.send(json.dumps({"type": "type", "text": "hi"}))
        await _recv(ws)
        await ws.send(json.dumps({"type": "pad", "id": "x", "dx": 5, "dy": 0}))
        await ws.send(json.dumps({"type": "jog", "id": "x", "delta": 3}))
        await asyncio.sleep(ORNAMENT_WAIT)
    assert reply == {"type": "error", "reason": "screen_locked", "detail": None}
    assert srv.key_sink.events == []
    assert srv.scroll_sink.deltas == []


async def test_key_type_runs_while_unlocked(srv) -> None:
    async with _ws_session(srv) as (ws, _):
        await ws.send(json.dumps({"type": "key", "combo": "ctrl+t"}))
        await asyncio.sleep(ORNAMENT_WAIT)
    assert srv.key_sink.events


async def test_raise_window_gated_while_locked(srv) -> None:
    async with _ws_session(srv) as (ws, _):
        srv.server.screen.locked = True
        await ws.send(json.dumps({"type": "raise_window", "window_id": "42"}))
        reply = await _recv(ws)
        await asyncio.sleep(ORNAMENT_WAIT)
    assert reply == {"type": "error", "reason": "screen_locked", "detail": None}


async def test_press_refusal_recorded_in_recent_actions(srv) -> None:
    async with _ws_session(srv) as (ws, _):
        srv.server.screen.locked = True
        await ws.send(json.dumps({"type": "press", "id": "open-url"}))
        await _recv(ws)
        await asyncio.sleep(ORNAMENT_WAIT)
    assert "lock_dropped" in {r.outcome for r in srv.server.recent_actions.snapshot()}


async def test_transition_broadcast_reaches_session(srv) -> None:
    from deckd.platform import SessionState as _SS

    async with _ws_session(srv) as (ws, _):
        await srv.server._on_session_state(_SS(locked=True, blanked=False))
        frame = await _recv(ws)
        assert frame == {"type": "state", "locked": True, "blanked": False}
        # Identical push is deduped, a transition re-fires.
        await srv.server._on_session_state(_SS(locked=True, blanked=False))
        await srv.server._on_session_state(_SS(locked=False, blanked=True))
        frame = await _recv(ws)
        assert frame["locked"] is False and frame["blanked"] is True


async def test_watcher_broadcast_and_capability_refusal(srv) -> None:
    srv.server._last = None
    assert srv.server.start_session_state_watcher() is None


from deckd.platform_macos import (  # noqa: E402
    MacFocusBackend,
    _read_session_state,
    _session_state_from_cg,
)

# The keys a live, unlocked session dict carries (trimmed). The lock key
# is *absent* while unlocked; it appears as True under the lock screen.
_MAC_UNLOCKED = {"kCGSSessionOnConsoleKey": True, "kCGSessionLoginDoneKey": True}
_MAC_LOCKED = {**_MAC_UNLOCKED, "CGSSessionScreenIsLocked": True}


@pytest.mark.parametrize(
    ("session", "asleep", "expected"),
    [
        (_MAC_UNLOCKED, [False], SessionState(locked=False, blanked=False)),
        (_MAC_LOCKED, [False], SessionState(locked=True, blanked=False)),
        # Captured live: locked Mac, display asleep.
        (_MAC_LOCKED, [True], SessionState(locked=True, blanked=True)),
        # Display sleep with "require password" delayed: asleep, not locked.
        (_MAC_UNLOCKED, [True], SessionState(locked=False, blanked=True)),
        # One of two displays still awake: the session is still on a screen.
        (_MAC_UNLOCKED, [True, False], SessionState(locked=False, blanked=False)),
        # Headless (no online displays): nothing to observe, never blanked.
        (_MAC_UNLOCKED, [], SessionState(locked=False, blanked=False)),
        # Fast user switch: another user at the console gates like a lock.
        ({"kCGSSessionOnConsoleKey": False}, [False], SessionState(locked=True)),
        # Missing keys never lock (absence is "can't tell", not "locked").
        ({}, [False], SessionState()),
        ({"CGSSessionScreenIsLocked": False}, [False], SessionState()),
    ],
)
def test_mac_session_state_from_cg(session, asleep, expected) -> None:
    assert _session_state_from_cg(session, asleep) == expected


class _FakeSessionQuartz:

    def __init__(self) -> None:
        self.session: dict | None = dict(_MAC_UNLOCKED)
        self.displays: dict[int, bool] = {1: False}
        self.list_err = 0
        self.reads = 0

    def CGSessionCopyCurrentDictionary(self):
        self.reads += 1
        return self.session

    def CGGetOnlineDisplayList(self, max_displays, _ids, _count):
        ids = tuple(self.displays)[:max_displays]
        return self.list_err, ids, len(ids)

    def CGDisplayIsAsleep(self, display_id):
        return int(self.displays[display_id])


def test_mac_read_session_state_walks_every_online_display() -> None:
    q = _FakeSessionQuartz()
    q.displays = {1: True, 2: True}
    assert _read_session_state(q) == SessionState(locked=False, blanked=True)
    q.displays[2] = False
    assert _read_session_state(q).blanked is False


@pytest.mark.parametrize("broken", ["no_session", "display_list_error"])
def test_mac_read_session_state_raises_when_unobservable(broken) -> None:
    q = _FakeSessionQuartz()
    if broken == "no_session":
        q.session = None
    else:
        q.list_err = 1001
    with pytest.raises(RuntimeError):
        _read_session_state(q)


@pytest.fixture
def fake_mac_quartz(monkeypatch):
    q = _FakeSessionQuartz()
    monkeypatch.setattr(MacFocusBackend, "_quartz", staticmethod(lambda: q))
    return q


async def test_mac_watch_session_state_dedupes_and_yields_transitions(
    fake_mac_quartz,
) -> None:
    q = fake_mac_quartz
    gen = MacFocusBackend().watch_session_state(interval_s=0.01)
    assert await gen.__anext__() == SessionState()
    reads_at_first = q.reads
    # Lock: the next yield is the transition, however many identical
    # polls ran in between (they're deduped, not re-yielded).
    q.session = dict(_MAC_LOCKED)
    assert await gen.__anext__() == SessionState(locked=True, blanked=False)
    q.displays = {1: True}
    assert await gen.__anext__() == SessionState(locked=True, blanked=True)
    q.session, q.displays = dict(_MAC_UNLOCKED), {1: False}
    assert await gen.__anext__() == SessionState()
    assert q.reads > reads_at_first + 2
    await gen.aclose()


async def test_mac_watch_session_state_survives_failures_and_warns_once(
    fake_mac_quartz, caplog,
) -> None:
    q = fake_mac_quartz
    q.session = None  # no window-server session (e.g. started over ssh)
    gen = MacFocusBackend().watch_session_state(interval_s=0.01)
    task = asyncio.ensure_future(gen.__anext__())
    with caplog.at_level("DEBUG", logger="deckd.platform_macos"):
        while q.reads < 4:
            await asyncio.sleep(0.01)
        assert not task.done()  # failures yield nothing (no lock-view strand)
        q.session = dict(_MAC_LOCKED)
        assert await task == SessionState(locked=True)
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1 and "session-state" in warnings[0].getMessage()
    await gen.aclose()


def test_mac_capabilities_advertise_both_session_flags() -> None:
    assert {"session_lock", "session_blank"} <= MacFocusBackend().capabilities()
