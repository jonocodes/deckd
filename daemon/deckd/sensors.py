from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

log = logging.getLogger("deckd.sensors")


@dataclass(frozen=True)
class SensorReading:
    """One sample from a named sensor source.

    ``stale=True`` marks a reading the source could not refresh, so the
    client shows "unknown" rather than the last good value as if live.
    """

    source: str
    value: float
    unit: str
    stale: bool = False


class SensorSource:
    """Named data source the daemon pushes to the client.

    Must be side-effect-free to construct: every source is built at
    startup, but only polled once a meter subscribes to it.
    """

    #: Matches the ``source`` field on a meter widget in a deck YAML.
    name: str = ""

    unit: str = ""

    interval_s: float = 1.0

    def read(self) -> SensorReading | None:
        """``None`` means "no data": the manager keeps the last value and
        marks it stale. Implementations should swallow their own errors."""
        raise NotImplementedError


class SensorManager:
    """Process-wide owner of the sensor sources.

    One poll per source, shared by every meter bound to it, so two meters
    never show two racing values. A source nobody subscribes to is not
    polled at all.
    """

    def __init__(self, sources: list[SensorSource]) -> None:
        self._sources: dict[str, SensorSource] = {s.name: s for s in sources if s.name}
        self._last: dict[str, SensorReading] = {}
        self._subscribers: dict[str, int] = {}  # source -> refcount
        self._tasks: dict[str, asyncio.Task[None]] = {}

    @property
    def sources(self) -> list[str]:
        return list(self._sources)

    def has(self, name: str) -> bool:
        return name in self._sources

    def latest(self, name: str) -> SensorReading | None:
        return self._last.get(name)

    def subscribe(self, name: str) -> None:
        """Add one consumer of ``name`` (refcounted); the first starts polling."""
        if name not in self._sources:
            return
        self._subscribers[name] = self._subscribers.get(name, 0) + 1
        if name not in self._tasks:
            self._tasks[name] = asyncio.create_task(self._poll_loop(name))

    def unsubscribe(self, name: str) -> None:
        """Drop one consumer; the last one stops polling.

        The cached reading is kept so a quick re-subscribe doesn't flash
        stale.
        """
        if name not in self._sources:
            return
        self._subscribers[name] = max(0, self._subscribers.get(name, 0) - 1)
        if self._subscribers[name] == 0 and name in self._tasks:
            task = self._tasks.pop(name)
            task.cancel()

    def stop(self) -> None:
        for task in self._tasks.values():
            task.cancel()
        self._tasks.clear()

    async def _poll_loop(self, name: str) -> None:
        src = self._sources[name]
        interval = max(0.05, src.interval_s)
        while True:
            try:
                reading = src.read()
            except Exception as exc:  # sources should swallow, but be defensive
                log.warning("sensor %s raised: %s", name, exc)
                reading = None
            if reading is None:
                last = self._last.get(name)
                if last is not None and not last.stale:
                    self._last[name] = SensorReading(
                        source=name, value=last.value, unit=last.unit, stale=True
                    )
            else:
                self._last[name] = reading
            try:
                await asyncio.sleep(interval)
            except asyncio.CancelledError:
                return


# Only metrics psutil reads the same way on every platform. No CPU
# temperature: Apple Silicon has no stable, unprivileged API for it.


class PsutilCpuPercentSensorSource(SensorSource):
    """Whole-system CPU utilisation in percent.

    ``cpu_percent(interval=None)`` measures since the previous call, so the
    poll interval is the sampling window; much below ~0.5s it gets jittery.
    """

    name = "cpu_percent"
    unit = "%"
    interval_s = 1.0

    def read(self) -> SensorReading | None:
        try:
            import psutil  # type: ignore[import-untyped]

            value = psutil.cpu_percent(interval=None)
        except Exception:
            return None
        # The first call has no baseline and reads 0.0; that is shown as is.
        return SensorReading(source=self.name, value=float(value), unit=self.unit)


class PsutilMemoryPercentSensorSource(SensorSource):
    name = "mem_percent"
    unit = "%"
    interval_s = 1.0

    def read(self) -> SensorReading | None:
        try:
            import psutil  # type: ignore[import-untyped]

            value = psutil.virtual_memory().percent
        except Exception:
            return None
        return SensorReading(source=self.name, value=float(value), unit=self.unit)


class PsutilSwapPercentSensorSource(SensorSource):
    """Swap usage in percent; no swap configured reads 0.0, not stale."""

    name = "swap_percent"
    unit = "%"
    interval_s = 1.0

    def read(self) -> SensorReading | None:
        try:
            import psutil  # type: ignore[import-untyped]

            value = psutil.swap_memory().percent
        except Exception:
            return None
        return SensorReading(source=self.name, value=float(value), unit=self.unit)


class PsutilDiskPercentSensorSource(SensorSource):
    name = "disk_percent"
    unit = "%"
    interval_s = 1.0

    def read(self) -> SensorReading | None:
        try:
            import psutil  # type: ignore[import-untyped]

            value = psutil.disk_usage("/").percent
        except Exception:
            return None
        return SensorReading(source=self.name, value=float(value), unit=self.unit)


def default_sensor_manager() -> "SensorManager":
    return SensorManager(
        [
            PsutilCpuPercentSensorSource(),
            PsutilMemoryPercentSensorSource(),
            PsutilSwapPercentSensorSource(),
            PsutilDiskPercentSensorSource(),
        ]
    )
