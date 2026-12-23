"""Deck buttons that mirror an app's own toggles, read over AT-SPI (ADR-0015).

GIMP's toolbox is the motivating case: each tool slot is a toggle button,
the active tool's is checked, and each slot's description names the tool
on its face. AT-SPI is read raw over ``dbus-fast`` (no ``pyatspi``/GObject).
"""

from __future__ import annotations

import asyncio
import fnmatch
import logging
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Protocol

from .platform import AppInfo

if TYPE_CHECKING:
    from .decks import Deck, Widget

log = logging.getLogger(__name__)

# How often to re-read a watched app with no events in between. Events are
# the fast path; the poll is a backstop for a missed event or an app that
# appeared after the deck did. A snapshot costs ~20 ms against GIMP.
POLL_INTERVAL_S = 2.0
# Events arrive in bursts (one toggle unchecks, another checks, a
# description changes); wait this long after the first so one re-read
# covers the whole burst.
EVENT_DEBOUNCE_S = 0.05
# Back-off after the accessibility bus can't be reached at all.
CONNECT_RETRY_S = 10.0


@dataclass(frozen=True)
class Toggle:
    """``label`` falls back to the parent's description because GIMP's
    toolbox buttons are unnamed and their parent carries "<Tool> Tool: …".
    """

    label: str
    checked: bool


@dataclass(frozen=True)
class FaceState:
    """``face`` is 0 for the widget's own face and ``n`` for ``variants[n-1]``."""

    face: int
    active: bool


def _glob(pattern: str, text: str) -> bool:
    return fnmatch.fnmatchcase(text.casefold(), pattern.casefold())


def widget_has_control(widget: "Widget") -> bool:
    return widget.control is not None or bool(widget.variants)


def deck_has_controls(deck: "Deck") -> bool:
    return any(widget_has_control(w) for w in deck.widgets)


def resolve_face(widget: "Widget", toggles: list[Toggle]) -> FaceState | None:
    """A face matching a *checked* toggle wins outright; otherwise the first
    face matching any toggle is shown, unlit. ``None``: nothing matched."""
    controls: list[str | None] = [widget.control]
    controls.extend(v.control for v in widget.variants or [])
    on_screen: int | None = None
    for index, pattern in enumerate(controls):
        if pattern is None:
            continue
        for toggle in toggles:
            if not _glob(pattern, toggle.label):
                continue
            if toggle.checked:
                return FaceState(face=index, active=True)
            if on_screen is None:
                on_screen = index
    if on_screen is None:
        return None
    return FaceState(face=on_screen, active=False)


def resolve_deck_faces(deck: "Deck", toggles: list[Toggle]) -> dict[str, FaceState]:
    faces: dict[str, FaceState] = {}
    for widget in deck.widgets:
        if not widget_has_control(widget):
            continue
        state = resolve_face(widget, toggles)
        if state is not None:
            faces[widget.id] = state
    return faces


_VERSION_SUFFIX = re.compile(r"[-_ ]?\d+(\.\d+)*$")


def app_belongs_to_deck(deck: "Deck", app_name: str) -> bool:
    """Uses the deck's ``match`` rules; a trailing version (``gimp-3.2``) is
    also tried without it."""
    if not app_name:
        return False
    if deck.matches_identity(AppInfo(app_id=app_name, wm_class=None)):
        return True
    bare = _VERSION_SUFFIX.sub("", app_name)
    return bare != app_name and deck.matches_identity(AppInfo(app_id=bare, wm_class=None))


class ToggleSource(Protocol):
    async def connect(self, on_event: Callable[[str], None]) -> None:
        """Open the source. ``on_event(app)`` is called when ``app`` reports
        a toggle or description change."""
        ...

    async def apps(self) -> list[tuple[str, str]]:
        """``(app handle, app name)`` pairs."""
        ...

    async def toggles(self, app: str) -> list[Toggle]:
        """Every toggle button in ``app``. Raises if the app is gone."""
        ...

    async def close(self) -> None: ...


OnFacesChanged = Callable[[str, dict[str, FaceState]], Awaitable[None]]


