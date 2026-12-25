from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

import pytest
import websockets
from aiohttp.test_utils import TestServer
from pydantic import ValidationError

from conftest import DECKS_DIR, ServerHandle, make_test_server
from deckd.decks import DeckLoadError
from deckd.platform import SensorManager, SensorReading, SensorSource
from deckd.protocol import WidgetUpdateMessage


class _CpuSource(SensorSource):
    name = "cpu_percent"
    unit = "%"
    interval_s = 0.01

    def __init__(self, initial: float = 42.0) -> None:
        self.value = initial

    def read(self) -> SensorReading:
        return SensorReading(source=self.name, value=self.value, unit=self.unit)


def test_widget_update_message_roundtrips() -> None:
    msg = WidgetUpdateMessage(
        type="widget_update", id="cpu", source="cpu_percent", value=58.4, unit="%"
    )
    data = json.loads(json.dumps(msg.model_dump()))
    assert data["type"] == "widget_update"
    assert data["id"] == "cpu"
    assert data["source"] == "cpu_percent"
    assert data["value"] == 58.4
    assert data["unit"] == "%"
    assert data["stale"] is False


def test_widget_update_message_rejects_unknown_type() -> None:
    with pytest.raises(ValidationError):
        WidgetUpdateMessage(type="nope", id="x", source="s", value=0, unit="")  # type: ignore[arg-type]


def test_widget_update_message_default_stale_false() -> None:
    msg = WidgetUpdateMessage(type="widget_update", id="x", source="s", value=0, unit="")
    assert msg.stale is False


def test_meter_widget_loads_with_source() -> None:
    from deckd.decks import load_deck

    yaml = """
match:
  - default
widgets:
  - id: cpu
    kind: meter
    source: cpu_percent
    min: 0
    max: 100
"""
    p = Path("/tmp/_meter_deck.yaml")
    p.write_text(yaml)
    try:
        deck = load_deck(p)
        w = deck.widgets[0]
        assert w.kind == "meter"
        assert w.source == "cpu_percent"
        assert w.min == 0
        assert w.max == 100
    finally:
        p.unlink()


def test_meter_widget_without_source_is_rejected() -> None:
    from deckd.decks import load_deck

    yaml = """
match:
  - default
widgets:
  - id: cpu
    kind: meter
"""
    p = Path("/tmp/_meter_deck_bad.yaml")
    p.write_text(yaml)
    try:
        with pytest.raises(DeckLoadError):
            load_deck(p)
    finally:
        p.unlink()


def test_meter_widget_with_inverted_range_is_rejected() -> None:
    from deckd.decks import load_deck

    yaml = """
match:
  - default
widgets:
  - id: cpu
    kind: meter
    source: cpu_percent
    min: 100
    max: 50
"""
    p = Path("/tmp/_meter_deck_bad2.yaml")
    p.write_text(yaml)
    try:
        with pytest.raises(DeckLoadError):
            load_deck(p)
    finally:
        p.unlink()


@asynccontextmanager
async def ws_connected_no_auth(port: int) -> AsyncIterator[websockets.WebSocketClientProtocol]:
    async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as ws:
        yield ws


@pytest.fixture
def meter_deck(tmp_path: Path) -> Path:
    p = tmp_path / "default.yaml"
    p.write_text(
        """
match:
  - default
widgets:
  - id: cpu
    kind: meter
    source: cpu_percent
    min: 0
    max: 100
"""
    )
    return tmp_path


async def test_server_pumps_widget_update_to_session(meter_deck: Path) -> None:
    src = _CpuSource(initial=42.0)
    mgr = SensorManager([src])
    server, _, _, _ = make_test_server(decks_dir=meter_deck, password=None)
    server.sensors = mgr
    # Re-sync now that the manager is installed (make_test_server
    # builds the Server before we swap sensors in).
    server._sync_sensor_subscriptions()  # type: ignore[attr-defined]
    server.start_sensor_pump()

    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    try:
        async with ws_connected_no_auth(test_server.port) as ws:
            initial = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
            assert initial["type"] == "deck"
            assert any(
                w["kind"] == "meter" and w.get("source") == "cpu_percent"
                for w in initial["widgets"]
            )
            update = None
            for _ in range(50):
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=0.2)
                except asyncio.TimeoutError:
                    continue
                msg = json.loads(raw)
                if msg.get("type") == "widget_update":
                    update = msg
                    break
            assert update is not None, "no widget_update frame received"
            assert update["id"] == "cpu"
            assert update["source"] == "cpu_percent"
            assert update["unit"] == "%"
            assert update["value"] == pytest.approx(42.0)
    finally:
        await server.stop()
        await test_server.close()


