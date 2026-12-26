"""``MeterFeed`` and ``run_pump`` against fake sessions and a fake sensor
manager: no aiohttp server."""

from __future__ import annotations

import asyncio
import logging

import pytest

from deckd import protocol as p
from deckd.decks import Deck
from deckd.meters import MeterFeed
from deckd.platform import SensorReading
from deckd.sessions import SessionHub
from deckd.tasks import run_pump


class FakeSensors:
    def __init__(self, *names: str) -> None:
        self.sources = list(names)
        self.readings: dict[str, SensorReading] = {}
        self.calls: list[tuple[str, str]] = []

    def has(self, name: str) -> bool:
        return name in self.sources

    def latest(self, name: str) -> SensorReading | None:
        return self.readings.get(name)

    def subscribe(self, name: str) -> None:
        self.calls.append(("subscribe", name))

    def unsubscribe(self, name: str) -> None:
        self.calls.append(("unsubscribe", name))


class FakeSession:
    def __init__(self, deck: Deck | None) -> None:
        self.deck = deck
        self.sent: list[p.ServerMessage] = []

    async def send(self, message: p.ServerMessage) -> None:
        self.sent.append(message)


def _deck(deck_id: str, *widgets: dict) -> Deck:
    return Deck.model_validate({"id": deck_id, "match": [deck_id], "widgets": list(widgets)})


CPU = {"id": "cpu", "kind": "meter", "source": "cpu_percent"}
STATS = {
    "id": "box",
    "kind": "stats",
    "metrics": [{"source": "mem_percent"}, {"source": "typo"}],
}


def _feed(on_screen: list[Deck], sensors: FakeSensors, hub: SessionHub | None = None) -> MeterFeed:
    return MeterFeed(sensors, hub if hub is not None else SessionHub(), lambda: list(on_screen))  # type: ignore[arg-type]


def test_sync_subscribes_to_what_the_on_screen_decks_show() -> None:
    sensors = FakeSensors("cpu_percent", "mem_percent")
    on_screen = [_deck("a", CPU, STATS)]
    feed = _feed(on_screen, sensors)
    feed.sync()
    assert feed.subscribed == {"cpu_percent", "mem_percent"}
    assert sorted(sensors.calls) == [("subscribe", "cpu_percent"), ("subscribe", "mem_percent")]


def test_sync_is_idempotent_and_releases_what_left_the_screen() -> None:
    sensors = FakeSensors("cpu_percent", "mem_percent")
    on_screen = [_deck("a", CPU, STATS)]
    feed = _feed(on_screen, sensors)
    feed.sync()
    feed.sync()
    on_screen[:] = [_deck("b", CPU)]
    sensors.calls.clear()
    feed.sync()
    assert sensors.calls == [("unsubscribe", "mem_percent")]
    assert feed.subscribed == {"cpu_percent"}


async def test_snapshot_sends_the_latest_reading_for_each_meter() -> None:
    sensors = FakeSensors("cpu_percent", "mem_percent")
    sensors.readings["cpu_percent"] = SensorReading(source="cpu_percent", value=12.0, unit="%")
    deck = _deck("a", CPU, STATS)
    session = FakeSession(deck)
    await _feed([deck], sensors).send_snapshot(session, deck)  # type: ignore[arg-type]
    assert [(m.id, m.value) for m in session.sent] == [("cpu", 12.0)]  # type: ignore[union-attr]


async def test_the_pump_pushes_changes_only_to_sessions_showing_the_meter() -> None:
    sensors = FakeSensors("cpu_percent")
    deck = _deck("a", CPU)
    hub = SessionHub()
    viewer, other = FakeSession(deck), FakeSession(_deck("b"))
    hub.add(viewer)  # type: ignore[arg-type]
    hub.add(other)  # type: ignore[arg-type]
    feed = _feed([deck], sensors, hub)
    feed.INTERVAL_S = 0.001
    feed.sync()
    sensors.readings["cpu_percent"] = SensorReading(source="cpu_percent", value=1.0, unit="%")
    pump = asyncio.create_task(feed.run())
    try:
        await asyncio.sleep(0.02)
        sensors.readings["cpu_percent"] = SensorReading(source="cpu_percent", value=2.0, unit="%")
        await asyncio.sleep(0.02)
    finally:
        pump.cancel()
        await pump
    assert [m.value for m in viewer.sent] == [1.0, 2.0]  # type: ignore[union-attr]
    assert other.sent == []


async def test_the_pump_holds_a_value_nobody_received() -> None:
    sensors = FakeSensors("cpu_percent")
    deck = _deck("a", CPU)
    hub = SessionHub()
    feed = _feed([deck], sensors, hub)
    feed.INTERVAL_S = 0.001
    feed.sync()
    sensors.readings["cpu_percent"] = SensorReading(source="cpu_percent", value=5.0, unit="%")
    pump = asyncio.create_task(feed.run())
    try:
        await asyncio.sleep(0.01)
        late = FakeSession(deck)
        hub.add(late)  # type: ignore[arg-type]
        await asyncio.sleep(0.02)
    finally:
        pump.cancel()
        await pump
    assert [m.value for m in late.sent] == [5.0]  # type: ignore[union-attr]


async def test_run_pump_backs_off_and_recovers(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="deckd.tasks")
    calls = {"n": 0}

    async def tick() -> None:
        calls["n"] += 1
        if calls["n"] <= 2:
            raise RuntimeError("flaky")

    task = asyncio.create_task(run_pump("test pump", tick, 0.001))
    for _ in range(200):
        if calls["n"] > 3:
            break
        await asyncio.sleep(0.005)
    task.cancel()
    await task
    messages = [r.getMessage() for r in caplog.records]
    assert sum("tick failed" in m for m in messages) == 1
    assert any("recovered after 2 failed ticks" in m for m in messages)
