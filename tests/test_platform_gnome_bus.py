"""The GNOME focus backend against a fake ``org.deckd.Focus`` extension on
a private ``dbus-daemon``: the real connection, match rules, signals and
reconnects, with no GNOME Shell."""
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import pytest

from conftest import requires_dbus
from private_dbus import private_bus, requires_dbus_daemon

from deckd.platform import AppInfo, RaiseWindowFailed, SessionState
from deckd.platform_gnome import GnomeShellFocusBackend

pytestmark = [requires_dbus, requires_dbus_daemon]

FIREFOX = {"app_id": "org.mozilla.firefox", "wm_class": "firefox", "title": "deckd", "pid": 7}
CONSOLE = {"app_id": "org.gnome.Console", "wm_class": "org.gnome.Console", "title": "~", "pid": 8}


def _window(window_id: str, wm_class: str) -> dict[str, Any]:
    return {"window_id": window_id, "wm_class": wm_class, "title": wm_class}


class FakeExtension:
    """What ``deckd-focus@local`` exports. ``pushes=False`` is an extension
    from before ``WindowListChanged``."""

    def __init__(self, *, pushes: bool = True) -> None:
        self.active: dict[str, Any] = FIREFOX
        self.windows: list[dict[str, Any]] = [_window("1", "firefox")]
        self.calls: list[str] = []
        self.raises: list[tuple[str, str]] = []
        self.interface = _build_interface(self, pushes)
        self.bus: Any = None

    async def publish(self, address: str) -> None:
        from dbus_fast.aio import MessageBus

        self.bus = await MessageBus(bus_address=address).connect()
        self.bus.export(GnomeShellFocusBackend.OBJECT_PATH, self.interface)
        await self.bus.request_name(GnomeShellFocusBackend.BUS_NAME)

    def vanish(self) -> None:
        if self.bus is not None and self.bus.connected:
            self.bus.disconnect()

    def focus(self, app: dict[str, Any]) -> None:
        self.active = app
        self.interface.ActiveWindowChanged(json.dumps(app))

    def set_windows(self, windows: list[dict[str, Any]]) -> None:
        self.windows = windows
        self.interface.WindowListChanged()

    def count(self, member: str) -> int:
        return self.calls.count(member)


def _build_interface(ext: FakeExtension, pushes: bool) -> Any:
    from dbus_fast.service import ServiceInterface, method, signal

    class Legacy(ServiceInterface):
        def __init__(self) -> None:
            super().__init__(GnomeShellFocusBackend.INTERFACE)

        @method()
        def GetActiveWindow(self) -> "s":  # pyright: ignore[reportUndefinedVariable]
            ext.calls.append("GetActiveWindow")
            return json.dumps(ext.active)

        @method()
        def ListWindows(self) -> "s":  # pyright: ignore[reportUndefinedVariable]
            ext.calls.append("ListWindows")
            return json.dumps(ext.windows)

        @method()
        def RaiseWindow(self, window_id: "s") -> "b":  # pyright: ignore[reportUndefinedVariable]
            ext.raises.append(("window", window_id))
            return any(w["window_id"] == window_id for w in ext.windows)

        @method()
        def RaiseApp(self, identity: "s") -> "b":  # pyright: ignore[reportUndefinedVariable]
            ext.raises.append(("app", identity))
            return any(w["wm_class"] == identity for w in ext.windows)

        @signal()
        def ActiveWindowChanged(self, payload: str) -> "s":  # pyright: ignore[reportUndefinedVariable]
            return payload

    if not pushes:
        return Legacy()

    class Pushing(Legacy):
        @signal()
        def WindowListChanged(self) -> None:
            return None

    return Pushing()


def _backend(address: Callable[[], str], **overrides: float) -> GnomeShellFocusBackend:
    from dbus_fast.aio import MessageBus

    backend = GnomeShellFocusBackend(
        bus_factory=lambda: MessageBus(bus_address=address()),
        system_bus_factory=lambda: MessageBus(bus_address=address()),
    )
    for name, value in overrides.items():
        setattr(backend, name, value)
    return backend


@asynccontextmanager
async def _running(backend: GnomeShellFocusBackend) -> AsyncIterator[GnomeShellFocusBackend]:
    await backend.start()
    try:
        yield backend
    finally:
        await backend.stop()


async def _until(predicate: Callable[[], bool], timeout: float = 3.0) -> None:
    async def poll() -> None:
        while not predicate():
            await asyncio.sleep(0.01)

    await asyncio.wait_for(poll(), timeout)