async def test_server_pump_skips_unknown_sources(meter_deck: Path) -> None:
    src = _CpuSource(initial=10.0)
    mgr = SensorManager([src])
    server, _, _, _ = make_test_server(decks_dir=meter_deck, password=None)
    server.sensors = mgr
    # The deck's meter wants cpu_percent but the manager only has an
    # unrelated source, so the pump has nothing to poll.
    unrelated = SensorSource()
    unrelated.name = "not_cpu"
    unrelated.unit = ""
    mgr2 = SensorManager([unrelated])
    server.sensors = mgr2
    server._sync_sensor_subscriptions()  # type: ignore[attr-defined]
    server.start_sensor_pump()

    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    try:
        async with ws_connected_no_auth(test_server.port) as ws:
            await asyncio.wait_for(ws.recv(), timeout=2)  # initial deck
            # Give the 100ms pump a few ticks to crash or spam.
            await asyncio.sleep(0.4)
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=0.1)
            except asyncio.TimeoutError:
                raw = None
            assert raw is None or json.loads(raw).get("type") != "widget_update"
    finally:
        await server.stop()
        await test_server.close()


class _MemSource(SensorSource):
    name = "mem_percent"
    unit = "%"
    interval_s = 0.01

    def __init__(self, initial: float = 41.0) -> None:
        self.value = initial

    def read(self) -> SensorReading:
        return SensorReading(source=self.name, value=self.value, unit=self.unit)


def test_stats_widget_loads_with_metrics(tmp_path: Path) -> None:
    from deckd.decks import load_decks

    (tmp_path / "default.yaml").write_text(
        """
match:
  - default
widgets:
  - id: system
    kind: stats
    label: System
    metrics:
      - source: cpu_percent
        label: CPU
      - source: mem_percent
"""
    )
    w = next(w for w in load_decks(tmp_path)["default"].widgets if w.kind == "stats")
    assert [m.source for m in w.metrics] == ["cpu_percent", "mem_percent"]
    assert w.metrics[0].label == "CPU"
    assert w.metrics[1].label is None  # client derives it


def test_stats_widget_without_metrics_is_rejected(tmp_path: Path) -> None:
    from deckd.decks import load_decks

    (tmp_path / "default.yaml").write_text(
        """
match:
  - default
widgets:
  - id: system
    kind: stats
"""
    )
    with pytest.raises(DeckLoadError):
        load_decks(tmp_path)


@pytest.fixture
def stats_deck(tmp_path: Path) -> Path:
    (tmp_path / "default.yaml").write_text(
        """
match:
  - default
widgets:
  - id: system
    kind: stats
    label: System
    metrics:
      - source: cpu_percent
        label: CPU
      - source: mem_percent
        label: MEM
"""
    )
    return tmp_path


async def test_stats_widget_pumps_all_its_sources(stats_deck: Path) -> None:
    mgr = SensorManager([_CpuSource(initial=58.0), _MemSource(initial=41.0)])
    server, _, _, _ = make_test_server(decks_dir=stats_deck, password=None)
    server.sensors = mgr
    server._sync_sensor_subscriptions()  # type: ignore[attr-defined]
    server.start_sensor_pump()

    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    try:
        async with ws_connected_no_auth(test_server.port) as ws:
            initial = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
            assert initial["type"] == "deck"
            by_source: dict[str, float] = {}
            for _ in range(80):
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=0.2)
                except asyncio.TimeoutError:
                    continue
                msg = json.loads(raw)
                if msg.get("type") == "widget_update":
                    assert msg["id"] == "system"
                    by_source[msg["source"]] = msg["value"]
                if {"cpu_percent", "mem_percent"} <= by_source.keys():
                    break
            assert by_source.get("cpu_percent") == pytest.approx(58.0)
            assert by_source.get("mem_percent") == pytest.approx(41.0)
    finally:
        await server.stop()
        await test_server.close()


