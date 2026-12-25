from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from dbus_fast import Message
    from dbus_fast.aio import MessageBus

    # Type-only: ``protocol`` -> ``decks`` -> ``platform`` would cycle at
    # import time, and the base implementation never builds one.
    from .protocol import HealthIssue

log = logging.getLogger("deckd.platform")

_T = TypeVar("_T")


# Substrings, not exact names, so ``org.mozilla.firefox``, ``firefox-esr``
# and ``Navigator`` (Firefox's X11 wm_class) all count.
_BROWSER_MARKERS = (
    "firefox",
    "navigator",  # Firefox's X11 wm_class
    "mozilla",
    "librewolf",
    "waterfox",
    "zen",
    "chrome",
    "chromium",
    "brave",
    "edge",
    "vivaldi",
    "opera",
    "safari",
    "epiphany",  # GNOME Web
)


@dataclass(frozen=True)
class AppInfo:
    app_id: str | None
    wm_class: str | None
    title: str | None = None
    pid: int | None = None

    @property
    def identity(self) -> str:
        return self.app_id or self.wm_class or "unknown"

    @property
    def is_browser(self) -> bool:
        """Best-effort: it only gates the web-app badge, never deck
        resolution, so a miss costs a badge, not a wrong deck."""
        hay = f"{self.app_id or ''} {self.wm_class or ''}".casefold()
        return any(marker in hay for marker in _BROWSER_MARKERS)


@dataclass(frozen=True)
class WindowInfo:
    """One open window, enumerated by a platform backend.

    ``window_id`` is the platform's own window id, stringified: stable for
    the window's lifetime and opaque to the daemon and the client.
    """

    window_id: str
    wm_class: str | None
    gtk_application_id: str | None
    sandboxed_app_id: str | None
    title: str | None
    workspace: int | None
    minimized: bool
    app_name: str | None = None
    # Lets a now-playing row find its player's window by the MPRIS bus
    # owner's pid.
    pid: int | None = None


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


@dataclass(frozen=True)
class SessionState:
    """Session screen state, split in two on purpose.

    A single ``locked`` driven by ``org.gnome.ScreenSaver.GetActive`` would
    be wrong: that goes true for a blank that hasn't locked yet, and stays
    true forever when Automatic Screen Lock is off, so gating input on it
    would forfeit "wake my desktop from my phone".

    - ``locked`` — credentials are required. Drives the daemon-side refusal.
    - ``blanked`` — the screen is off. Drives only the client UI; input stays
      enabled so the first press wakes the screen.
    """

    locked: bool = False
    blanked: bool = False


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