async def _next(gen: AsyncIterator[Any], timeout: float = 3.0) -> Any:
    return await asyncio.wait_for(gen.__anext__(), timeout)


@pytest.fixture
async def address() -> AsyncIterator[str]:
    async with private_bus() as addr:
        yield addr


@pytest.fixture
async def publish(address: str) -> AsyncIterator[Callable[[FakeExtension], Any]]:
    """Disconnects every fake before its bus goes away."""
    published: list[FakeExtension] = []

    async def go(ext: FakeExtension) -> FakeExtension:
        await ext.publish(address)
        published.append(ext)
        return ext

    yield go
    for ext in published:
        ext.vanish()


async def test_focus_signal_propagates_without_polling(address: str, publish) -> None:
    ext = FakeExtension()
    await publish(ext)
    # A safety poll far beyond the test's timeouts: only the signal can deliver.
    async with _running(_backend(lambda: address, SAFETY_POLL_S=60.0)) as backend:
        watch = backend.watch_active_app(interval_s=0.01)
        assert (await _next(watch)).wm_class == "firefox"
        ext.focus(CONSOLE)
        assert await _next(watch) == AppInfo(**CONSOLE)
        ext.focus({**CONSOLE, "title": "~/src"})
        assert (await _next(watch)).title == "~/src"
        assert backend._focus_query_error is None
        assert backend._extension_pushes is True
        # One read per signal plus the first: no 10 ms poll.
        assert ext.count("GetActiveWindow") <= 4


async def test_window_list_signal_triggers_a_reread(address: str, publish) -> None:
    ext = FakeExtension()
    await publish(ext)
    async with _running(_backend(lambda: address, SAFETY_POLL_S=60.0)) as backend:
        watch = backend.watch_windows(interval_s=0.01)
        assert [w.window_id for w in await _next(watch)] == ["1"]
        ext.set_windows([_window("2", "org.gnome.Console"), _window("1", "firefox")])
        assert [w.window_id for w in await _next(watch)] == ["2", "1"]
        assert ext.count("ListWindows") <= 3


async def test_safety_poll_catches_a_missed_signal(address: str, publish) -> None:
    ext = FakeExtension()
    await publish(ext)
    async with _running(_backend(lambda: address, SAFETY_POLL_S=0.1)) as backend:
        watch = backend.watch_active_app(interval_s=0.01)
        await _next(watch)
        ext.active = CONSOLE  # changed with no signal
        assert (await _next(watch)).wm_class == "org.gnome.Console"


async def test_extension_without_list_signal_is_polled(address: str, publish) -> None:
    ext = FakeExtension(pushes=False)
    await publish(ext)
    async with _running(_backend(lambda: address, SAFETY_POLL_S=60.0)) as backend:
        watch = backend.watch_windows(interval_s=0.02)
        await _next(watch)
        ext.windows = [_window("9", "gimp")]  # no WindowListChanged to send
        assert [w.window_id for w in await _next(watch)] == ["9"]
        assert backend._extension_pushes is False


async def test_extension_absent_at_start_then_appears(address: str, publish) -> None:
    """Login order: the daemon is up before gnome-shell has loaded the
    extension. The name appearing must wake the watchers, not a retry timer."""
    ext = FakeExtension()
    async with _running(_backend(lambda: address, RETRY_S=60.0)) as backend:
        focus = backend.watch_active_app(interval_s=0.01)
        windows = backend.watch_windows(interval_s=0.01)
        first_focus = asyncio.ensure_future(_next(focus))
        assert await _next(windows) == []
        await _until(lambda: backend._focus_query_error is not None)
        assert "ServiceUnknown" in str(backend._focus_query_error)

        await publish(ext)
        assert (await first_focus).wm_class == "firefox"
        assert backend._focus_query_error is None
        assert [w.window_id for w in await _next(windows)] == ["1"]


async def test_extension_vanishes_mid_run_and_returns(address: str, publish) -> None:
    """A gnome-shell restart: the name drops, then a new owner takes it."""
    ext = FakeExtension()
    await publish(ext)
    async with _running(_backend(lambda: address, RETRY_S=60.0, SAFETY_POLL_S=60.0)) as backend:
        focus = backend.watch_active_app(interval_s=0.01)
        assert (await _next(focus)).wm_class == "firefox"

        pending = asyncio.ensure_future(_next(focus))
        ext.vanish()
        await _until(lambda: backend._focus_query_error is not None)

        restarted = FakeExtension()
        restarted.active = CONSOLE
        await publish(restarted)
        assert (await pending).wm_class == "org.gnome.Console"
        assert backend._focus_query_error is None