# A ``?deck=`` or view pin renders a deck other than the focus-driven one,
# so the pump must follow every deck on screen.


@pytest.fixture
def pinned_meter_decks(tmp_path: Path) -> Path:
    """A meter-less default deck, a ``sysmon`` deck with a cpu meter, a
    ``memmon`` deck whose meter reuses the id ``cpu`` for memory, and a
    ``sysmon2`` twin of ``sysmon`` (same widget id and source)."""
    (tmp_path / "default.yaml").write_text(
        """
match:
  - default
widgets:
  - id: hello
    kind: button
    label: Hi
    action:
      shell: "true"
"""
    )
    (tmp_path / "sysmon.yaml").write_text(
        """
match:
  - sysmon
widgets:
  - id: cpu
    kind: meter
    source: cpu_percent
    min: 0
    max: 100
"""
    )
    (tmp_path / "memmon.yaml").write_text(
        """
match:
  - memmon
widgets:
  - id: cpu
    kind: meter
    source: mem_percent
    min: 0
    max: 100
"""
    )
    (tmp_path / "sysmon2.yaml").write_text(
        """
match:
  - sysmon2
widgets:
  - id: cpu
    kind: meter
    source: cpu_percent
    min: 0
    max: 100
"""
    )
    return tmp_path


async def _start_pump_server(decks_dir: Path, *sources: SensorSource):
    server, _, _, _ = make_test_server(decks_dir=decks_dir, password=None)
    server.sensors = SensorManager(list(sources))
    server.start_sensor_pump()
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    return server, test_server


async def _pin_ws(ws, deck: str) -> dict:
    await ws.send(json.dumps({"type": "hello", "client": "web", "deck": deck}))
    while True:
        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
        if msg.get("type") == "deck":
            return msg


async def _widget_updates(ws, *, window: float) -> list[dict]:
    updates: list[dict] = []
    loop = asyncio.get_running_loop()
    deadline = loop.time() + window
    while (remaining := deadline - loop.time()) > 0:
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
        except asyncio.TimeoutError:
            break
        msg = json.loads(raw)
        if msg.get("type") == "widget_update":
            updates.append(msg)
    return updates


async def test_pinned_deck_meter_is_pumped(pinned_meter_decks: Path) -> None:
    server, test_server = await _start_pump_server(
        pinned_meter_decks, _CpuSource(initial=42.0)
    )
    try:
        async with ws_connected_no_auth(test_server.port) as ws:
            initial = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
            assert initial["app"] == "default"
            pinned = await _pin_ws(ws, "sysmon")
            assert pinned["app"] == "sysmon"
            updates = await _widget_updates(ws, window=1.0)
        assert updates, "pinned deck's meter never received a widget_update"
        assert updates[0]["id"] == "cpu"
        assert updates[0]["value"] == pytest.approx(42.0)
        assert server.current_app_id == "default"
    finally:
        await server.stop()
        await test_server.close()


async def test_meter_updates_only_reach_sessions_showing_the_widget(
    pinned_meter_decks: Path,
) -> None:
    server, test_server = await _start_pump_server(
        pinned_meter_decks, _CpuSource(initial=42.0)
    )
    try:
        async with ws_connected_no_auth(test_server.port) as plain, \
                ws_connected_no_auth(test_server.port) as pinned_ws:
            await asyncio.wait_for(plain.recv(), timeout=2)
            await asyncio.wait_for(pinned_ws.recv(), timeout=2)
            await _pin_ws(pinned_ws, "sysmon")
            pinned_updates, plain_updates = await asyncio.gather(
                _widget_updates(pinned_ws, window=1.0),
                _widget_updates(plain, window=1.0),
            )
        assert pinned_updates
        assert plain_updates == []
    finally:
        await server.stop()
        await test_server.close()