class PlatformBackend:
    # Latest error of an ongoing focus-query failure streak, None when the
    # last poll succeeded. Maintained by :meth:`watch_active_app`.
    _focus_query_error: str | None = None

    def capabilities(self) -> frozenset[str]:
        """Capability flags the server reads once at startup.

        A missing flag means the matching wire frames are never produced,
        so the client shows that surface's empty state.
        """
        return frozenset({"watch_active_app"})

    def health_issues(self) -> "list[HealthIssue]":
        """OS-level problems that make input silently fail.

        Polled every few seconds, so it must be cheap and must re-probe on
        every call: a permission granted while the daemon runs has to clear
        the issue without a restart.
        """
        return []

    async def start(self) -> None:
        """Acquire long-lived resources needed before the first
        ``get_active_app`` call."""

    async def stop(self) -> None:
        """Release whatever ``start`` acquired."""

    async def watch_session_state(
        self, *, interval_s: float = 2.0
    ) -> AsyncIterator[SessionState]:
        """Yield a :class:`SessionState` on every locked/blanked transition.

        Only a backend that can really observe lock state may override this
        and advertise ``session_lock`` / ``session_blank``: the client's
        lock view is driven by the ``state`` frames, so a backend without
        them never strands the client in a lock view it can't clear.
        """
        raise UnimplementedCapability(
            "this backend does not implement watch_session_state",
            capability="session_lock",
        )
        yield  # type: ignore[unreachable]  # make this an async generator for override compat

    async def get_active_app(self) -> AppInfo:
        raise NotImplementedError

    async def watch_active_app(self, *, interval_s: float = 0.1) -> AsyncIterator[AppInfo]:
        # Query errors (extension not yet owning the bus name at login,
        # gnome-shell restart, a bus timeout) must not escape: an
        # exception here ends the generator and with it the server's
        # focus task, silently pinning every client to the default deck.
        # Log the first failure of a streak, wait it out, and resume.
        # The streak's latest error is kept on ``_focus_query_error`` so
        # ``/diag`` can report a watcher that is alive but not working.
        last: AppInfo | None = None
        while True:
            try:
                current = await self.get_active_app()
            except Exception as exc:
                if self._focus_query_error is None:
                    log.warning("focus query failed (will keep retrying): %s", exc)
                self._focus_query_error = str(exc) or type(exc).__name__
                await self._await_focus_change(interval_s, failing=True)
                continue
            if self._focus_query_error is not None:
                log.info("focus query recovered")
                self._focus_query_error = None
            if current != last:
                last = current
                yield current
            await self._await_focus_change(interval_s, failing=False)

    async def _await_focus_change(self, interval_s: float, *, failing: bool) -> None:
        """Return when the focus may have changed. A backend that is told
        about changes overrides this to wait for the notification."""
        await asyncio.sleep(interval_s)

    async def watch_windows(
        self, *, interval_s: float = 0.1
    ) -> AsyncIterator[Sequence[WindowInfo]]:
        """Enumerate every open window, polling at ``interval_s``.

        Each snapshot is most-recently-used first: the focused window, then
        the rest by last use (GNOME: ``get_user_time()``, as Mutter's own
        alt-tab list; KDE: stacking order, topmost first; macOS:
        front-to-back). Callers that take the first matching window
        (``raise_app``, the now-playing raise) rely on it.
        """
        raise UnimplementedCapability(
            "this backend does not implement watch_windows",
            capability="watch_windows",
        )
        yield  # type: ignore[unreachable]  # make this an async generator for override compat

    async def raise_window(self, window_id: str) -> None:
        """Raise (focus) the window a :meth:`watch_windows` snapshot named.

        Fire-and-forget: a stale id or a bus failure reaches the server as
        a diagnostic ``raise_failed`` event, never the user as an error.
        """
        raise UnimplementedCapability(
            "this backend does not implement raise_window",
            capability="raise_window",
        )

    async def raise_app(self, identity: str) -> bool:
        raise UnimplementedCapability(
            "this backend does not implement raise_app",
            capability="raise_app",
        )


class _BusLink:
    """A dbus-fast connection opened on first use and reopened on the
    first use after it drops, so callers never hold a dead bus."""

    CALL_TIMEOUT_S = 5.0

    def __init__(
        self,
        factory: "Callable[[], MessageBus]",
        *,
        on_connect: "Callable[[MessageBus], Awaitable[None]] | None" = None,
        on_disconnect: Callable[[], None] | None = None,
    ) -> None:
        self._factory = factory
        self._on_connect = on_connect
        self._on_disconnect = on_disconnect
        self._bus: "MessageBus | None" = None
        self._disconnect_watch: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()

    async def bus(self) -> "MessageBus":
        if self._bus is not None and self._bus.connected:
            return self._bus
        async with self._lock:
            if self._bus is not None and self._bus.connected:
                return self._bus
            self.close()
            bus = await self._factory().connect()
            try:
                if self._on_connect is not None:
                    await self._on_connect(bus)
            except Exception:
                bus.disconnect()
                raise
            self._bus = bus
            self._disconnect_watch = asyncio.create_task(self._watch_disconnect(bus))
            return bus

    async def _watch_disconnect(self, bus: "MessageBus") -> None:
        try:
            await bus.wait_for_disconnect()
        except Exception as exc:
            log.debug("bus connection lost: %s", exc)
        if self._on_disconnect is not None:
            self._on_disconnect()

    async def call(
        self,
        destination: str,
        path: str,
        interface: str,
        member: str,
        signature: str = "",
        body: Sequence[object] = (),
    ) -> list:
        """The reply body; an error reply raises ``RuntimeError``."""
        from dbus_fast import Message

        bus = await self.bus()
        reply = await asyncio.wait_for(
            bus.call(
                Message(
                    destination=destination,
                    path=path,
                    interface=interface,
                    member=member,
                    signature=signature,
                    body=list(body),
                )
            ),
            self.CALL_TIMEOUT_S,
        )
        _raise_for_error(reply, f"{interface}.{member}")
        return reply.body

    def close(self) -> None:
        if self._disconnect_watch is not None:
            self._disconnect_watch.cancel()
            self._disconnect_watch = None
        if self._bus is not None:
            try:
                self._bus.disconnect()
            except Exception as exc:
                log.debug("bus disconnect failed: %s", exc)
            self._bus = None


