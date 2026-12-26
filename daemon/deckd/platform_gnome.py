from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from typing import TYPE_CHECKING, TypeVar

from .platform import (
    AppInfo,
    FocusBackendUnavailable,
    PlatformBackend,
    RaiseWindowFailed,
    SessionState,
    WindowInfo,
)

if TYPE_CHECKING:
    from dbus_fast import Message
    from dbus_fast.aio import MessageBus

log = logging.getLogger("deckd.platform_gnome")

_T = TypeVar("_T")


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
