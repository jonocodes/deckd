from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from .platform import AppInfo, FocusBackendUnavailable, RaiseWindowFailed, WindowInfo
from .platform_gnome import (
    GnomeShellFocusBackend,
    _app_info_from_payload,
    _window_info_from_payload,
)

if TYPE_CHECKING:
    from dbus_fast.aio import MessageBus

log = logging.getLogger("deckd.platform_kde")

# KDE Plasma Wayland: KWin scripts can only call D-Bus outbound, so the
# daemon owns org.deckd.Focus itself and the KWin script pushes into it.
# See docs/PLATFORM-PARITY.md for the rationale.


class DeckdFocusCache:
    """What the KWin script last pushed, served back over org.deckd.Focus."""

    EMPTY_PAYLOAD = json.dumps(
        {"app_id": None, "wm_class": None, "title": None, "pid": None}
    )
    EMPTY_WINDOWS_PAYLOAD = json.dumps([])
    #: A backlog only builds if the KWin script wedged; keep the newest taps.
    MAX_PENDING_RAISES = 16

    def __init__(
        self, payload: str | None = None, windows_payload: str | None = None
    ) -> None:
        self.payload: str = payload if payload is not None else self.EMPTY_PAYLOAD
        self.windows_payload: str = (
            windows_payload
            if windows_payload is not None
            else self.EMPTY_WINDOWS_PAYLOAD
        )
        self._pending_raises: list[str] = []
        self.on_focus_update: Callable[[], None] | None = None
        self.on_windows_update: Callable[[], None] | None = None

    def update(self, payload: str) -> None:
        """Reject a malformed push (an error reply to the KWin script) and
        keep the last good payload."""
        json.loads(payload)  # raises json.JSONDecodeError on bad input
        self.payload = payload
        if self.on_focus_update is not None:
            self.on_focus_update()

    def update_windows(self, payload: str) -> None:
        """Like :meth:`update`, and also reject a non-array, which would
        otherwise crash every reader of the list."""
        parsed = json.loads(payload)  # raises json.JSONDecodeError on bad input
        if not isinstance(parsed, list):
            raise ValueError(
                f"window-list push must be a JSON array, got {type(parsed).__name__}"
            )
        self.windows_payload = payload
        if self.on_windows_update is not None:
            self.on_windows_update()

    def to_app_info(self) -> AppInfo:
        return _app_info_from_payload(json.loads(self.payload))

    def to_window_infos(self) -> list[WindowInfo]:
        return [_window_info_from_payload(entry) for entry in json.loads(self.windows_payload)]

    def enqueue_raise(self, window_id: str) -> None:
        self._pending_raises.append(window_id)
        if len(self._pending_raises) > self.MAX_PENDING_RAISES:
            del self._pending_raises[: -self.MAX_PENDING_RAISES]

    def drain_pending_raises(self) -> str:
        payload = json.dumps(self._pending_raises)
        self._pending_raises = []
        return payload


class DeckdFocusDBusService:
    """The ``org.deckd.Focus`` service the daemon owns on KDE.

    ``GetActiveWindow`` / ``ListWindows`` return the same wire shape as the
    GNOME extension, for anyone inspecting the bus; the ``Update*`` methods
    and ``DrainPendingRaises`` are for the KWin script.
    The ``dbus_fast`` class is built inside ``_build_interface`` so
    importing this module never needs the Linux-only ``dbus_fast``.
    """

    INTERFACE_NAME = "org.deckd.Focus"

    def __init__(self, cache: DeckdFocusCache | None = None) -> None:
        self.cache = cache or DeckdFocusCache()
        self._interface = self._build_interface()

    @property
    def name(self) -> str:
        return self._interface.name

    def _build_interface(self):
        from dbus_fast.service import ServiceInterface, dbus_method

        interface_name = self.INTERFACE_NAME
        cache = self.cache

        class _DeckdFocusInterface(ServiceInterface):  # type: ignore[misc]
            def __init__(self) -> None:
                super().__init__(interface_name)

            @dbus_method()
            def GetActiveWindow(self) -> "s":  # type: ignore[name-defined]
                return cache.payload

            @dbus_method()
            def UpdateActiveWindow(self, payload: "s") -> "":  # type: ignore[name-defined]
                cache.update(payload)

            @dbus_method()
            def ListWindows(self) -> "s":  # type: ignore[name-defined]
                return cache.windows_payload

            @dbus_method()
            def UpdateWindowList(self, payload: "s") -> "":  # type: ignore[name-defined]
                cache.update_windows(payload)

            @dbus_method()
            def DrainPendingRaises(self) -> "s":  # type: ignore[name-defined]
                # KWin scripts can't receive inbound D-Bus calls, so the
                # script polls this to learn which windows to raise.
                return cache.drain_pending_raises()

        return _DeckdFocusInterface()

    @property
    def interface(self):
        return self._interface