class AppStateWatcher:
    """Keeps the faces of every watched deck in step with its app.

    The source is closed while nothing is watched, so deckd only listens
    on the accessibility bus while a deck needs it.
    """

    def __init__(
        self,
        source_factory: Callable[[], ToggleSource] | None,
        on_change: OnFacesChanged,
        *,
        poll_interval_s: float = POLL_INTERVAL_S,
        debounce_s: float = EVENT_DEBOUNCE_S,
        retry_s: float = CONNECT_RETRY_S,
    ) -> None:
        self._source_factory = source_factory
        self._on_change = on_change
        self._poll_interval_s = poll_interval_s
        self._debounce_s = debounce_s
        self._retry_s = retry_s
        self._decks: dict[str, "Deck"] = {}
        self._apps: dict[str, str] = {}  # deck id -> app handle
        self._faces: dict[str, dict[str, FaceState]] = {}
        self._source: ToggleSource | None = None
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._unavailable_logged = False

    @property
    def enabled(self) -> bool:
        return self._source_factory is not None

    def faces(self, deck_id: str) -> dict[str, FaceState]:
        return dict(self._faces.get(deck_id, {}))

    def watch(self, decks: list["Deck"]) -> None:
        wanted = {d.id: d for d in decks if d.id and deck_has_controls(d)}
        if wanted.keys() == self._decks.keys() and all(
            wanted[k] is self._decks[k] for k in wanted
        ):
            return
        for gone in self._decks.keys() - wanted.keys():
            self._apps.pop(gone, None)
            self._faces.pop(gone, None)
        # A reloaded deck (same id, new object) may have new globs: re-resolve.
        for deck_id, deck in wanted.items():
            if deck_id in self._decks and self._decks[deck_id] is not deck:
                self._apps.pop(deck_id, None)
        self._decks = wanted
        self._wake.set()

    def start(self) -> asyncio.Task[None] | None:
        if self._task is not None or not self.enabled:
            return None
        self._task = asyncio.create_task(self.run())
        return self._task

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None
        await self._close_source()

    def _on_event(self, app: str) -> None:
        if app in self._apps.values():
            self._wake.set()

    async def _close_source(self) -> None:
        source, self._source = self._source, None
        self._apps.clear()
        if source is not None:
            try:
                await source.close()
            except Exception:  # pragma: no cover - best effort
                log.debug("a11y source close failed", exc_info=True)

    async def _ensure_source(self) -> ToggleSource | None:
        if self._source is not None:
            return self._source
        assert self._source_factory is not None
        source = self._source_factory()
        try:
            await source.connect(self._on_event)
        except Exception as exc:
            if not self._unavailable_logged:
                log.warning("app state unavailable: accessibility bus not reachable (%s)", exc)
                self._unavailable_logged = True
            try:
                await source.close()
            except Exception:
                pass
            return None
        self._unavailable_logged = False
        self._source = source
        log.info("app state: listening on the accessibility bus")
        return source

    async def refresh(self) -> None:
        source = await self._ensure_source()
        if source is None:
            return
        unresolved = [d for d in self._decks.values() if d.id not in self._apps]
        if unresolved:
            try:
                apps = await source.apps()
            except Exception:
                log.debug("a11y: listing apps failed", exc_info=True)
                await self._close_source()
                return
            for deck in unresolved:
                for handle, name in apps:
                    if app_belongs_to_deck(deck, name):
                        self._apps[deck.id] = handle
                        log.info("app state: deck %s follows %s (%s)", deck.id, name, handle)
                        break
        for deck_id, deck in list(self._decks.items()):
            handle = self._apps.get(deck_id)
            faces: dict[str, FaceState] = {}
            if handle is not None:
                try:
                    toggles = await source.toggles(handle)
                except Exception:
                    log.info("app state: lost %s for deck %s", handle, deck_id)
                    self._apps.pop(deck_id, None)
                else:
                    faces = resolve_deck_faces(deck, toggles)
            if deck_id not in self._decks:
                continue  # unwatched while we were reading
            if faces != self._faces.get(deck_id, {}):
                self._faces[deck_id] = faces
                await self._on_change(deck_id, dict(faces))

    async def run(self) -> None:
        try:
            while True:
                if not self._decks:
                    await self._close_source()
                    self._wake.clear()
                    await self._wake.wait()
                    continue
                self._wake.clear()
                await self.refresh()
                timeout = self._poll_interval_s if self._source is not None else self._retry_s
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=timeout)
                    await asyncio.sleep(self._debounce_s)
                except asyncio.TimeoutError:
                    pass
        except asyncio.CancelledError:
            raise
        except Exception:  # pragma: no cover - keep the daemon alive
            log.exception("app state watcher crashed")


# AT-SPI enum values (at-spi2-core ``atspi-constants.h``).
_ROLE_TOGGLE_BUTTON = 62
_STATE_CHECKED = 4
_MATCH_ALL = 1
_MATCH_ANY = 2
_SORT_CANONICAL = 1
_NULL_PATH = "/org/a11y/atspi/null"
_ROOT_PATH = "/org/a11y/atspi/accessible/root"
_ACCESSIBLE = "org.a11y.atspi.Accessible"
# The two events that move a toolbox face: a slot's description changes
# when another tool takes it; ``checked`` moves when the active tool changes.
# Registered in AT-SPI's D-Bus form (what ``libatspi`` sends): the
# lower-case ``object:state-changed:checked`` form is silently ignored.
_EVENTS = ("Object:StateChanged:checked", "Object:PropertyChange:accessible-description")
_EVENT_MATCH = "type='signal',interface='org.a11y.atspi.Event.Object'"