async def test_same_widget_id_on_two_pinned_decks_gets_its_own_source(
    pinned_meter_decks: Path,
) -> None:
    server, test_server = await _start_pump_server(
        pinned_meter_decks, _CpuSource(initial=42.0), _MemSource(initial=17.0)
    )
    try:
        async with ws_connected_no_auth(test_server.port) as cpu_ws, \
                ws_connected_no_auth(test_server.port) as mem_ws:
            await asyncio.wait_for(cpu_ws.recv(), timeout=2)
            await asyncio.wait_for(mem_ws.recv(), timeout=2)
            await _pin_ws(cpu_ws, "sysmon")
            await _pin_ws(mem_ws, "memmon")
            cpu_updates, mem_updates = await asyncio.gather(
                _widget_updates(cpu_ws, window=1.0),
                _widget_updates(mem_ws, window=1.0),
            )
        assert {u["source"] for u in cpu_updates} == {"cpu_percent"}
        assert {u["source"] for u in mem_updates} == {"mem_percent"}
    finally:
        await server.stop()
        await test_server.close()


async def test_late_session_gets_current_meter_value(meter_deck: Path) -> None:
    server, test_server = await _start_pump_server(meter_deck, _CpuSource(initial=42.0))
    try:
        async with ws_connected_no_auth(test_server.port) as first:
            await asyncio.wait_for(first.recv(), timeout=2)
            assert await _widget_updates(first, window=0.6)
            async with ws_connected_no_auth(test_server.port) as late:
                initial = json.loads(await asyncio.wait_for(late.recv(), timeout=2))
                assert initial["type"] == "deck"
                updates = await _widget_updates(late, window=0.6)
        assert [u["id"] for u in updates] == ["cpu"]
        assert updates[0]["value"] == pytest.approx(42.0)
    finally:
        await server.stop()
        await test_server.close()


async def test_pinned_source_unsubscribed_when_session_leaves(
    pinned_meter_decks: Path,
) -> None:
    server, test_server = await _start_pump_server(
        pinned_meter_decks, _CpuSource(initial=42.0)
    )
    try:
        async with ws_connected_no_auth(test_server.port) as ws:
            await asyncio.wait_for(ws.recv(), timeout=2)
            await _pin_ws(ws, "sysmon")
            await _widget_updates(ws, window=0.4)
            assert server._subscribed_sources == {"cpu_percent"}  # type: ignore[attr-defined]
        for _ in range(50):
            if not server._subscribed_sources:  # type: ignore[attr-defined]
                break
            await asyncio.sleep(0.02)
        assert server._subscribed_sources == set()  # type: ignore[attr-defined]
    finally:
        await server.stop()
        await test_server.close()


async def test_twin_decks_sharing_widget_and_source_both_get_changes(
    pinned_meter_decks: Path,
) -> None:
    """The change cache is keyed per deck, so one deck's push must not mark
    the other's as already sent."""
    src = _CpuSource(initial=42.0)
    server, test_server = await _start_pump_server(pinned_meter_decks, src)
    try:
        async with ws_connected_no_auth(test_server.port) as a, \
                ws_connected_no_auth(test_server.port) as b:
            await asyncio.wait_for(a.recv(), timeout=2)
            await asyncio.wait_for(b.recv(), timeout=2)
            await _pin_ws(a, "sysmon")
            await _pin_ws(b, "sysmon2")
            await asyncio.gather(
                _widget_updates(a, window=0.5), _widget_updates(b, window=0.5)
            )
            src.value = 77.0
            a_updates, b_updates = await asyncio.gather(
                _widget_updates(a, window=0.8), _widget_updates(b, window=0.8)
            )
        assert [u["value"] for u in a_updates] == [pytest.approx(77.0)]
        assert [u["value"] for u in b_updates] == [pytest.approx(77.0)]
    finally:
        await server.stop()
        await test_server.close()


async def test_view_pin_meter_is_pumped_and_unpin_stops_polling(
    pinned_meter_decks: Path,
) -> None:
    server, test_server = await _start_pump_server(
        pinned_meter_decks, _CpuSource(initial=42.0)
    )
    try:
        async with ws_connected_no_auth(test_server.port) as ws:
            await asyncio.wait_for(ws.recv(), timeout=2)
            await ws.send(json.dumps({"type": "select_view", "view": "sysmon"}))
            updates = await _widget_updates(ws, window=1.0)
            assert [u["id"] for u in updates][:1] == ["cpu"]
            assert server._subscribed_sources == {"cpu_percent"}  # type: ignore[attr-defined]
            await ws.send(json.dumps({"type": "clear_view"}))
            await _widget_updates(ws, window=0.3)
            assert server._subscribed_sources == set()  # type: ignore[attr-defined]
    finally:
        await server.stop()
        await test_server.close()