class GnomeShellFocusBackend(PlatformBackend):
    """Talks to the ``deckd-focus@local`` extension over one long-lived
    session-bus connection.

    An extension that declares ``WindowListChanged`` pushes every focus,
    title and window-list change, so the daemon re-reads on each signal and
    polls only as a safety net. An older extension is polled at the
    caller's interval, as before.
    """

    BUS_NAME = "org.deckd.Focus"
    OBJECT_PATH = "/org/deckd/Focus"
    INTERFACE = "org.deckd.Focus"
    FOCUS_SIGNAL = "ActiveWindowChanged"
    WINDOWS_SIGNAL = "WindowListChanged"
    SAFETY_POLL_S = 2.0
    RETRY_S = 1.0
    DBUS_INSTALL_HINT = (
        "The GNOME focus backend talks D-Bus through dbus-fast; install "
        "the '[dbus]' extra (`just setup` does)."
    )

    def __init__(
        self,
        *,
        bus_factory: "Callable[[], MessageBus] | None" = None,
        system_bus_factory: "Callable[[], MessageBus] | None" = None,
    ) -> None:
        self._session = _BusLink(
            bus_factory or _bus_factory("SESSION"),
            on_connect=self._subscribe,
            on_disconnect=self._wake_watchers,
        )
        self._system = _BusLink(system_bus_factory or _bus_factory("SYSTEM"))
        self._focus_changed = asyncio.Event()
        self._windows_changed = asyncio.Event()
        # None until the extension is introspected, and again whenever its
        # bus name changes hands (a gnome-shell restart, an upgrade).
        self._extension_pushes: bool | None = None
        self._probe_lock = asyncio.Lock()

    def capabilities(self) -> frozenset[str]:
        # The session pair is honest here: GNOME observes the blank
        # (org.gnome.ScreenSaver) and the lock (login1 LockedHint).
        return frozenset(
            {
                "watch_active_app",
                "watch_windows",
                "raise_window",
                "raise_app",
                "session_lock",
                "session_blank",
            }
        )

    async def start(self) -> None:
        """A bus that isn't up yet is not fatal: every query reconnects."""
        try:
            import dbus_fast  # noqa: F401
        except ImportError as exc:
            raise FocusBackendUnavailable(
                f"dbus-fast is not installed: {exc}", hint=self.DBUS_INSTALL_HINT
            ) from exc
        try:
            await self._session.bus()
        except Exception as exc:
            log.debug("session bus not reachable at start: %s", exc)

    async def stop(self) -> None:
        self._session.close()
        self._system.close()

    async def _subscribe(self, bus: "MessageBus") -> None:
        from dbus_fast import Message

        bus.add_message_handler(self._on_message)
        for rule in (
            f"type='signal',sender='{self.BUS_NAME}',"
            f"path='{self.OBJECT_PATH}',interface='{self.INTERFACE}'",
            "type='signal',sender='org.freedesktop.DBus',"
            "interface='org.freedesktop.DBus',member='NameOwnerChanged',"
            f"arg0='{self.BUS_NAME}'",
        ):
            reply = await bus.call(
                Message(
                    destination="org.freedesktop.DBus",
                    path="/org/freedesktop/DBus",
                    interface="org.freedesktop.DBus",
                    member="AddMatch",
                    signature="s",
                    body=[rule],
                )
            )
            _raise_for_error(reply, "AddMatch")
        self._extension_pushes = None
        self._wake_watchers()

    def _on_message(self, msg: "Message") -> None:
        from dbus_fast import MessageType

        if msg.message_type != MessageType.SIGNAL:
            return
        if (
            msg.interface == "org.freedesktop.DBus"
            and msg.member == "NameOwnerChanged"
            and msg.body
            and msg.body[0] == self.BUS_NAME
        ):
            self._extension_pushes = None
            self._wake_watchers()
        elif msg.interface == self.INTERFACE and msg.path == self.OBJECT_PATH:
            if msg.member == self.FOCUS_SIGNAL:
                self._focus_changed.set()
            elif msg.member == self.WINDOWS_SIGNAL:
                self._windows_changed.set()

    def _wake_watchers(self) -> None:
        self._focus_changed.set()
        self._windows_changed.set()

    async def _await_focus_change(self, interval_s: float, *, failing: bool) -> None:
        await self._await_change(self._focus_changed, interval_s, failing=failing)

    async def _await_change(
        self, event: asyncio.Event, interval_s: float, *, failing: bool
    ) -> None:
        if failing:
            timeout = max(interval_s, self.RETRY_S)
        else:
            if self._extension_pushes is None:
                async with self._probe_lock:
                    if self._extension_pushes is None:
                        self._extension_pushes = await self._probe_extension_pushes()
            timeout = self.SAFETY_POLL_S if self._extension_pushes else interval_s
        try:
            await asyncio.wait_for(event.wait(), timeout)
        except asyncio.TimeoutError:
            pass
        # Cleared before the caller's next query, so a signal that lands
        # during that query still wakes the following wait.
        event.clear()

    async def _probe_extension_pushes(self) -> bool | None:
        """Whether the extension declares ``WindowListChanged``; None when
        it can't be asked, so the next wait asks again."""
        from dbus_fast.introspection import Node

        try:
            (xml,) = await self._session.call(
                self.BUS_NAME,
                self.OBJECT_PATH,
                "org.freedesktop.DBus.Introspectable",
                "Introspect",
            )
            node = Node.parse(xml)
        except Exception as exc:
            log.debug("introspecting %s failed: %s", self.BUS_NAME, exc)
            return None
        pushes = any(
            iface.name == self.INTERFACE
            and any(sig.name == self.WINDOWS_SIGNAL for sig in iface.signals)
            for iface in node.interfaces
        )
        if not pushes:
            log.info(
                "%s extension predates %s; polling it. Update it with "
                "`just install-focus-extension` and log out/in.",
                self.BUS_NAME,
                self.WINDOWS_SIGNAL,
            )
        return pushes

    async def _call_extension(self, member: str, *args: str) -> object:
        body = await self._session.call(
            self.BUS_NAME,
            self.OBJECT_PATH,
            self.INTERFACE,
            member,
            "s" * len(args),
            args,
        )
        return _single(body, member)

    async def get_active_app(self) -> AppInfo:
        payload = _require(str, await self._call_extension("GetActiveWindow"))
        return _app_info_from_payload(json.loads(payload))

    async def watch_windows(
        self, *, interval_s: float = 0.1
    ) -> AsyncIterator[Sequence[WindowInfo]]:
        """Bus errors (extension not enabled yet, bus unreachable) yield an
        empty list and the loop keeps going, so a daemon started before
        the extension catches up once the bus replies.
        """
        last: Sequence[WindowInfo] | None = None
        while True:
            failing = False
            try:
                snapshot = await self._list_windows_once()
            except Exception as exc:  # surface bus failures without killing the watcher
                log.debug("watch_windows: %s", exc)
                snapshot = []
                failing = True
            if snapshot != last:
                last = snapshot
                yield snapshot
            await self._await_change(self._windows_changed, interval_s, failing=failing)

    async def _list_windows_once(self) -> list[WindowInfo]:
        payload = _require(str, await self._call_extension("ListWindows"))
        return [_window_info_from_payload(entry) for entry in json.loads(payload)]

    async def raise_window(self, window_id: str) -> None:
        """A ``false`` reply (the id retired before the tap) raises
        :class:`RaiseWindowFailed`; bus failures raise ``RuntimeError``."""
        if not _require(bool, await self._call_extension("RaiseWindow", window_id)):
            raise RaiseWindowFailed(window_id)

    async def raise_app(self, identity: str) -> bool:
        return _require(bool, await self._call_extension("RaiseApp", identity))

    async def watch_session_state(
        self, *, interval_s: float = 2.0
    ) -> AsyncIterator[SessionState]:
        """Poll GNOME's blank + lock state and yield on every transition.

        Polled rather than signal-subscribed because a poll self-heals
        when the bus drops; at a 2 s cadence it is cheap, and lock/blank
        changes only matter at human speed.
        """
        last: SessionState | None = None
        while True:
            try:
                state = await self._session_state_once()
            except Exception as exc:  # surface bus failures without killing the watcher
                log.debug("watch_session_state: %s", exc)
                state = None
            if state is not None and state != last:
                last = state
                yield state
            await asyncio.sleep(interval_s)

    async def _session_state_once(self) -> SessionState:
        blanked = await self._screensaver_active()
        locked = await self._login_locked_hint()
        return SessionState(locked=locked, blanked=blanked)

    async def _screensaver_active(self) -> bool:
        """``org.gnome.ScreenSaver.GetActive``: true for a plain blank as
        well as a lock, so it must never stand in for ``locked``."""
        body = await self._session.call(
            "org.gnome.ScreenSaver",
            "/org/gnome/ScreenSaver",
            "org.gnome.ScreenSaver",
            "GetActive",
        )
        return _require(bool, _single(body, "GetActive"))

    async def _login_locked_hint(self) -> bool:
        """``login1`` session ``LockedHint`` on the system bus.

        Cross-DE: also catches ``loginctl lock-session``. Needs
        ``XDG_SESSION_ID``; without it the lock half reads false.
        """
        session_id = os.environ.get("XDG_SESSION_ID", "")
        if not session_id:
            # Loud, because reading never-locked lets shell-out actions
            # keep running behind a locked screen.
            if not getattr(self, "_warned_no_session_id", False):
                self._warned_no_session_id = True
                log.warning(
                    "XDG_SESSION_ID unset; login1 LockedHint (session lock "
                    "detection, issue #160) cannot resolve — the daemon "
                    "will treat this session as never-locked. Start deckd "
                    "from inside the desktop session."
                )
            return False
        try:
            body = await self._system.call(
                "org.freedesktop.login1",
                f"/org/freedesktop/login1/session/{session_id}",
                "org.freedesktop.DBus.Properties",
                "Get",
                "ss",
                ("org.freedesktop.login1.Session", "LockedHint"),
            )
        except Exception as exc:
            log.debug("login1 LockedHint unreadable: %s", exc)
            return False
        return _require(bool, getattr(_single(body, "LockedHint"), "value", None))


