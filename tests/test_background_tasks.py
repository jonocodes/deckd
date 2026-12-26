"""Background work never fails silently and never stops for good on one error."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import websockets
from aiohttp.test_utils import TestServer

from conftest import DECKS_DIR, make_test_server
from deckd.events import DiagnosticEvent, EventBus
from deckd.keymap import DetectedLayout, Keymap, LayoutKeymaps, LayoutSpec
from deckd.media import MediaState
from deckd.mpris import FakeMprisBackend
from deckd.sensors import SensorManager, SensorReading, SensorSource
from deckd.tasks import TaskSet

log = logging.getLogger("test.tasks")


async def test_task_set_holds_a_reference_until_done() -> None:
    tasks = TaskSet(log)
    release = asyncio.Event()
    task = tasks.spawn(release.wait())
    assert task in tasks
    release.set()
    await task
    await asyncio.sleep(0)
    assert task not in tasks
    assert len(tasks) == 0


async def test_task_set_logs_a_failure_with_its_traceback(caplog) -> None:
    async def explode() -> None:
        raise ValueError("kaboom")

    tasks = TaskSet(log)
    with caplog.at_level(logging.ERROR, logger="test.tasks"):
        task = tasks.spawn(explode())
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(0)
    [record] = [r for r in caplog.records if r.name == "test.tasks"]
    assert "explode" in record.getMessage()
    assert record.exc_info is not None and isinstance(record.exc_info[1], ValueError)


async def test_task_set_ignores_cancellation(caplog) -> None:
    tasks = TaskSet(log)
    with caplog.at_level(logging.ERROR, logger="test.tasks"):
        tasks.spawn(asyncio.sleep(3600))
        await tasks.cancel_all()
    assert len(tasks) == 0
    assert not [r for r in caplog.records if r.name == "test.tasks"]


async def test_server_fire_and_forget_failure_is_logged(caplog) -> None:
    """A broadcast scheduled from a watcher is held and its failure logged."""
    server, *_ = make_test_server(decks_dir=DECKS_DIR)

    async def broken_broadcast(_msg) -> None:
        raise RuntimeError("broadcast bug")

    server.sessions.broadcast = broken_broadcast  # type: ignore[method-assign]
    with caplog.at_level(logging.ERROR, logger="deckd.server"):
        await server._on_session_state(SimpleNamespace(locked=True, blanked=False))
        assert len(server._tasks) >= 1
        for _ in range(20):
            await asyncio.sleep(0)
    failures = [r for r in caplog.records if "background task" in r.getMessage()]
    assert failures and isinstance(failures[0].exc_info[1], RuntimeError)
    await server.scroll.close()


async def test_event_bus_holds_subscriber_tasks_and_logs_failures(caplog) -> None:
    bus = EventBus()
    delivered: list[str] = []

    async def good(event: DiagnosticEvent) -> None:
        delivered.append(event.name)

    async def bad(_event: DiagnosticEvent) -> None:
        raise RuntimeError("subscriber bug")

    bus.subscribe(bad)
    bus.subscribe(good)
    with caplog.at_level(logging.ERROR, logger="deckd.events"):
        await bus.emit(DiagnosticEvent(name="x", ts=0.0, data={}))
        assert len(bus._tasks) == 2
        for _ in range(5):
            await asyncio.sleep(0)
    assert delivered == ["x"]
    assert any("background task" in r.getMessage() for r in caplog.records)


class _CpuSource(SensorSource):
    name = "cpu_percent"
    unit = "%"
    interval_s = 0.01

    value = 42.0

    def read(self) -> SensorReading:
        return SensorReading(source=self.name, value=self.value, unit=self.unit)


METER_DECK = """
match: [default]
widgets:
  - id: cpu
    kind: meter
    source: cpu_percent
"""


async def _first(ws, msg_type: str, *, timeout: float = 3.0) -> dict:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise AssertionError(f"no {msg_type} frame")
        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=remaining))
        if msg.get("type") == msg_type:
            return msg


async def test_sensor_pump_survives_an_unexpected_error(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "default.yaml").write_text(METER_DECK)
    server, *_ = make_test_server(decks_dir=tmp_path)
    source = _CpuSource()
    server.meters.sensors = SensorManager([source])
    server.meters.sync()
    monkeypatch.setattr(server.meters, "INTERVAL_S", 0.01)
    real = server.meters._widgets_for_source
    calls = {"n": 0}

    def flaky(deck, source):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise RuntimeError("sensor bug")
        return real(deck, source)

    monkeypatch.setattr(server.meters, "_widgets_for_source", flaky)
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    pump = server.start_sensor_pump()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            await _first(ws, "widget_update")  # connect snapshot
            for _ in range(200):
                if calls["n"] > 2:
                    break
                await asyncio.sleep(0.01)
            source.value = 77.0
            update = await _first(ws, "widget_update")
            while update["value"] != 77.0:
                update = await _first(ws, "widget_update")
        assert pump is not None and not pump.done()
    finally:
        await server.stop()
        await ts.close()


NOWPLAYING_DECK = """
match: [default]
widgets:
  - id: browser
    kind: nowplaying
    size: [4, 2]
"""


async def test_media_pump_survives_an_unexpected_error(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "default.yaml").write_text(NOWPLAYING_DECK)
    backend = FakeMprisBackend(
        {"vlc": MediaState(available=True, stale=False, playing=False, title="One")}
    )
    server, *_ = make_test_server(decks_dir=tmp_path, mpris_backend=backend)
    monkeypatch.setattr(server, "MEDIA_PUMP_INTERVAL_S", 0.01)
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            await _first(ws, "media_state")  # connect snapshot
            real = backend.row_ids
            calls = {"n": 0}

            def flaky():
                calls["n"] += 1
                if calls["n"] <= 2:
                    raise RuntimeError("bus bug")
                return real()

            monkeypatch.setattr(backend, "row_ids", flaky)
            pump = server.start_media_pump()
            for _ in range(100):
                if calls["n"] > 2:
                    break
                await asyncio.sleep(0.01)
            backend.states["vlc"] = MediaState(
                available=True, stale=False, playing=True, title="Two"
            )
            changed = await _first(ws, "media_state")
            while changed.get("title") != "Two":
                changed = await _first(ws, "media_state")
            assert pump is not None and not pump.done()
    finally:
        await server.stop()
        await ts.close()



async def test_keymap_refresh_survives_a_failing_detector_and_stops_with_the_server() -> None:
    calls = {"n": 0}

    def flaky_detect(_env):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise RuntimeError("localectl bug")
        return DetectedLayout(LayoutSpec("de"), "localectl")

    server, *_ = make_test_server(decks_dir=DECKS_DIR)
    server.keymaps = LayoutKeymaps(
        env={}, detect=flaky_detect, compile=lambda spec: Keymap(str(spec), {}), ttl_s=0.001
    )
    task = server.start_keymap_refresh()
    try:
        for _ in range(200):
            if server.keymaps().name == "de":
                break
            await asyncio.sleep(0.01)
        assert server.keymaps().name == "de"
    finally:
        await server.stop()
    assert task is not None and task.done()