async def test_reconnects_after_the_bus_itself_restarts() -> None:
    current: dict[str, str] = {}
    backend = _backend(lambda: current["address"], RETRY_S=0.05)
    async with private_bus() as first:
        current["address"] = first
        ext = FakeExtension()
        await ext.publish(first)
        await backend.start()
        focus = backend.watch_active_app(interval_s=0.01)
        assert (await _next(focus)).wm_class == "firefox"
        pending = asyncio.ensure_future(_next(focus))
        ext.vanish()
    await _until(lambda: backend._focus_query_error is not None)
    try:
        async with private_bus() as second:
            current["address"] = second
            ext = FakeExtension()
            ext.active = CONSOLE
            await ext.publish(second)
            assert (await pending).wm_class == "org.gnome.Console"
            assert backend._focus_query_error is None
            ext.vanish()
    finally:
        await backend.stop()


async def test_raise_calls_reach_the_extension(address: str, publish) -> None:
    ext = FakeExtension()
    await publish(ext)
    async with _running(_backend(lambda: address)) as backend:
        await backend.raise_window("1")
        with pytest.raises(RaiseWindowFailed) as excinfo:
            await backend.raise_window("gone")
        assert excinfo.value.window_id == "gone"
        assert await backend.raise_app("firefox") is True
        assert await backend.raise_app("gimp") is False
    assert ext.raises == [("window", "1"), ("window", "gone"), ("app", "firefox"), ("app", "gimp")]


async def test_raise_without_the_extension_is_a_bus_error(address: str) -> None:
    async with _running(_backend(lambda: address)) as backend:
        with pytest.raises(RuntimeError, match="ServiceUnknown"):
            await backend.raise_window("1")


async def test_queries_reuse_one_connection(address: str, publish) -> None:
    ext = FakeExtension()
    await publish(ext)
    async with _running(_backend(lambda: address)) as backend:
        first = await backend._session.bus()
        for _ in range(5):
            await backend.get_active_app()
            await backend._list_windows_once()
        assert await backend._session.bus() is first


def _session_services(locked: bool, blanked: bool) -> tuple[Any, Any]:
    from dbus_fast.constants import PropertyAccess
    from dbus_fast.service import ServiceInterface, dbus_property, method

    class ScreenSaver(ServiceInterface):
        def __init__(self) -> None:
            super().__init__("org.gnome.ScreenSaver")

        @method()
        def GetActive(self) -> "b":  # pyright: ignore[reportUndefinedVariable]
            return blanked

    class Login1Session(ServiceInterface):
        def __init__(self) -> None:
            super().__init__("org.freedesktop.login1.Session")

        @dbus_property(access=PropertyAccess.READ)
        def LockedHint(self) -> "b":  # pyright: ignore[reportUndefinedVariable]
            return locked

    return ScreenSaver(), Login1Session()


async def test_session_state_reads_over_the_persistent_links(address: str, monkeypatch) -> None:
    """A systemd user service has no ``XDG_SESSION_ID``; logind's ``auto``
    path still resolves it to the user's graphical session."""
    from dbus_fast.aio import MessageBus

    monkeypatch.delenv("XDG_SESSION_ID", raising=False)
    screensaver, login1 = _session_services(locked=True, blanked=True)
    bus = await MessageBus(bus_address=address).connect()
    bus.export("/org/gnome/ScreenSaver", screensaver)
    await bus.request_name("org.gnome.ScreenSaver")
    bus.export("/org/freedesktop/login1/session/auto", login1)
    await bus.request_name("org.freedesktop.login1")
    try:
        async with _running(_backend(lambda: address)) as backend:
            assert await backend._session_state_once() == SessionState(locked=True, blanked=True)
    finally:
        bus.disconnect()


async def test_login1_absent_reads_unlocked(address: str) -> None:
    from dbus_fast.aio import MessageBus

    screensaver, _ = _session_services(locked=True, blanked=True)
    bus = await MessageBus(bus_address=address).connect()
    bus.export("/org/gnome/ScreenSaver", screensaver)
    await bus.request_name("org.gnome.ScreenSaver")
    try:
        async with _running(_backend(lambda: address)) as backend:
            assert await backend._session_state_once() == SessionState(locked=False, blanked=True)
    finally:
        bus.disconnect()
