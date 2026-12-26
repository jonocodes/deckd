from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable

log = logging.getLogger("deckd.tasks")


class TaskSet:
    """Fire-and-forget tasks, held until done and logged if they fail.

    The event loop keeps only a weak reference to a task, so an unreferenced
    one can be garbage-collected mid-flight, and its exception would surface
    only as "Task exception was never retrieved", if at all.
    """

    def __init__(self, logger: logging.Logger) -> None:
        self._log = logger
        self._tasks: set[asyncio.Task[Any]] = set()

    def spawn(self, awaitable: Awaitable[Any]) -> asyncio.Task[Any]:
        task = asyncio.ensure_future(awaitable)
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return task

    def _done(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            self._log.error(
                "background task %s failed",
                getattr(task.get_coro(), "__qualname__", task.get_name()),
                exc_info=exc,
            )

    def __contains__(self, task: object) -> bool:
        return task in self._tasks

    def __len__(self) -> int:
        return len(self._tasks)

    async def cancel_all(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


PUMP_MAX_BACKOFF_S = 30.0


async def run_pump(name: str, tick: Callable[[], Awaitable[None]], interval_s: float) -> None:
    """Run ``tick`` every ``interval_s`` until cancelled. A failing tick is
    logged once and retried with exponential backoff, so one bad reading
    or bus hiccup can't stop live updates for the rest of the session."""
    failures = 0
    try:
        while True:
            try:
                await tick()
            except Exception:
                failures += 1
                if failures == 1:
                    log.exception("%s tick failed; retrying with backoff", name)
                await asyncio.sleep(min(interval_s * 2**failures, PUMP_MAX_BACKOFF_S))
                continue
            if failures:
                log.info("%s recovered after %d failed ticks", name, failures)
                failures = 0
            await asyncio.sleep(interval_s)
    except asyncio.CancelledError:
        return