class RaiseWindowFailed(RuntimeError):
    """The window manager declined the raise, almost always because the
    id retired between the snapshot and the tap. Distinct from a bus
    failure so the diagnostic can say which."""

    def __init__(self, window_id: str) -> None:
        super().__init__(f"window manager declined to raise window {window_id!r}")
        self.window_id = window_id


class FocusBackendUnavailable(RuntimeError):
    """A focus backend's mechanism (a binary, a D-Bus service) isn't
    usable. ``hint`` tells the user what to install or grant."""

    def __init__(self, message: str, *, hint: str = "") -> None:
        super().__init__(message)
        self.hint = hint


class UnimplementedCapability(RuntimeError):
    """The backend has no way to provide an opt-in capability (e.g. X11
    has no window enumeration).

    Unlike :class:`FocusBackendUnavailable` there is nothing for the user
    to install, so it carries no hint and the server swallows it.
    """

    def __init__(self, message: str, *, capability: str = "") -> None:
        super().__init__(message)
        self.capability = capability


# KDE Plasma Wayland: KWin scripts can only call D-Bus outbound, so the
# daemon owns org.deckd.Focus itself and the KWin script pushes into it.
# See docs/PLATFORM-PARITY.md for the rationale.


def _app_info_from_payload(data: dict) -> AppInfo:
    """Unknown keys are ignored (the KWin script adds a diagnostic ``uuid``)."""
    return AppInfo(
        app_id=data.get("app_id"),
        wm_class=data.get("wm_class"),
        title=data.get("title"),
        pid=data.get("pid"),
    )


