"""Diagnostic event bus, plus the per-task correlation id that logs, metrics and events read."""
from __future__ import annotations

import contextlib
import contextvars
import dataclasses
import logging
import uuid
from typing import Any, AsyncIterator, Awaitable, Callable

from .tasks import TaskSet

log = logging.getLogger("deckd.events")

correlation_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "deckd_correlation_id", default=None
)


def new_correlation_id() -> str:
    return uuid.uuid4().hex[:12]


@contextlib.contextmanager
def correlation_scope(value: str | None):
    token = correlation_id_var.set(value)
    try:
        yield value
    finally:
        correlation_id_var.reset(token)


def current_correlation_id() -> str | None:
    return correlation_id_var.get()


@dataclasses.dataclass(frozen=True)
class DiagnosticEvent:
    """Mirrors ``EventMessage`` in ``protocol.py``.

    Redacted by design: never the password, raw injected input or URL
    payloads — only IDs and small scalars.
    """

    name: str
    ts: float
    data: dict[str, Any]
    correlation_id: str | None = None

    def to_wire(self) -> dict[str, Any]:
        payload = {
            "type": "event",
            "name": self.name,
            "ts": self.ts,
            "data": self.data,
        }
        if self.correlation_id is not None:
            payload["trace_id"] = self.correlation_id
        return payload


Subscriber = Callable[[DiagnosticEvent], Awaitable[None]]


class EventBus:
    """Single asyncio loop, so no locks."""

    def __init__(self) -> None:
        self._subscribers: list[Subscriber] = []
        self._tasks = TaskSet(log)

    def subscribe(self, subscriber: Subscriber) -> Callable[[], None]:
        self._subscribers.append(subscriber)

        def _unsub() -> None:
            try:
                self._subscribers.remove(subscriber)
            except ValueError:
                pass

        return _unsub

    async def emit(self, event: DiagnosticEvent) -> None:
        # Snapshot: a subscriber may unsubscribe mid-emit. One task each, so a
        # WebSocket send stuck on backpressure can't delay every other session.
        for sub in list(self._subscribers):
            try:
                self._tasks.spawn(sub(event))
            except Exception as exc:  # don't let one bad subscriber kill the bus
                log.warning("event subscriber failed: %s", exc)