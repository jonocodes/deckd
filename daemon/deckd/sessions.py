"""Connected client sessions, and sending to them."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Callable, Iterator

from aiohttp import WSCloseCode

from . import protocol as p
from .events import DiagnosticEvent

if TYPE_CHECKING:
    from aiohttp import web

    from .decks import Deck
    from .focus import FocusState, SessionView
    from .server import PendingConfirm

# What a send over a socket the client already dropped raises.
SEND_FAILURES = (ConnectionResetError, RuntimeError, ConnectionError)


class Session:
    """Per-WebSocket-connection state."""

    def __init__(self, ws: "web.WebSocketResponse", focus: "FocusState") -> None:
        self.ws = ws
        self._focus = focus
        # ``?deck=<name>`` demo pin.
        self.pinned_deck_id: str | None = None
        # Chrome view pin, set by ``select_view``; per-session because the chrome is per-client.
        self.view: str | None = None
        # ``None`` until ``enable_events``; then an allow-list where empty means every event.
        self.events_enabled: list[str] | None = None
        self.events_unsub: Callable[[], None] | None = None
        self.trace_id: str | None = None
        # Timeouts are cancelled on teardown, so a disconnect mid-confirm drops the action.
        self.pending_confirms: dict[str, "PendingConfirm"] = {}
        # Deck last rendered (``None`` after an error push); app-state snapshots target it.
        self.deck: "Deck | None" = None

    def current_view(self) -> "SessionView":
        return self._focus.view_for(view=self.view, demo_pin=self.pinned_deck_id)

    @property
    def current_deck(self) -> "Deck":
        """The deck this session renders, so its presses hit what it shows."""
        return self.current_view().deck

    @property
    def app_id(self) -> str:
        return self.current_view().app_id

    async def send(self, message: p.ServerMessage) -> None:
        payload = message.model_dump()
        if isinstance(message, p.EventMessage) and self.trace_id:
            payload.setdefault("trace_id", self.trace_id)
        await self.ws.send_json(payload)

    async def send_event(self, event: DiagnosticEvent) -> None:
        """Push a diagnostic event if this session subscribed to it; never raises."""
        if self.events_enabled is None:
            return
        if self.events_enabled and event.name not in self.events_enabled:
            return
        msg = p.EventMessage(
            type="event",
            name=event.name,
            ts=event.ts,
            data=event.data,
            trace_id=event.correlation_id,
        )
        try:
            await self.send(msg)
        except SEND_FAILURES:
            pass


class SessionHub:
    """The set of connected sessions. A session whose send fails during a
    broadcast is dropped, so later broadcasts skip the dead connection."""

    def __init__(self) -> None:
        self._sessions: set[Session] = set()

    def add(self, session: Session) -> None:
        self._sessions.add(session)

    def discard(self, session: Session) -> None:
        self._sessions.discard(session)

    def __len__(self) -> int:
        return len(self._sessions)

    def __iter__(self) -> Iterator[Session]:
        # A snapshot: sends await, and a session can join or leave meanwhile.
        return iter(list(self._sessions))

    async def broadcast(
        self, message: p.ServerMessage, *, to: Callable[[Session], bool] | None = None
    ) -> int:
        """Send to every session ``to`` accepts (default all); return how many received it."""
        sent = 0
        for session in self:
            if to is not None and not to(session):
                continue
            try:
                await session.send(message)
            except SEND_FAILURES:
                self._sessions.discard(session)
            else:
                sent += 1
        return sent

    def rendered_decks(self) -> list["Deck"]:
        """Each session's last-rendered deck; may repeat a deck."""
        return [s.deck for s in self._sessions if s.deck is not None]

    def rename_pin(self, old_id: str, new_id: str) -> None:
        for session in self._sessions:
            if session.pinned_deck_id == old_id:
                session.pinned_deck_id = new_id

    async def close_all(self, message: bytes) -> None:
        await asyncio.gather(
            *(s.ws.close(code=WSCloseCode.GOING_AWAY, message=message) for s in self),
            return_exceptions=True,
        )


def viewing(deck_id: str) -> Callable[[Session], bool]:
    """A :meth:`SessionHub.broadcast` filter for sessions rendering ``deck_id``."""
    return lambda s: s.deck is not None and s.deck.id == deck_id