def _window_info_from_payload(data: dict) -> WindowInfo:
    """Tolerates added or missing keys, so the extension and the daemon
    can be upgraded independently."""
    workspace = data.get("workspace")
    pid = data.get("pid")
    return WindowInfo(
        window_id=str(data.get("window_id", "")),
        wm_class=data.get("wm_class"),
        app_name=data.get("app_name"),
        gtk_application_id=data.get("gtk_application_id"),
        sandboxed_app_id=data.get("sandboxed_app_id"),
        title=data.get("title"),
        workspace=int(workspace) if isinstance(workspace, int) else None,
        minimized=bool(data.get("minimized", False)),
        pid=pid if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 else None,
    )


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


class X11FocusBackend(PlatformBackend):
    """Active window via ``xdotool``, on any X11 session."""

    X11_INSTALL_HINT = (
        "xdotool is required for focus detection on X11 — "
        "install it with your distro's package manager "
        "(apt / dnf / pacman)."
    )
    X11_RUNTIME_HINT = (
        "check that an X session is active (DISPLAY set, X server "
        "reachable); on a headless box the focus watcher is unavailable."
    )

    async def get_active_app(self) -> AppInfo:
        try:
            window_id = (await _run("xdotool", "getactivewindow")).strip()
            wm_class = (await _run("xdotool", "getwindowclassname", window_id)).strip() or None
            title = (await _run("xdotool", "getwindowname", window_id)).strip() or None
        except FileNotFoundError as exc:
            raise FocusBackendUnavailable(
                f"xdotool not found: {exc}",
                hint=self.X11_INSTALL_HINT,
            ) from exc
        except RuntimeError as exc:
            raise FocusBackendUnavailable(
                f"xdotool focus query failed: {exc}",
                hint=self.X11_RUNTIME_HINT,
            ) from exc
        return AppInfo(app_id=None, wm_class=wm_class, title=title)