class AtspiToggleSource:
    """Reads toggle buttons from apps on the AT-SPI accessibility bus."""

    def __init__(self) -> None:
        self._bus: Any = None
        self._handler: Callable[[Any], Any] | None = None

    async def _call(self, dest: str, path: str, iface: str, member: str, sig: str = "", body: list | None = None) -> list:
        from dbus_fast import Message, MessageType

        reply = await self._bus.call(
            Message(destination=dest, path=path, interface=iface, member=member, signature=sig, body=body or [])
        )
        if reply.message_type == MessageType.ERROR:
            raise RuntimeError(f"{iface}.{member} on {dest}{path}: {reply.error_name}")
        return reply.body

    async def _prop(self, dest: str, path: str, name: str) -> Any:
        (variant,) = await self._call(dest, path, "org.freedesktop.DBus.Properties", "Get", "ss", [_ACCESSIBLE, name])
        return variant.value

    async def connect(self, on_event: Callable[[str], None]) -> None:
        from dbus_fast import BusType, Message, MessageType
        from dbus_fast.aio import MessageBus

        session = await MessageBus(bus_type=BusType.SESSION).connect()
        try:
            reply = await session.call(
                Message(destination="org.a11y.Bus", path="/org/a11y/bus", interface="org.a11y.Bus", member="GetAddress")
            )
        finally:
            session.disconnect()
        if reply.message_type == MessageType.ERROR:
            raise RuntimeError(f"org.a11y.Bus.GetAddress: {reply.error_name}")
        self._bus = await MessageBus(bus_address=reply.body[0]).connect()

        def handler(msg: Any) -> None:
            if msg.message_type != MessageType.SIGNAL or msg.interface != "org.a11y.atspi.Event.Object":
                return None
            kind = msg.body[0] if msg.body else ""
            if (msg.member, kind) in {("StateChanged", "checked"), ("PropertyChange", "accessible-description")}:
                on_event(msg.sender)
            return None

        self._handler = handler
        self._bus.add_message_handler(handler)
        await self._call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "AddMatch", "s", [_EVENT_MATCH])
        for event in _EVENTS:
            try:
                await self._call("org.a11y.atspi.Registry", "/org/a11y/atspi/registry", "org.a11y.atspi.Registry", "RegisterEvent", "sass", [event, [], ""])
            except RuntimeError:
                # at-spi2-core before 2.46 takes the event name alone.
                await self._call("org.a11y.atspi.Registry", "/org/a11y/atspi/registry", "org.a11y.atspi.Registry", "RegisterEvent", "s", [event])

    async def apps(self) -> list[tuple[str, str]]:
        (children,) = await self._call("org.a11y.atspi.Registry", _ROOT_PATH, _ACCESSIBLE, "GetChildren")
        out: list[tuple[str, str]] = []
        for bus_name, path in children:
            try:
                out.append((bus_name, str(await self._prop(bus_name, path, "Name"))))
            except RuntimeError:
                continue  # app went away mid-listing
        return out

    async def toggles(self, app: str) -> list[Toggle]:
        roles = [0, 0, 0, 0]
        roles[_ROLE_TOGGLE_BUTTON // 32] |= 1 << (_ROLE_TOGGLE_BUTTON % 32)
        # MatchRule: states, statematch, attributes, attrmatch, roles,
        # rolematch, interfaces, ifacematch, invert. Unused criteria must be
        # MATCH_ALL (an empty set), not 0/INVALID, or nothing ever matches.
        rule = [[0, 0], _MATCH_ALL, {}, _MATCH_ALL, roles, _MATCH_ANY, [], _MATCH_ALL, False]
        (matches,) = await self._call(
            app, _ROOT_PATH, "org.a11y.atspi.Collection", "GetMatches", "(aiia{ss}iaiiasib)uib", [rule, _SORT_CANONICAL, 0, True]
        )
        toggles: list[Toggle] = []
        for bus_name, path in matches:
            try:
                (states,) = await self._call(bus_name, path, _ACCESSIBLE, "GetState")
                label = str(await self._prop(bus_name, path, "Name") or "")
                if not label:
                    label = str(await self._prop(bus_name, path, "Description") or "")
                if not label:
                    parent_bus, parent_path = await self._prop(bus_name, path, "Parent")
                    if parent_path != _NULL_PATH:
                        label = str(await self._prop(parent_bus, parent_path, "Description") or "")
            except RuntimeError:
                continue  # toggle destroyed mid-read
            checked = bool(states and states[0] & (1 << _STATE_CHECKED))
            toggles.append(Toggle(label=label, checked=checked))
        return toggles

    async def close(self) -> None:
        bus, self._bus = self._bus, None
        if bus is None:
            return
        if self._handler is not None:
            try:
                bus.remove_message_handler(self._handler)
            except Exception:
                pass
        bus.disconnect()