class KdeFocusBackend(GnomeShellFocusBackend):
    """KDE Plasma Wayland focus backend.

    The KWin script's pushes land in this process's own cache, so focus
    and the window list are read straight from it and every push wakes the
    watchers; nothing polls. Raises can't go over the bus (KWin scripts
    take no inbound calls), so they are queued in the cache for the script
    to drain.
    """

    KDE_INSTALL_HINT = (
        "On KDE Plasma Wayland, the deckd daemon owns the org.deckd.Focus "
        "session-bus name and a KWin script pushes the focused window into "
        "it. Install and enable the KWin focus bridge:\n"
        "  just install-focus-kwin\n"
        "Without the script the cache stays on its empty default and the "
        "daemon holds the default deck until the next window activation."
    )

    def __init__(
        self,
        *,
        cache: DeckdFocusCache | None = None,
        bus_factory: "Callable[[], MessageBus] | None" = None,
    ) -> None:
        super().__init__()
        self._cache = cache or DeckdFocusCache()
        self._cache.on_focus_update = self._focus_changed.set
        self._cache.on_windows_update = self._windows_changed.set
        self._bus_factory = bus_factory
        self._service: DeckdFocusDBusService | None = None
        self._bus: "MessageBus | None" = None
        self._started = False

    def capabilities(self) -> frozenset[str]:
        # No session pair: org.gnome.ScreenSaver doesn't exist on KDE, and
        # advertising lock state without an observer could strand the
        # client in a lock view. Kept in step with docs/PLATFORM-PARITY.md
        # by tests/test_platform_parity.py.
        return frozenset(
            {"watch_active_app", "watch_windows", "raise_window", "raise_app"}
        )

    @property
    def cache(self) -> DeckdFocusCache:
        return self._cache

    async def get_active_app(self) -> AppInfo:
        return self._cache.to_app_info()

    async def _list_windows_once(self) -> list[WindowInfo]:
        return self._cache.to_window_infos()

    async def _await_change(
        self, event: asyncio.Event, interval_s: float, *, failing: bool
    ) -> None:
        await event.wait()
        event.clear()

    async def raise_window(self, window_id: str) -> None:
        """Queue a live id for the KWin script; an id no longer in the
        cached list fails like GNOME's ``false`` reply. Whether KWin then
        honours the raise isn't observable."""
        live_ids = {w.window_id for w in self._cache.to_window_infos()}
        if window_id not in live_ids:
            raise RaiseWindowFailed(window_id)
        self._cache.enqueue_raise(window_id)

    async def raise_app(self, identity: str) -> bool:
        for window in self._cache.to_window_infos():
            if identity in (
                window.wm_class,
                window.gtk_application_id,
                window.sandboxed_app_id,
            ):
                self._cache.enqueue_raise(window.window_id)
                return True
        return False

    async def start(self) -> None:
        """Own ``org.deckd.Focus`` and export the push surface.

        The install hint is logged up front: with the daemon owning the
        name, a missing KWin script fails silently, not with a bus error.
        """
        if self._started:
            return
        try:
            bus = await self._connect_bus()
            service = DeckdFocusDBusService(self._cache)
            bus.export(self.OBJECT_PATH, service.interface)
            from dbus_fast import NameFlag

            await bus.request_name(self.BUS_NAME, NameFlag.REPLACE_EXISTING)
        except Exception as exc:
            raise FocusBackendUnavailable(
                f"KDE focus backend could not own {self.BUS_NAME} on the "
                f"session bus: {exc}",
                hint=self.KDE_INSTALL_HINT,
            ) from exc
        self._bus = bus
        self._service = service
        self._started = True
        log.info(
            "KDE focus backend: owning %s at %s; "
            "waiting for KWin script pushes. "
            "hint: run `just install-focus-kwin` if no focus events arrive.",
            self.BUS_NAME,
            self.OBJECT_PATH,
        )

    async def _connect_bus(self) -> "MessageBus":
        if self._bus_factory is not None:
            bus = self._bus_factory()
        else:
            from dbus_fast import BusType
            from dbus_fast.aio import MessageBus

            bus = MessageBus(bus_type=BusType.SESSION)
        if not getattr(bus, "connected", False):
            await bus.connect()
        return bus

    async def stop(self) -> None:
        """Safe after a failed start, or with no start at all."""
        if self._bus is not None:
            try:
                await self._bus.release_name(self.BUS_NAME)
            except Exception as exc:
                log.debug("release_name on stop failed: %s", exc)
            try:
                self._bus.disconnect()
            except Exception as exc:
                log.debug("bus disconnect on stop failed: %s", exc)
        self._bus = None
        self._service = None
        self._started = False
