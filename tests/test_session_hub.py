"""``SessionHub`` and ``Session`` against a fake socket: no aiohttp server."""

from __future__ import annotations

from aiohttp import WSCloseCode

from deckd import protocol as p
from deckd.decks import Deck, DeckStore
from deckd.events import DiagnosticEvent
from deckd.focus import FocusState
from deckd.sessions import Session, SessionHub, viewing


class FakeWs:
    def __init__(self, *, fail: BaseException | None = None) -> None:
        self.sent: list[dict] = []
        self.closed: list[tuple[int, bytes]] = []
        self._fail = fail

    async def send_json(self, payload: dict) -> None:
        if self._fail is not None:
            raise self._fail
        self.sent.append(payload)

    async def close(self, *, code: int, message: bytes) -> None:
        self.closed.append((code, message))
        if self._fail is not None:
            raise self._fail


def _deck(deck_id: str) -> Deck:
    return Deck.model_validate({"id": deck_id, "match": [deck_id], "widgets": []})


FOCUS = FocusState(DeckStore([_deck("default"), _deck("firefox")]), own_port=lambda: 0)
PONG = p.PongMessage(type="pong")


def _session(*, fail: BaseException | None = None, deck: str | None = None) -> tuple[Session, FakeWs]:
    ws = FakeWs(fail=fail)
    session = Session(ws, FOCUS)  # type: ignore[arg-type]
    session.deck = _deck(deck) if deck else None
    return session, ws


async def test_broadcast_reaches_every_session_and_counts_them() -> None:
    hub = SessionHub()
    (a, ws_a), (b, ws_b) = _session(), _session()
    hub.add(a)
    hub.add(b)
    assert await hub.broadcast(PONG) == 2
    assert ws_a.sent == ws_b.sent == [{"type": "pong"}]


async def test_a_dead_session_is_dropped_and_not_counted() -> None:
    hub = SessionHub()
    live, ws = _session()
    for exc in (ConnectionResetError(), RuntimeError("closing"), ConnectionError()):
        hub.add(_session(fail=exc)[0])
    hub.add(live)
    assert await hub.broadcast(PONG) == 1
    assert len(hub) == 1
    assert await hub.broadcast(PONG) == 1
    assert len(ws.sent) == 2


async def test_viewing_targets_only_sessions_rendering_that_deck() -> None:
    hub = SessionHub()
    ff, ws_ff = _session(deck="firefox")
    other, ws_other = _session(deck="default")
    errored, ws_err = _session(deck=None)
    for s in (ff, other, errored):
        hub.add(s)
    assert await hub.broadcast(PONG, to=viewing("firefox")) == 1
    assert ws_ff.sent and not ws_other.sent and not ws_err.sent
    assert await hub.broadcast(PONG, to=viewing("nobody")) == 0


async def test_rendered_decks_skip_sessions_in_the_error_state() -> None:
    hub = SessionHub()
    hub.add(_session(deck="firefox")[0])
    hub.add(_session(deck=None)[0])
    assert [d.id for d in hub.rendered_decks()] == ["firefox"]


def test_rename_pin_moves_only_matching_pins() -> None:
    hub = SessionHub()
    pinned, _ = _session()
    pinned.pinned_deck_id = "firefox"
    other, _ = _session()
    other.pinned_deck_id = "default"
    hub.add(pinned)
    hub.add(other)
    hub.rename_pin("firefox", "browser")
    assert (pinned.pinned_deck_id, other.pinned_deck_id) == ("browser", "default")


async def test_close_all_closes_every_socket_even_if_one_fails() -> None:
    hub = SessionHub()
    a, ws_a = _session(fail=ConnectionResetError())
    b, ws_b = _session()
    hub.add(a)
    hub.add(b)
    await hub.close_all(b"bye")
    assert ws_a.closed == ws_b.closed == [(WSCloseCode.GOING_AWAY, b"bye")]


def test_a_session_follows_its_own_pins() -> None:
    session, _ = _session()
    assert session.current_deck.id == "default"
    session.pinned_deck_id = "firefox"
    assert (session.current_deck.id, session.app_id) == ("firefox", "firefox")


async def test_events_reach_only_subscribed_sessions() -> None:
    session, ws = _session()
    event = DiagnosticEvent(name="focus_change", ts=1.0, data={}, correlation_id="c1")
    await session.send_event(event)
    assert ws.sent == []
    session.events_enabled = ["action"]
    await session.send_event(event)
    assert ws.sent == []
    session.events_enabled = []
    await session.send_event(event)
    assert ws.sent[0]["name"] == "focus_change"
    assert ws.sent[0]["trace_id"] == "c1"


async def test_send_event_never_raises_on_a_dead_socket() -> None:
    session, _ = _session(fail=ConnectionResetError())
    session.events_enabled = []
    await session.send_event(DiagnosticEvent(name="x", ts=0.0, data={}))