def default_backend() -> PlatformBackend:
    if sys.platform == "darwin":
        from .platform_macos import MacFocusBackend

        return MacFocusBackend()
    if os.environ.get("XDG_SESSION_TYPE") == "x11":
        return X11FocusBackend()
    if _is_kde_wayland_session():
        return KdeFocusBackend()
    return GnomeShellFocusBackend()


def default_sensor_manager() -> "SensorManager":
    return SensorManager(
        [
            PsutilCpuPercentSensorSource(),
            PsutilMemoryPercentSensorSource(),
            PsutilSwapPercentSensorSource(),
            PsutilDiskPercentSensorSource(),
        ]
    )


def _is_kde_wayland_session() -> bool:
    """KDE on X11 is left to the xdotool backend. ``XDG_CURRENT_DESKTOP``
    is a colon-separated list whose case varies by distro."""
    if os.environ.get("XDG_SESSION_TYPE") != "wayland":
        return False
    desktops = os.environ.get("XDG_CURRENT_DESKTOP", "")
    return "KDE" in {part.upper() for part in desktops.split(":") if part}


async def _run(*args: str) -> str:
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    if proc.returncode != 0:
        message = stderr.decode().strip() or stdout.decode().strip()
        raise RuntimeError(f"{' '.join(args)} failed: {message}")
    return stdout.decode().strip()


def _bus_factory(bus_type: str) -> "Callable[[], MessageBus]":
    def make() -> "MessageBus":
        from dbus_fast import BusType
        from dbus_fast.aio import MessageBus

        return MessageBus(bus_type=BusType[bus_type])

    return make


def _raise_for_error(reply: "Message", what: str) -> None:
    from dbus_fast import MessageType

    if reply.message_type == MessageType.ERROR:
        detail = reply.body[0] if reply.body else ""
        raise RuntimeError(f"{what} failed: {reply.error_name}: {detail}")


def _single(body: list, what: str) -> object:
    if len(body) != 1:
        raise RuntimeError(f"unexpected {what} reply: {body!r}")
    return body[0]


def _require(kind: type[_T], value: object) -> _T:
    if not isinstance(value, kind):
        raise RuntimeError(f"expected a {kind.__name__} D-Bus reply, got {value!r}")
    return value
