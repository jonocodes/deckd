"""Live values for meter and stats widgets: which sensors the decks on
screen need, and pushing their readings to the sessions showing them."""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable

from . import protocol as p
from .sessions import SEND_FAILURES, viewing
from .tasks import run_pump

if TYPE_CHECKING:
    from .decks import Deck, Widget
    from .platform import SensorManager, SensorReading
    from .sessions import Session, SessionHub


def widget_sources(widget: "Widget") -> list[str]:
    """Every sensor source a widget displays, in declaration order."""
    if widget.kind == "meter" and widget.source:
        return [widget.source]
    if widget.kind == "stats" and widget.metrics:
        return [m.source for m in widget.metrics if m.source]
    return []


def widget_update_message(widget: "Widget", reading: "SensorReading") -> p.WidgetUpdateMessage:
    return p.WidgetUpdateMessage(
        type="widget_update",
        id=widget.id,
        source=reading.source,
        value=reading.value,
        unit=reading.unit,
        stale=reading.stale,
    )


class MeterFeed:
    """Keeps sensor subscriptions in step with the decks on screen and pumps
    changed readings out. ``on_screen_decks`` is the focus deck first, then
    each session's rendered deck."""

    INTERVAL_S = 0.1

    def __init__(
        self,
        sensors: "SensorManager | None",
        sessions: "SessionHub",
        on_screen_decks: Callable[[], list["Deck"]],
    ) -> None:
        self.sensors = sensors
        self._sessions = sessions
        self._on_screen_decks = on_screen_decks
        # Mirrors the refcounts held on the manager so subscribe and
        # unsubscribe stay balanced across deck changes.
        self._subscribed: set[str] = set()

    @property
    def subscribed(self) -> frozenset[str]:
        return frozenset(self._subscribed)

    def sync(self) -> None:
        """Reconcile manager subscriptions with the on-screen decks; idempotent."""
        manager = self.sensors
        if manager is None:
            return
        wanted = self._active_sources()
        for name in self._subscribed - wanted:
            manager.unsubscribe(name)
        for name in wanted - self._subscribed:
            manager.subscribe(name)
        self._subscribed = wanted

    async def send_snapshot(self, session: "Session", deck: "Deck") -> None:
        """Send the latest reading for each meter on ``deck``.

        The pump only pushes on change, so a new viewer would otherwise sit on
        an empty meter until the value next changes.
        """
        manager = self.sensors
        if manager is None:
            return
        for widget in deck.widgets:
            for name in widget_sources(widget):
                if not manager.has(name):
                    continue
                reading = manager.latest(name)
                if reading is None:
                    continue
                try:
                    await session.send(widget_update_message(widget, reading))
                except SEND_FAILURES:
                    return

    async def run(self) -> None:
        """Push ``widget_update`` frames when a reading or its stale flag changes.

        Keyed per ``(source, deck id, widget id)`` so two decks reusing a widget
        id stay apart.
        """
        manager = self.sensors
        if manager is None:
            return
        # A deck that comes back on screen gets its current values from
        # :meth:`send_snapshot`, so this cache never needs pruning.
        last_pushed: dict[tuple[str, str, str], tuple[float, bool, str]] = {}

        async def tick() -> None:
            # Snapshot: a deck change can drop a source mid-iteration.
            for name in list(self._subscribed):
                reading = manager.latest(name)
                if reading is None:
                    continue
                payload = (reading.value, reading.stale, reading.unit)
                for deck in self._meter_decks():
                    for widget in self._widgets_for_source(deck, name):
                        key = (name, deck.id, widget.id)
                        if last_pushed.get(key) == payload:
                            continue
                        # Cache only once delivered: a tick before any
                        # viewer would otherwise mark the value pushed,
                        # leaving the meter empty until it changes.
                        msg = widget_update_message(widget, reading)
                        if not await self._sessions.broadcast(msg, to=viewing(deck.id)):
                            continue
                        last_pushed[key] = payload

        await run_pump("sensor pump", tick, self.INTERVAL_S)

    def _meter_decks(self) -> list["Deck"]:
        """The on-screen decks de-duplicated by id, focus deck first."""
        decks: dict[str, "Deck"] = {}
        for deck in self._on_screen_decks():
            decks.setdefault(deck.id, deck)
        return list(decks.values())

    @staticmethod
    def _widgets_for_source(deck: "Deck", source: str) -> list["Widget"]:
        return [w for w in deck.widgets if source in widget_sources(w)]

    def _active_sources(self) -> set[str]:
        """Sensors referenced by an on-screen deck.

        Unknown names are skipped, so a YAML typo leaves the meter stale
        instead of crashing the pump.
        """
        sources: set[str] = set()
        manager = self.sensors
        for deck in self._meter_decks():
            for w in deck.widgets:
                for name in widget_sources(w):
                    if manager is None or manager.has(name):
                        sources.add(name)
        return sources
