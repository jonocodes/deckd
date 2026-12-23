from __future__ import annotations

import asyncio

import pytest

from deckd.platform import (
    PsutilCpuPercentSensorSource,
    PsutilDiskPercentSensorSource,
    PsutilMemoryPercentSensorSource,
    PsutilSwapPercentSensorSource,
    SensorManager,
    SensorReading,
    SensorSource,
)


class _FixedSource(SensorSource):
    name = "test_fixed"
    unit = "x"
    interval_s = 0.01

    def __init__(self, value: float, available: bool = True) -> None:
        self._value = value
        self._available = available

    def is_available(self) -> bool:
        return self._available

    def read(self) -> SensorReading:
        return SensorReading(source=self.name, value=self._value, unit=self.unit)


class _FlappingSource(SensorSource):
    name = "test_flap"
    unit = "v"
    interval_s = 0.01

    def __init__(self, values: list[float]) -> None:
        self._values = list(values)
        self._i = 0

    def read(self) -> SensorReading:
        v = self._values[self._i % len(self._values)]
        self._i += 1
        return SensorReading(source=self.name, value=v, unit=self.unit)


class _FailingSource(SensorSource):
    name = "test_fail"
    unit = "?"
    interval_s = 0.01

    def read(self) -> SensorReading | None:
        return None


async def test_manager_polls_subscribed_source() -> None:
    src = _FixedSource(42.0)
    mgr = SensorManager([src])
    mgr.subscribe("test_fixed")
    for _ in range(20):
        latest = mgr.latest("test_fixed")
        if latest is not None:
            break
        await asyncio.sleep(src.interval_s)
    assert latest is not None
    assert latest.value == 42.0
    assert latest.unit == "x"
    assert latest.stale is False
    mgr.unsubscribe("test_fixed")


async def test_manager_drops_subscriptions_on_zero_refcount() -> None:
    src = _FixedSource(1.0)
    mgr = SensorManager([src])
    mgr.subscribe("test_fixed")
    assert "test_fixed" in mgr._tasks  # type: ignore[attr-defined]
    mgr.unsubscribe("test_fixed")
    await asyncio.sleep(0)
    assert "test_fixed" not in mgr._tasks  # type: ignore[attr-defined]


async def test_manager_marks_reading_stale_when_source_returns_none() -> None:
    src = _FailingSource()
    mgr = SensorManager([src])
    mgr._last["test_fail"] = SensorReading(source="test_fail", value=10, unit="?")  # type: ignore[attr-defined]
    mgr.subscribe("test_fail")
    await asyncio.sleep(src.interval_s * 2)
    latest = mgr.latest("test_fail")
    assert latest is not None
    assert latest.value == 10
    assert latest.stale is True
    mgr.unsubscribe("test_fail")


async def test_manager_refcount_is_balanced() -> None:
    src = _FixedSource(7.0)
    mgr = SensorManager([src])
    mgr.subscribe("test_fixed")
    mgr.subscribe("test_fixed")
    mgr.subscribe("test_fixed")
    mgr.unsubscribe("test_fixed")
    mgr.unsubscribe("test_fixed")
    mgr.unsubscribe("test_fixed")
    assert mgr._subscribers["test_fixed"] == 0  # type: ignore[attr-defined]
    mgr.unsubscribe("test_fixed")
    assert mgr._subscribers["test_fixed"] == 0  # type: ignore[attr-defined]


async def test_manager_unknown_source_is_ignored() -> None:
    mgr = SensorManager([_FixedSource(1.0)])
    mgr.subscribe("does_not_exist")
    assert mgr._tasks == {}  # type: ignore[attr-defined]


def test_psutil_cpu_percent_source_is_always_available() -> None:
    src = PsutilCpuPercentSensorSource()
    assert src.is_available() is True


def test_psutil_memory_percent_source_is_always_available() -> None:
    src = PsutilMemoryPercentSensorSource()
    assert src.is_available() is True


def test_psutil_cpu_percent_source_returns_reading_in_zero_to_hundred() -> None:
    # The first ``cpu_percent(interval=None)`` has no baseline and returns 0.0.
    src = PsutilCpuPercentSensorSource()
    reading = src.read()
    assert reading is not None
    assert reading.source == "cpu_percent"
    assert reading.unit == "%"
    assert reading.value == pytest.approx(0.0) or reading.value >= 0


def test_psutil_cpu_percent_source_returns_subsequent_reading() -> None:
    # May be 0.0 on an idle box.
    src = PsutilCpuPercentSensorSource()
    src.read()  # establish baseline
    reading = src.read()
    assert reading is not None
    assert 0.0 <= reading.value <= 100.0


def test_psutil_memory_percent_source_returns_reading_in_zero_to_hundred() -> None:
    src = PsutilMemoryPercentSensorSource()
    reading = src.read()
    assert reading is not None
    assert reading.source == "mem_percent"
    assert reading.unit == "%"
    assert 0.0 <= reading.value <= 100.0


@pytest.mark.parametrize(
    ("cls", "name"),
    [(PsutilSwapPercentSensorSource, "swap_percent"), (PsutilDiskPercentSensorSource, "disk_percent")],
)
def test_psutil_swap_and_disk_sources_return_reading_in_zero_to_hundred(cls: type, name: str) -> None:
    # A box with no swap reports 0%.
    src = cls()
    assert src.is_available() is True
    reading = src.read()
    assert reading is not None
    assert reading.source == name
    assert reading.unit == "%"
    assert 0.0 <= reading.value <= 100.0


def test_psutil_sources_have_one_second_poll_interval() -> None:
    # The meter cell animates every push: faster looks jittery, slower feels dead.
    assert PsutilCpuPercentSensorSource.interval_s == 1.0
    assert PsutilMemoryPercentSensorSource.interval_s == 1.0


def test_default_sensor_manager_registers_psutil_sources() -> None:
    from deckd.platform import default_sensor_manager

    mgr = default_sensor_manager()
    assert "cpu_percent" in mgr.sources
    assert "mem_percent" in mgr.sources
    assert "swap_percent" in mgr.sources
    assert "disk_percent" in mgr.sources


def test_default_sensor_manager_contains_no_legacy_temperature_sources() -> None:
    # Apple Silicon exposes no unprivileged CPU temperature, so the defaults
    # stick to metrics psutil reads identically on every platform.
    from deckd.platform import default_sensor_manager

    mgr = default_sensor_manager()
    assert "cpu_temp" not in mgr.sources
