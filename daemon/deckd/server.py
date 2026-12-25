from __future__ import annotations

import asyncio
import contextlib
import errno
import hmac
import logging
import secrets
import socket
import sys
import time
from dataclasses import dataclass, field, replace as dataclass_replace
from pathlib import Path
from typing import TYPE_CHECKING, Awaitable, Callable, Sequence

from aiohttp import WSCloseCode, WSMsgType, web
from aiohttp.typedefs import Handler
from pydantic import TypeAdapter, ValidationError

from . import __version__
from . import protocol as p
from .a11y import AppStateWatcher, FaceState, ToggleSource, deck_has_controls
from .actions import ActionContext, MacroOutcome, execute as run_action
from .input import (
    PermissionDenied,
    ScrollController,
    key_names,
    parse_key_combo,
    text_to_combos,
    unknown_key_tokens,
)
from .decks import (
    Action,
    Deck,
    DeckLoadError,
    DeckStore,
    icon_for_window,
    label_for_window,
    load_deck,
    load_decks,
    reconcile_and_write_deck,
    resolve_deck,
    slugify_deck_id,
    Widget,
)
from .media import MediaManager, MediaState, effective_art_token, position_at
from .mpris import (
    ChromeMediaState,
    DbusMprisBackend,
    MprisBackend,
    MprisCommandError,
    ROW_GONE as MPRIS_ROW_GONE,
    connect_mpris_backend,
)
from .mpris_art import resolve_mpris_art_async
from .player_raise import RaisePlan, plan_player_raise
from .origin import is_same_origin, normalize_allowed_origins, parse_origin
from .tasks import TaskSet
from .desktop_icons import CONTENT_TYPES as DESKTOP_ICON_CONTENT_TYPES, AppIconIndex, default_icon_index
from .diagnostics import (
    ActionRecord,
    MprisEventRecord,
    Metrics,
    MprisEvents,
    RecentActions,
    _desktop_env,
    _hostname,
    _os_pretty,
    build_diag_snapshot,
    build_decks_snapshot,
    build_mpris_players_snapshot,
)
from .events import (
    DiagnosticEvent,
    EventBus,
    correlation_id_var,
    correlation_scope,
    current_correlation_id,
    new_correlation_id,
)

if TYPE_CHECKING:
    from dbus_fast import BusType as BusTypeT
    from dbus_fast.aio import MessageBus

    from .bind import ResolvedBind
    from .input import KeySink
    from .decks import Macro
    from .platform import AppInfo, PlatformBackend, SensorManager, SensorReading, SessionState, WindowInfo

from . import PASSWORD_HEADER

log = logging.getLogger("deckd.server")

DEFAULT_APP_ID = "default"

WS_AUTH_TIMEOUT_S = 10.0

# The client mirrors this window so its confirm modal auto-dismisses in lockstep.
CONFIRM_TIMEOUT_S = 30.0

# Private-use close code (mnemonic for HTTP 401). The client keys off it in
# onclose because a browser may have dropped the rejection frame.
WS_CLOSE_UNAUTHORIZED = 4401

# Browsers coalesce a frame sent right before close with the close frame and drop it.
WS_AUTH_REJECT_GRACE_S = 0.25


def _validation_failed(exc: ValidationError) -> web.Response:
    """``400`` with only loc/msg/type: Pydantic's ``input``/``ctx`` can echo action payloads."""
    details = [
        {"loc": list(err["loc"]), "msg": err["msg"], "type": err["type"]}
        for err in exc.errors()
    ]
    return web.json_response(
        {"ok": False, "error": "validation failed", "details": details}, status=400
    )


_CLIENT_MESSAGES: TypeAdapter[p.ClientMessage] = TypeAdapter(p.ClientMessage)

# Bounds the ``error`` frame a hostile or very wrong message can provoke.
_BAD_MESSAGE_DETAIL_MAX = 500


def _bad_message_detail(exc: ValidationError) -> str:
    """Where and why a frame failed validation; Pydantic's ``input`` is left out
    so a rejected ``type`` frame never echoes its text."""
    parts = [
        f"{'.'.join(str(part) for part in err['loc']) or 'message'}: {err['msg']}"
        for err in exc.errors()
    ]
    return "; ".join(parts)[:_BAD_MESSAGE_DETAIL_MAX]


def _derivation_failed(loc: list[str | int], msg: str) -> web.Response:
    """``400`` for a filename-derivation failure Pydantic can't catch, in the same shape."""
    return web.json_response(
        {
            "ok": False,
            "error": "validation failed",
            "details": [{"loc": loc, "msg": msg, "type": "value_error"}],
        },
        status=400,
    )


class PortInUseError(RuntimeError):
    """Raised instead of aiohttp's raw EADDRINUSE traceback; ``__main__`` prints only this."""

    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        super().__init__(
            f"cannot bind {host}:{port} — another process is already "
            f"listening there (usually a stale deckd instance).\n"
            f"  find it:  ss -ltnp | grep {port}   (or: pgrep -af bin/deckd)\n"
            f"  stop it:  pkill -f bin/deckd\n"
            f"  or use another port:  deckd --port <N>"
        )


def _widget_sources(widget: "Widget") -> list[str]:
    """Every sensor source a widget displays, in declaration order."""
    if widget.kind == "meter" and widget.source:
        return [widget.source]
    if widget.kind == "stats" and widget.metrics:
        return [m.source for m in widget.metrics if m.source]
    return []


def _widget_uses_source(widget: "Widget", source: str) -> bool:
    return source in _widget_sources(widget)


def _action_primitive(action: "Action | None", macro: "Macro | None" = None) -> tuple[str, str | None]:
    """Map a widget's action to ``(primitive, command_text)`` for diagnostics."""
    if macro is not None:
        return "macro", f"{len(macro.steps)} steps"
    if action is None:
        return "press", None
    if action.shell is not None:
        return "shell", action.shell
    if action.terminal:
        return "terminal", None
    if action.key is not None:
        return "key", action.key
    if action.dbus is not None:
        return "dbus", action.dbus
    if action.applescript is not None:
        return "applescript", action.applescript
    if action.url is not None:
        return "url", action.url
    if action.text is not None:
        mode = action.text_mode or "simulate"
        return "text", f"[{mode}] {action.text[:40]}"
    return "press", None


def _url_host_for_log(bind: "ResolvedBind") -> str:
    return f"[{bind.host}]" if bind.is_ipv6 else bind.host


def _open_bind_sockets(
    binds: list["ResolvedBind"], port: int
) -> list[socket.socket]:
    """Pre-create one listening socket per bind, all on the same port.

    With ``port=0`` the kernel picks the first socket's port and the rest reuse
    it, so every address reports one port and a phone can pair.
    """
    opened: list[socket.socket] = []
    actual_port: int | None = None
    failed_host: str | None = None
    for bind in binds:
        family = bind.family
        host = bind.host
        sock: socket.socket | None = None
        try:
            sock = socket.socket(family, socket.SOCK_STREAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if family == socket.AF_INET6:
                # Otherwise ``::`` also claims the IPv4 port and the separate v4 bind fails.
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            sock.bind((host, actual_port if actual_port is not None else port))
            sock.listen(128)
        except OSError as exc:
            if sock is not None:
                sock.close()
            if exc.errno == errno.EADDRINUSE:
                # Busy before anything bound: the port is taken (caller raises PortInUseError).
                if actual_port is None:
                    for s in opened:
                        s.close()
                    failed_host = host
                    break
                log.warning("bind on %s:%d failed: %s", host, port, exc)
                continue
            log.warning("bind on %s:%d failed: %s", host, port, exc)
            continue
        if actual_port is None:
            actual_port = int(sock.getsockname()[1])
        opened.append(sock)
    if not opened and failed_host is not None:
        raise OSError(
            errno.EADDRINUSE, f"bind {failed_host}:{port} address already in use"
        )
    return opened


def _match_resolved(binds: list["ResolvedBind"], host: str) -> "ResolvedBind":
    """Map a bound address back to its bind spec so logs keep ``iface:wlan0``."""
    host = host.split("%", 1)[0]
    for b in binds:
        if b.host == host:
            return b
    return binds[0]


@dataclass
class PendingConfirm:
    """A withheld ``confirm: true`` press awaiting the client's verdict.

    Keyed by ``confirm_id``, not widget id, so overlapping presses of one widget stay distinct.
    """

    confirm_id: str
    widget_id: str
    widget: "Widget"
    ctx: "ActionContext"
    primitive: str
    command_text: str | None
    timeout_task: asyncio.Task[None]


class Session:
    """Per-WebSocket-connection state."""

    def __init__(self, ws: web.WebSocketResponse, server: "Server") -> None:
        self.ws = ws
        self.server = server
        # ``?deck=<name>`` demo pin.
        self.pinned_deck_id: str | None = None
        # Chrome view pin, set by ``select_view``; per-session because the chrome is per-client.
        self.view: str | None = None
        # ``None`` until ``enable_events``; then an allow-list where empty means every event.
        self.events_enabled: list[str] | None = None
        self.events_unsub: Callable[[], None] | None = None
        self.trace_id: str | None = None
        # Timeouts are cancelled on teardown, so a disconnect mid-confirm drops the action.
        self.pending_confirms: dict[str, PendingConfirm] = {}
        # Deck last rendered (``None`` after an error push); app-state snapshots target it.
        self.deck: Deck | None = None

    def _pinned_deck(self) -> Deck | None:
        """The deck a pin forces on this session, or ``None`` to follow focus.

        The chrome view pin wins over the demo pin. Re-resolved every call so a
        pin whose deck a reload removed falls through to the focus-driven deck.
        """
        decks = self.server.decks
        for pin in (self.view, self.pinned_deck_id):
            if pin is not None and pin in decks:
                return decks[pin]
        return None

    @property
    def current_deck(self) -> Deck:
        """The deck this session renders, so its presses hit what it shows."""
        pinned = self._pinned_deck()
        return pinned if pinned is not None else self.server.current_deck

    @property
    def app_id(self) -> str:
        pinned = self._pinned_deck()
        return pinned.id if pinned is not None else self.server.current_app_id

    async def send(self, message: p.ServerMessage) -> None:
        payload = message.model_dump()
        if isinstance(message, p.EventMessage) and self.trace_id:
            payload.setdefault("trace_id", self.trace_id)
        await self.ws.send_json(payload)

    async def send_event(self, event: DiagnosticEvent) -> None:
        """Push a diagnostic event if this session subscribed to it; never raises."""
        if self.events_enabled is None:
            return
        if self.events_enabled and event.name not in self.events_enabled:
            return
        msg = p.EventMessage(
            type="event",
            name=event.name,
            ts=event.ts,
            data=event.data,
            trace_id=event.correlation_id,
        )
        try:
            await self.send(msg)
        except (ConnectionResetError, RuntimeError, ConnectionError):
            pass

    async def push_current(self) -> None:
        deck = self.server.current_deck
        app_id = self.server.current_app_id
        error = self.server.current_error
        error_deck = self.server.current_error_deck
        error_widget = self.server.current_error_widget
        pin = self.pinned_deck_id
        pinned = self._pinned_deck()
        if pinned is not None:
            deck = pinned
            app_id = pinned.id
            error = None
            error_deck = None
            error_widget = None
        # A view whose deck a reload removed keeps the unpinned deck and reports
        # ``view not found`` instead of dropping the user out of their chrome.
        view_id = self.view
        view_error: str | None = None
        if self.view is not None and self.view not in self.server.decks:
            view_error = "view not found"
            error_deck = None
            error_widget = None
        # Badge fields ride even in the error path so the chrome stays branded
        # while the user fixes the YAML.
        icon = p.Icon.model_validate(deck.icon.model_dump()) if deck.icon else None
        # A pinned deck has no ``title:`` match token, so it never counts as a web app.
        focus_app = self.server.current_app
        web_app = bool(
            focus_app is not None
            and focus_app.is_browser
            and deck.matches_title(focus_app)
        )
        focused_app = None
        if focus_app is not None:
            focused_app = p.FocusedAppInfo(
                app_id=focus_app.app_id,
                wm_class=focus_app.wm_class,
                title=focus_app.title,
                is_browser=focus_app.is_browser,
            )
        # A pin means "frozen", so never report the default fallback underneath it.
        is_default = (
            self.server._current_is_default and pin is None and view_id is None
        )
        if error is not None:
            msg = p.DeckMessage(
                type="deck",
                app=app_id,
                view=view_id,
                overflow=deck.overflow,
                jogstrip_enabled=deck.jogstrip,
                display_name=deck.display_name,
                theme=deck.theme,
                icon=icon,
                web_app=web_app,
                focused_app=focused_app,
                is_default=is_default,
                host_platform="macos" if sys.platform == "darwin" else "linux",
                widgets=[],
                error=error,
                error_deck=error_deck,
                error_widget=error_widget,
            )
        else:
            widgets = [w.model_dump() for w in deck.widgets]
            msg = p.DeckMessage(
                type="deck",
                app=app_id,
                view=view_id,
                overflow=deck.overflow,
                jogstrip_enabled=deck.jogstrip,
                display_name=deck.display_name,
                theme=deck.theme,
                icon=icon,
                web_app=web_app,
                focused_app=focused_app,
                is_default=is_default,
                host_platform="macos" if sys.platform == "darwin" else "linux",
                widgets=widgets,
                # Unlike a deck error, a view error keeps the grid usable.
                error=view_error,
            )
        await self.send(msg)
        self.deck = deck if error is None else None
        if self.deck is not None and deck_has_controls(deck):
            await self.send(self.server.widget_state_message(deck.id))
        self.server.sync_app_state_watch()
        self.server._sync_sensor_subscriptions()
        if self.deck is not None:
            await self.server.send_meter_snapshot(self, self.deck)


class Server:
    def __init__(
        self,
        *,
        decks_dir: Path,
        host: str | None = None,
        port: int = 8765,
        bind: Sequence[str] | None = None,
        scroll: ScrollController | None = None,
        key_sink: "KeySink | None" = None,
        dbus_bus_factory: "Callable[[BusTypeT], MessageBus] | None" = None,
        focus_backend: "PlatformBackend | None" = None,
        overlay_dir: Path | None = None,
        password: str | None = None,
        allow_while_locked: bool = False,
        sensor_manager: "SensorManager | None" = None,
        media_manager: MediaManager | None = None,
        mpris_backend: MprisBackend | None = None,
        mpris_art_resolver: "Callable[[str | None], Awaitable[tuple[str, bytes] | None]] | None" = None,
        desktop_icons: AppIconIndex | None = None,
        app_state_source_factory: "Callable[[], ToggleSource] | None" = None,
        allowed_origins: Sequence[str] = (),
    ) -> None:
        self.decks_dir = decks_dir
        # Browser origins other than the daemon's own that may call it.
        self.allowed_origins = normalize_allowed_origins(allowed_origins)
        # A ``None`` factory (tests, macOS, no dbus-fast) leaves every button static.
        self.app_state = AppStateWatcher(app_state_source_factory, self._on_app_faces)
        self.overlay_dir = overlay_dir
        # ``None`` disables auth: every connection is authorized.
        self.password = password or None
        from .bind import parse_bind_specs

        if bind is not None:
            self._bind_specs: tuple[str, ...] = parse_bind_specs(bind)
        elif host is not None:
            self._bind_specs = parse_bind_specs([host])
        else:
            self._bind_specs = parse_bind_specs(None)
        # First bind spec: what /diag reports before ``start()`` resolves the binds.
        self.host = self._bind_specs[0]
        self.port = port
        self.app = web.Application(middlewares=[self._origin_guard])
        self.app.on_shutdown.append(self._close_sessions)
        self._mpris_art_resolver: Callable[[str | None], Awaitable[tuple[str, bytes] | None]] = (
            mpris_art_resolver or resolve_mpris_art_async
        )
        self.desktop_icons = desktop_icons or default_icon_index()
        self.metrics = Metrics()
        self.events = EventBus()
        self.recent_actions = RecentActions()
        self.mpris_events = MprisEvents()
        self._started_at = self.metrics.uptime_started_at
        self._last_focus: "AppInfo | None" = None
        self._focus_started_ok: bool | None = None
        self._focus_platform: str | None = None
        self._setup_routes()
        self._sessions: set[Session] = set()
        self.decks: DeckStore = load_decks(decks_dir, overlay_dir)
        self._current_app_id: str = DEFAULT_APP_ID
        self._current_deck: Deck = self.decks.default()
        self._current_is_default: bool = True
        self.mpris = mpris_backend
        # A deck uses ``nowplaying`` but MPRIS can't run here (no dbus-fast, or
        # no session bus) — an unsupported host, unlike having no ``nowplaying``
        # deck at all, which is just an unconfigured feature.
        self._mpris_unsupported = False
        # Only open the session bus when a deck uses ``nowplaying``.
        self._dbus_bus_factory = dbus_bus_factory
        if mpris_backend is None and dbus_bus_factory is not None:
            default = connect_mpris_backend(self.decks, dbus_bus_factory)
            if default is not None:
                self.mpris = default
        elif mpris_backend is None and self._has_nowplaying():
            # No bus factory means dbus-fast isn't installed, so no backend
            # can ever exist: unsupported host, not "nothing playing".
            self._mpris_unsupported = True
        # Bus signals arrive sync; the listener schedules the broadcast as a
        # task so it lands without waiting for the media-pump tick.
        if self.mpris is not None:
            self.mpris.set_chrome_media_listener(self._on_chrome_media_change)
            self.mpris.set_diagnostic_listener(self._on_mpris_diagnostic_event)
        self.scroll = scroll if scroll is not None else ScrollController()
        self.key_sink = key_sink
        self.dbus_bus_factory = dbus_bus_factory
        # Time every ``bus.call()`` into metrics. The bus object is returned
        # as-is so test fake factories still see their patched ``call()``.
        if dbus_bus_factory is not None:
            try:
                from dbus_fast.message import Message as DbusMessage
            except ImportError:
                # dbus-fast is an optional extra (absent on macOS).
                self.dbus_bus_factory = dbus_bus_factory
            else:
                original_factory = dbus_bus_factory

                def _timing_factory(bus_type: "BusTypeT") -> "MessageBus":
                    bus = original_factory(bus_type)
                    original_call = bus.call

                    async def _timed_call(message: DbusMessage) -> DbusMessage:
                        import asyncio
                        start = asyncio.get_event_loop().time()
                        try:
                            return await original_call(message)
                        finally:
                            self.metrics.record_dbcall(
                                asyncio.get_event_loop().time() - start
                            )

                    # Reassigning the bound method is the least-bad way to
                    # instrument dbus_fast latency from outside.
                    bus.call = _timed_call  # type: ignore[method-assign,assignment]
                    return bus

                self.dbus_bus_factory = _timing_factory
        self.focus_backend = focus_backend
        self._focus_task: asyncio.Task[None] | None = None
        self._decks_task: asyncio.Task[None] | None = None
        self._sensor_task: asyncio.Task[None] | None = None
        self._media_task: asyncio.Task[None] | None = None
        self._windows_task: asyncio.Task[None] | None = None
        self._session_state_task: asyncio.Task[None] | None = None
        self._health_task: asyncio.Task[None] | None = None
        self._health_issues: list[p.HealthIssue] = []
        self._tasks = TaskSet(log)
        # Start on "nothing wrong", which is also what a backend without lock
        # detection reports forever.
        self._session_locked = False
        self._session_blanked = False
        self._allow_while_locked = allow_while_locked
        self._current_error: str | None = None
        self._current_error_deck: str | None = None
        self._current_error_widget: str | None = None
        self._deckd_window_focused = False
        # Last pushed windows snapshot, to skip identical pushes on idle poll ticks.
        self._last_running_windows: list["WindowInfo"] | None = None
        # ``_subscribed_sources`` mirrors the refcounts we hold so subscribe and
        # unsubscribe stay balanced across deck changes.
        self.sensors: "SensorManager | None" = sensor_manager
        self._subscribed_sources: set[str] = set()
        self.media = media_manager
        # ``UinputSink`` is private, so duck-type on its device attribute.
        self.metrics.uinput_available = (
            1 if (key_sink is not None and hasattr(key_sink, "_device")) else 0
        )

    @property
    def current_deck(self) -> Deck:
        return self._current_deck

    @property
    def current_app_id(self) -> str:
        return self._current_app_id

    @property
    def current_app(self) -> "AppInfo | None":
        """The most recent focused app (``None`` before the first focus)."""
        return self._last_focus

    @property
    def current_error(self) -> str | None:
        return self._current_error

    @property
    def current_error_deck(self) -> str | None:
        return self._current_error_deck

    @property
    def current_error_widget(self) -> str | None:
        return self._current_error_widget

    def reload_decks(self) -> None:
        """Re-read every deck YAML; on failure keep the last-good store and record the error.

        Never raises: the next push renders the error state instead of the grid.
        """
        self.metrics.deck_reload_total += 1
        try:
            new_store = load_decks(self.decks_dir, self.overlay_dir)
        except DeckLoadError as exc:
            # A non-file failure (e.g. the decks dir vanished) has no deck/widget to name.
            self._current_error = exc.message
            self._current_error_deck = exc.deck
            self._current_error_widget = exc.widget
            self.metrics.deck_error_total += 1
            log.error("deck reload failed (keeping last-good): %s", exc)
            return
        self.decks = new_store
        try:
            new_deck = self.decks[self._current_app_id]
        except KeyError:
            self._current_app_id = DEFAULT_APP_ID
            new_deck = self.decks.default()
        self._current_deck = new_deck
        self._current_is_default = new_deck is self.decks.default()
        self._current_error = None
        self._current_error_deck = None
        self._current_error_widget = None
        self.metrics.deck_reload_ok_total += 1
        self._sync_sensor_subscriptions()
        log.info(
            "reloaded decks from %s%s",
            self.decks_dir,
            f" + {self.overlay_dir}" if self.overlay_dir else "",
        )
        self._tasks.spawn(
            self.events.emit(
                DiagnosticEvent(
                    name="deck_reload",
                    ts=time.time(),
                    data={
                        "dir": str(self.decks_dir),
                        "overlay_dir": str(self.overlay_dir)
                        if self.overlay_dir
                        else None,
                        "current_app_id": self._current_app_id,
                        "ok": True,
                    },
                    correlation_id=current_correlation_id(),
                )
            )
        )

    async def _push_to_all(self) -> None:
        """Push the current deck to every live session, skipping dead connections."""
        for session in list(self._sessions):
            try:
                await session.push_current()
            except ConnectionResetError:
                pass

    async def reload_and_push(self) -> None:
        self.reload_decks()
        await self._push_to_all()

    def _is_deckd_window(self, app: "AppInfo") -> bool:
        """True if ``app`` is the deckd client itself, whose focus must not switch decks.

        Matches the daemon's port in the title, or an exact ``deckd`` title so a
        tab that merely mentions deckd (e.g. the GitHub repo) doesn't count.
        """
        title = (app.title or "").strip()
        port = self.port
        if port and port > 0 and str(port) in title:
            return True
        return title.lower() == "deckd"

    async def _on_focus(self, app: "AppInfo") -> None:
        self._last_focus = app
        if self._is_deckd_window(app):
            self._deckd_window_focused = True
            self.metrics.focus_deckd_window_guard_total += 1
            log.debug("holding deck; deckd client window focused (%s)", app)
            return
        self._deckd_window_focused = False
        # A genuine (non-deckd) focus change re-resolves the deck, so a
        # `deckctl deck` override never sticks past the next real switch.
        new_deck = resolve_deck(self.decks, app)
        new_app_id = new_deck.id
        if new_app_id == self._current_app_id and new_deck is self._current_deck:
            return
        self.metrics.focus_events_total += 1
        log.info("focus -> %s (deck=%s)", app, new_app_id)
        self._current_app_id = new_app_id
        self._current_deck = new_deck
        self._current_is_default = new_deck is self.decks.default()
        self._sync_sensor_subscriptions()
        await self._push_to_all()
        self._tasks.spawn(
            self.events.emit(
                DiagnosticEvent(
                    name="focus_change",
                    ts=time.time(),
                    data={
                        "app_id": app.app_id,
                        "wm_class": app.wm_class,
                        "title": app.title,
                        "pid": app.pid,
                        "new_deck_id": new_app_id,
                    },
                    correlation_id=current_correlation_id(),
                )
            )
        )

    async def run_focus_watcher(self) -> None:
        """React to focus changes from the backend.

        ``start()`` is awaited first so a backend that owns a bus name (the KWin
        script) has it up before the script's initial push arrives; a start
        failure leaves the daemon on the default deck.
        """
        if self.focus_backend is None:
            return
        backend = self.focus_backend
        self._focus_platform = (
            getattr(backend, "platform", None)
            or getattr(backend, "_platform", None)
        )
        try:
            await backend.start()
        except Exception as exc:
            hint = getattr(exc, "hint", "")
            if hint:
                log.warning("focus backend start failed: %s (hint: %s)", exc, hint)
            else:
                log.warning("focus backend start failed: %s", exc)
            self._focus_started_ok = False
            return
        self._focus_started_ok = True
        try:
            initial = await backend.get_active_app()
        except Exception as exc:
            hint = getattr(exc, "hint", "")
            if hint:
                log.warning("initial focus query failed: %s (hint: %s)", exc, hint)
            else:
                log.warning("initial focus query failed: %s", exc)
            initial = None
        if initial is not None:
            await self._on_focus(initial)
        async for app in backend.watch_active_app():
            try:
                await self._on_focus(app)
            except Exception as exc:
                log.warning("focus handler error: %s", exc)

    def start_focus_watcher(self) -> asyncio.Task[None] | None:
        if self.focus_backend is None or self._focus_task is not None:
            return None
        self._focus_task = asyncio.create_task(self.run_focus_watcher())
        return self._focus_task

    async def run_windows_watcher(self) -> None:
        """Broadcast every changed window-list snapshot from the backend."""
        if self.focus_backend is None:
            return
        backend = self.focus_backend
        if "watch_windows" not in backend.capabilities():
            log.debug("watch_windows skipped: backend lacks capability")
            return
        try:
            async for snapshot in backend.watch_windows():
                try:
                    self._on_running_windows_change(snapshot)
                except Exception as exc:
                    log.warning("running-windows handler error: %s", exc)
        except NotImplementedError:
            log.debug("watch_windows not implemented on backend")
        except Exception as exc:
            log.warning("running-windows watcher exited: %s", exc)

    def _on_running_windows_change(
        self, snapshot: Sequence["WindowInfo"]
    ) -> None:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        # The backend's enumeration isn't debounced, so skip identical
        # snapshots on idle poll ticks.
        if self._last_running_windows is not None:
            if list(self._last_running_windows) == list(snapshot):
                return
        self._last_running_windows = list(snapshot)
        self._tasks.spawn(self._broadcast_running_windows(snapshot))

    def _running_windows_message(
        self, snapshot: Sequence["WindowInfo"]
    ) -> "p.RunningWindowsMessage":
        """Build a ``running_windows`` frame; labels re-derive per push so a
        deck reload needs no invalidation."""
        entries: list[p.WindowListEntry] = []
        for win in snapshot:
            label = label_for_window(self.decks, win)
            icon = icon_for_window(self.decks, win)
            entries.append(
                p.WindowListEntry(
                    window_id=win.window_id,
                    label=label,
                    icon=icon,
                )
            )
        return p.RunningWindowsMessage(type="running_windows", windows=entries)

    async def _broadcast_running_windows(
        self, snapshot: Sequence["WindowInfo"]
    ) -> None:
        """The windows list is global chrome: every session gets it, whatever it pinned."""
        if not self._sessions:
            return
        msg = self._running_windows_message(snapshot)
        dead: list[Session] = []
        for session in list(self._sessions):
            try:
                await session.send(msg)
            except (ConnectionResetError, RuntimeError, ConnectionError):
                dead.append(session)
        for session in dead:
            self._sessions.discard(session)

    async def push_running_windows_snapshot(self, session: Session) -> None:
        """Replay the last snapshot to a new session; the watcher only broadcasts on change."""
        backend = self.focus_backend
        if backend is None or "watch_windows" not in backend.capabilities():
            return
        if self._last_running_windows is None:
            return
        await session.send(self._running_windows_message(self._last_running_windows))

    def start_windows_watcher(self) -> asyncio.Task[None] | None:
        if self.focus_backend is None or self._windows_task is not None:
            return None
        if "watch_windows" not in self.focus_backend.capabilities():
            return None
        self._windows_task = asyncio.create_task(self.run_windows_watcher())
        return self._windows_task

    async def run_session_state_watcher(self) -> None:
        if self.focus_backend is None:
            return
        if not self._session_state_capable():
            log.debug("watch_session_state skipped: backend lacks capability")
            return
        try:
            async for state in self.focus_backend.watch_session_state():
                await self._on_session_state(state)
        except Exception as exc:
            log.warning("session-state watcher exited: %s", exc)

    async def _on_session_state(self, state: "SessionState") -> None:
        locked, blanked = state.locked, state.blanked
        if locked == self._session_locked and blanked == self._session_blanked:
            return
        self._session_locked = locked
        self._session_blanked = blanked
        log.info("session state: locked=%s blanked=%s", locked, blanked)
        try:
            await self.events.emit(
                DiagnosticEvent(
                    name="session_state",
                    ts=time.time(),
                    data={"locked": locked, "blanked": blanked},
                    correlation_id=current_correlation_id(),
                )
            )
        except Exception as exc:  # diagnostics must never gate the state push
            log.debug("session_state event emit failed: %s", exc)
        # Broadcast is a task: one slow client can't stall the watcher.
        self._tasks.spawn(
            self._broadcast_message(p.StateMessage(type="state", locked=locked, blanked=blanked))
        )

    async def _broadcast_message(self, msg: "p.ServerMessage") -> None:
        dead: list[Session] = []
        for session in list(self._sessions):
            try:
                await session.send(msg)
            except (ConnectionResetError, RuntimeError, ConnectionError):
                dead.append(session)
        for session in dead:
            self._sessions.discard(session)

    def _session_state_capable(self) -> bool:
        """True when the backend can observe either half of the session's screen state."""
        return bool(
            self.focus_backend is not None
            and {"session_lock", "session_blank"} & self.focus_backend.capabilities()
        )

    def _lock_gate_active(self) -> bool:
        """True when presses that target the focused window must refuse.

        Only ``locked`` gates: a blanked-but-unlocked screen must still take the
        first press so it wakes.
        """
        return self._session_locked and not self._allow_while_locked

    async def _send_media_error(
        self,
        session: Session,
        *,
        widget_id: str,
        player: str,
        message: str,
        retryable: bool = True,
    ) -> None:
        """Report a failed media command to the requesting session (one owner of the wire shape)."""
        try:
            await session.send(
                p.MediaErrorMessage(
                    type="media_error",
                    id=widget_id,
                    player=player,
                    message=message,
                    retryable=retryable,
                )
            )
        except (ConnectionResetError, RuntimeError, ConnectionError):
            pass

    async def _refuse_locked(self, session: Session, what: str, primitive: str) -> None:
        """Record a lock refusal and reply with an error frame, for a client
        that missed the state transition."""
        self._record_lock_refusal(what, primitive)
        try:
            await session.send(p.ErrorMessage(type="error", reason="screen_locked"))
        except (ConnectionResetError, RuntimeError, ConnectionError):
            pass

    def _record_lock_refusal(self, what: str, primitive: str) -> None:
        """Ring-buffer + metric half of :meth:`_refuse_locked`, shared with HTTP."""
        log.info("[gate] refusing %r %s; session locked", what, primitive)
        self.metrics.record_action(primitive, "lock_dropped")
        self.recent_actions.add(
            ActionRecord(
                ts=time.time(),
                deck_id=self._current_app_id,
                widget_id=str(what)[:64],
                primitive=primitive,
                outcome="lock_dropped",
                command_text=None,
                error="session locked",
            )
        )

    async def _report_permission_denied(
        self,
        session: Session,
        exc: PermissionDenied,
        *,
        primitive: str,
        widget_id: str | None,
        command_text: str | None = None,
    ) -> None:
        """Record an OS-refused action, toast this session, and re-poll health
        so the banner with the fix steps arrives with the toast."""
        log.info("[%s] refused by the OS: %s", primitive, exc.issue_id)
        self.metrics.record_action(primitive, "permission_denied")
        self.recent_actions.add(
            ActionRecord(
                ts=time.time(),
                deck_id=session.app_id,
                widget_id=(widget_id or primitive)[:64],
                primitive=primitive,
                outcome="permission_denied",
                command_text=command_text,
                error=exc.message,
            )
        )
        self._refresh_health()
        with contextlib.suppress(ConnectionResetError, RuntimeError, ConnectionError):
            await session.send(
                p.ActionErrorMessage(
                    type="action_error",
                    id=widget_id,
                    reason="permission_denied",
                    issue_id=exc.issue_id,
                    message=exc.message,
                )
            )

    async def push_session_state_snapshot(self, session: Session) -> None:
        """Replay session state to a new client.

        Capability-gated: a backend that can't observe the lock would send an
        all-false frame indistinguishable from "not locked".
        """
        backend = self.focus_backend
        if backend is None or not self._session_state_capable():
            return
        await session.send(
            p.StateMessage(
                type="state",
                locked=self._session_locked,
                blanked=self._session_blanked,
            )
        )

    def start_session_state_watcher(self) -> asyncio.Task[None] | None:
        if self._session_state_task is not None or not self._session_state_capable():
            return None
        self._session_state_task = asyncio.create_task(
            self.run_session_state_watcher()
        )
        return self._session_state_task

    # Polled because macOS has no notification for a TCC grant; polling lets
    # the banner clear on its own once the user flips the switch.
    HEALTH_POLL_INTERVAL_S = 3.0

    async def run_health_watcher(self, *, interval_s: float | None = None) -> None:
        """Poll the backend's health issues and broadcast on change."""
        backend = self.focus_backend
        if backend is None:
            return
        interval = self.HEALTH_POLL_INTERVAL_S if interval_s is None else interval_s
        failing = False
        while True:
            try:
                issues = await self._probe_health(backend)
            except Exception as exc:  # a broken probe must not end the poller
                if not failing:
                    log.warning("health probe failed (will keep retrying): %s", exc)
                failing = True
            else:
                failing = False
                await self._on_health_issues(issues)
            await asyncio.sleep(interval)

    @staticmethod
    async def _probe_health(backend: "PlatformBackend") -> "list[p.HealthIssue]":
        # Off the event loop: the macOS probes can shell out to osascript or block in TCC.
        return list(await asyncio.to_thread(backend.health_issues))

    def _refresh_health(self) -> None:
        """Re-poll health now, outside the watcher's cadence."""
        backend = self.focus_backend
        if backend is None:
            return

        async def once() -> None:
            try:
                issues = await self._probe_health(backend)
            except Exception as exc:
                log.debug("health refresh failed: %s", exc)
                return
            await self._on_health_issues(issues)

        self._tasks.spawn(once())

    async def _on_health_issues(self, issues: "list[p.HealthIssue]") -> None:
        """Record the latest list and broadcast it, only when it changed."""
        if issues == self._health_issues:
            return
        before = {i.id for i in self._health_issues}
        after = {i.id for i in issues}
        for issue_id in sorted(after - before):
            log.warning("health issue raised: %s", issue_id)
        for issue_id in sorted(before - after):
            log.info("health issue cleared: %s", issue_id)
        self._health_issues = issues
        try:
            await self.events.emit(
                DiagnosticEvent(
                    name="health_issues",
                    ts=time.time(),
                    data={"ids": sorted(after)},
                    correlation_id=current_correlation_id(),
                )
            )
        except Exception as exc:  # diagnostics must never gate the push
            log.debug("health_issues event emit failed: %s", exc)
        # A task, so one slow client can't stall the poller.
        self._tasks.spawn(
            self._broadcast_message(p.HealthMessage(type="health", issues=issues))
        )

    async def push_health_snapshot(self, session: Session) -> None:
        """Replay active issues to a new client; skipped when healthy (the client's default)."""
        if not self._health_issues:
            return
        await session.send(p.HealthMessage(type="health", issues=self._health_issues))

    def start_health_watcher(
        self, *, interval_s: float | None = None
    ) -> asyncio.Task[None] | None:
        if self._health_task is not None or self.focus_backend is None:
            return None
        self._health_task = asyncio.create_task(
            self.run_health_watcher(interval_s=interval_s)
        )
        return self._health_task

    async def run_decks_watcher(self) -> None:
        """Hot-reload decks when a YAML file in the decks dir or overlay changes."""
        try:
            from watchfiles import awatch
        except ImportError:
            log.warning("watchfiles not installed; decks hot-reload disabled")
            return
        watch_paths = [self.decks_dir]
        if self.overlay_dir is not None and self.overlay_dir.is_dir():
            watch_paths.append(self.overlay_dir)
        yaml_suffixes = {".yaml", ".yml"}
        async for changes in awatch(*watch_paths):
            if not any(Path(p).suffix in yaml_suffixes for _, p in changes):
                continue
            log.info("decks dir changed -> reload")
            try:
                await self.reload_and_push()
            except Exception as exc:
                # reload_decks already traps parse errors; anything reaching
                # here is a bug we want to see but not kill the watcher for.
                log.exception("unexpected reload failure: %s", exc)

    def start_decks_watcher(self) -> asyncio.Task[None] | None:
        if self._decks_task is not None:
            return None
        self._decks_task = asyncio.create_task(self.run_decks_watcher())
        return self._decks_task

    def _on_screen_meter_decks(self) -> list[Deck]:
        """:meth:`_on_screen_decks` de-duplicated by deck id, focus deck first."""
        decks: dict[str, Deck] = {}
        for deck in self._on_screen_decks():
            decks.setdefault(deck.id, deck)
        return list(decks.values())

    @staticmethod
    def _meters_for_source(deck: Deck, source: str) -> list[Widget]:
        """Every widget in ``deck`` that displays ``source``, in declaration order."""
        return [w for w in deck.widgets if _widget_uses_source(w, source)]

    def _active_sources(self) -> set[str]:
        """Sensors referenced by an on-screen deck (the focus deck plus pins).

        Unknown names are skipped, so a YAML typo leaves the meter stale
        instead of crashing the pump.
        """
        sources: set[str] = set()
        manager = self.sensors
        for deck in self._on_screen_meter_decks():
            for w in deck.widgets:
                for name in _widget_sources(w):
                    if manager is None or manager.has(name):
                        sources.add(name)
        return sources

    def _sync_sensor_subscriptions(self) -> None:
        """Reconcile manager subscriptions with the on-screen decks; idempotent."""
        manager = self.sensors
        if manager is None:
            return
        wanted = self._active_sources()
        for name in self._subscribed_sources - wanted:
            manager.unsubscribe(name)
        for name in wanted - self._subscribed_sources:
            manager.subscribe(name)
        self._subscribed_sources = wanted

    async def send_meter_snapshot(self, session: Session, deck: Deck) -> None:
        """Send the latest reading for each meter on ``deck``.

        The pump only pushes on change, so a new viewer would otherwise sit on
        an empty meter until the value next changes.
        """
        manager = self.sensors
        if manager is None:
            return
        for widget in deck.widgets:
            for name in _widget_sources(widget):
                if not manager.has(name):
                    continue
                reading = manager.latest(name)
                if reading is None:
                    continue
                try:
                    await session.send(self._widget_update_message(widget, reading))
                except (ConnectionResetError, RuntimeError, ConnectionError):
                    return

    async def run_sensor_pump(self) -> None:
        """Push ``widget_update`` frames when a reading or its stale flag changes.

        Keyed per ``(source, deck id, widget id)`` so two decks reusing a widget
        id stay apart.
        """
        manager = self.sensors
        if manager is None:
            return
        # A deck that comes back on screen gets its current values from
        # :meth:`send_meter_snapshot`, so this cache never needs pruning.
        last_pushed: dict[tuple[str, str, str], tuple[float, bool, str]] = {}

        async def tick() -> None:
            # Snapshot: a deck change can drop a source mid-iteration.
            for name in list(self._subscribed_sources):
                reading = manager.latest(name)
                if reading is None:
                    continue
                payload = (reading.value, reading.stale, reading.unit)
                for deck in self._on_screen_meter_decks():
                    for widget in self._meters_for_source(deck, name):
                        key = (name, deck.id, widget.id)
                        if last_pushed.get(key) == payload:
                            continue
                        # Cache only once delivered: a tick before any
                        # viewer would otherwise mark the value pushed,
                        # leaving the meter empty until it changes.
                        if not await self._broadcast_widget_update(
                            deck.id, widget, reading
                        ):
                            continue
                        last_pushed[key] = payload

        await self._run_pump("sensor pump", tick, self.SENSOR_PUMP_INTERVAL_S)

    SENSOR_PUMP_INTERVAL_S = 0.1
    MEDIA_PUMP_INTERVAL_S = 1.0
    PUMP_MAX_BACKOFF_S = 30.0

    async def _run_pump(
        self, name: str, tick: Callable[[], Awaitable[None]], interval_s: float
    ) -> None:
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
                    await asyncio.sleep(
                        min(interval_s * 2**failures, self.PUMP_MAX_BACKOFF_S)
                    )
                    continue
                if failures:
                    log.info("%s recovered after %d failed ticks", name, failures)
                    failures = 0
                await asyncio.sleep(interval_s)
        except asyncio.CancelledError:
            return

    @staticmethod
    def _widget_update_message(
        widget: Widget, reading: "SensorReading"
    ) -> p.WidgetUpdateMessage:
        return p.WidgetUpdateMessage(
            type="widget_update",
            id=widget.id,
            source=reading.source,
            value=reading.value,
            unit=reading.unit,
            stale=reading.stale,
        )

    async def _broadcast_widget_update(
        self, deck_id: str, widget: Widget, reading: "SensorReading"
    ) -> bool:
        """Send to every session rendering ``deck_id``.

        Returns ``False`` when nobody received it, so the pump doesn't cache
        the payload and pushes it once a viewer arrives.
        """
        targets = [
            s for s in self._sessions if s.deck is not None and s.deck.id == deck_id
        ]
        if not targets:
            return False
        msg = self._widget_update_message(widget, reading)
        sent = 0
        dead: list[Session] = []
        for session in targets:
            try:
                await session.send(msg)
                sent += 1
            except (ConnectionResetError, RuntimeError, ConnectionError):
                dead.append(session)
        for session in dead:
            self._sessions.discard(session)
        return sent > 0

    def sync_app_state_watch(self) -> None:
        """Point the app-state watcher at every on-screen deck; cheap and idempotent."""
        self.app_state.watch(self._on_screen_decks())

    def _on_screen_decks(self) -> list[Deck]:
        """The focus-driven deck, then each session's last-rendered deck
        (which differs for a pinned session). May repeat a deck."""
        decks: list[Deck] = [self._current_deck]
        decks.extend(s.deck for s in self._sessions if s.deck is not None)
        return decks

    def widget_state_message(self, deck_id: str) -> p.WidgetStateMessage:
        faces = self.app_state.faces(deck_id)
        return p.WidgetStateMessage(
            type="widget_state",
            deck=deck_id,
            widgets=[
                p.WidgetFace(id=widget_id, face=state.face, active=state.active)
                for widget_id, state in faces.items()
            ],
        )

    async def _on_app_faces(self, deck_id: str, faces: "dict[str, FaceState]") -> None:
        msg = self.widget_state_message(deck_id)
        for session in list(self._sessions):
            if session.deck is None or session.deck.id != deck_id:
                continue
            try:
                await session.send(msg)
            except (ConnectionResetError, RuntimeError, ConnectionError):
                self._sessions.discard(session)

    def _face_widget(self, widget: Widget, deck_id: str) -> Widget:
        """``widget`` with the action of the face the app shows now.

        Tapping the paint slot while GIMP shows Pencil selects the Pencil, not
        the Paintbrush the deck lists first.
        """
        if not widget.variants:
            return widget
        state = self.app_state.faces(deck_id).get(widget.id)
        if state is None or state.face == 0:
            return widget
        variant = widget.variants[state.face - 1]
        return widget.model_copy(update={"action": variant.action})

    def _media_widgets(self) -> list[Widget]:
        """Media widgets on any deck on screen, one per id (focus deck wins),
        so a pinned client's player is polled too."""
        found: dict[str, Widget] = {}
        for deck in self._on_screen_decks():
            for w in deck.widgets:
                if w.kind == "media":
                    found.setdefault(w.id, w)
        return list(found.values())

    def _find_media_widget(self, widget_id: str) -> Widget | None:
        for w in self._media_widgets():
            if w.id == widget_id:
                return w
        return None

    def _has_nowplaying(self) -> bool:
        # Any loaded deck, not the focused one: ``nowplaying`` lives in the
        # ``mpris`` chrome view, which a client pins and which is never the
        # focused app's deck.
        return any(
            w.kind == "nowplaying"
            for deck in self.decks.decks
            for w in deck.widgets
        )

    async def run_media_pump(self) -> None:
        if self.media is None and self.mpris is None:
            return
        last: dict[str, MediaState] = {}
        # A row that leaves the bus gets one ``available: false`` tombstone
        # so clients drop it instead of keeping the dead row forever.
        mpris_rows: set[str] = set()

        async def tick() -> None:
            nonlocal mpris_rows
            if self.media is not None:
                for widget in self._media_widgets():
                    config = widget.media_http
                    if config is None:
                        continue
                    state = await self.media.read(
                        widget.id,
                        host=config.host,
                        port=config.port,
                        password_ref=config.password_ref,
                    )
                    if last.get(widget.id) == state:
                        continue
                    if await self._broadcast_media_state(widget.id, state, widget.art_source or ["vlc"]):
                        last[widget.id] = state
            if self.mpris is not None and self._has_nowplaying():
                row_ids = self.mpris.row_ids()
                for row_id in row_ids:
                    state = await self._mpris_row_state(row_id)
                    if state is None or last.get(f"mpris.{row_id}") == state:
                        continue
                    if await self._broadcast_media_state(f"mpris.{row_id}", state, []):
                        last[f"mpris.{row_id}"] = state
                for gone in mpris_rows.difference(row_ids):
                    last.pop(f"mpris.{gone}", None)
                    await self._broadcast_media_state(
                        f"mpris.{gone}", MPRIS_ROW_GONE, []
                    )
                mpris_rows = set(row_ids)

        await self._run_pump("media pump", tick, self.MEDIA_PUMP_INTERVAL_S)

    def _raisable_windows(self) -> "list[WindowInfo] | None":
        """The windows snapshot when the backend can raise windows; ``None`` (X11,
        macOS, headless, no snapshot yet) leaves only MPRIS ``Raise``."""
        backend = self.focus_backend
        if backend is None or "raise_window" not in backend.capabilities():
            return None
        return self._last_running_windows

    async def _mpris_raise_plan(self, row_id: str) -> RaisePlan | None:
        """How the row's player would be raised now, or ``None`` for an unknown row."""
        window_hints = getattr(self.mpris, "window_hints", None)
        if window_hints is None:
            return None
        hints = await window_hints(row_id)
        if hints is None:
            return None
        return plan_player_raise(hints, self._raisable_windows())

    async def _mpris_row_state(self, row_id: str) -> MediaState | None:
        """``read_state`` plus ``can_raise``, recomputed every pump tick so the
        button follows the player's window opening and closing."""
        if self.mpris is None:
            return None
        state = await self.mpris.read_state(row_id)
        if state is None:
            return None
        plan = await self._mpris_raise_plan(row_id)
        can_raise = plan.available if plan is not None else None
        if state.can_raise != can_raise:
            state = dataclass_replace(state, can_raise=can_raise)
        return state

    async def _raise_mpris_row(self, row_id: str) -> str:
        """Bring the row's player to the front; return ``"window"`` or ``"mpris"``.

        deckd's own window raise goes first (the window may have closed since
        the snapshot); MPRIS ``Raise`` is the fallback when the player reports
        ``CanRaise``. The caller owns the locked-screen gate.
        """
        from .platform import RaiseWindowFailed

        plan = await self._mpris_raise_plan(row_id)
        if plan is None or self.mpris is None:
            raise MprisCommandError(row_id, "player disappeared")
        if plan.window_id is not None and self.focus_backend is not None:
            try:
                await self.focus_backend.raise_window(plan.window_id)
            except Exception as exc:
                reason = "declined" if isinstance(exc, RaiseWindowFailed) else "error"
                log.warning("raising %s's window %r failed: %s", row_id, plan.window_id, exc)
                await self._emit_raise_failed(plan.window_id, reason)
                if not plan.mpris_fallback:
                    raise MprisCommandError(
                        row_id, "couldn't bring the player to the front"
                    ) from exc
            else:
                self._on_mpris_diagnostic_event(
                    "command", row_id, {"command": "raise", "via": "window"}
                )
                return "window"
        if plan.mpris_fallback:
            await self.mpris.send_command(row_id, "raise")
            return "mpris"
        raise MprisCommandError(
            row_id, "this player can't be brought to the front", retryable=False
        )

    def _media_message(
        self, widget_id: str, state: MediaState, art_sources: list[str]
    ) -> "p.MediaStateMessage":
        # ``art_url`` is server-only (the proxy uses it); the client gets an
        # ``art_token`` derived from the enabled art sources instead.
        fields = dict(state.__dict__)
        fields.pop("art_url", None)
        fields.pop("art_fallback_url", None)
        fields["art_token"] = effective_art_token(state, art_sources)
        # ``Position`` never signals, so send it as of this send; the client
        # extrapolates from its receive time. The monotonic stamp is server-only.
        if fields.pop("position_sampled_at", None) is not None:
            fields["position"] = position_at(state, time.monotonic())
        return p.MediaStateMessage(type="media_state", id=widget_id, **fields)

    def _chrome_message(self, state: "ChromeMediaState") -> "p.ChromeMediaMessage":
        """Build a ``chrome_media`` frame; shared by the broadcast and snapshot paths."""
        return p.ChromeMediaMessage(
            type="chrome_media",
            available=state.available,
            playing=state.playing,
            playing_count=state.playing_count,
            supported=state.supported,
        )

    async def _broadcast_media_state(self, widget_id: str, state: MediaState, art_sources: list[str]) -> bool:
        if not self._sessions:
            return False
        msg = self._media_message(widget_id, state, art_sources)
        sent = 0
        dead: list[Session] = []
        for session in list(self._sessions):
            try:
                await session.send(msg)
                sent += 1
            except (ConnectionResetError, RuntimeError, ConnectionError):
                dead.append(session)
        for session in dead:
            self._sessions.discard(session)
        return sent > 0

    def _on_chrome_media_change(self, state: "ChromeMediaState") -> None:
        """Backend listener: bus signal handlers are sync, so schedule the broadcast as a task."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        self._tasks.spawn(self._broadcast_chrome_media(state))

    def _on_mpris_diagnostic_event(
        self, kind: str, row_id: str | None, data: dict[str, object]
    ) -> None:
        """Record an MPRIS bus event in the ring buffer, ``/metrics``, and the event stream."""
        if kind == "player_added":
            self.metrics.mpris_player_added_total += 1
        elif kind == "player_removed":
            self.metrics.mpris_player_removed_total += 1
        elif kind == "playback_changed":
            self.metrics.mpris_playback_changed_total += 1
        elif kind == "metadata_changed":
            self.metrics.mpris_metadata_changed_total += 1
        elif kind == "command":
            pass  # command counter is incremented at the route layer
        elif kind == "dbus_error":
            self.metrics.mpris_dbus_error_total += 1
        elif kind == "art_error":
            self.metrics.mpris_art_errors_total += 1
        self.mpris_events.add(
            MprisEventRecord(ts=time.time(), kind=kind, row_id=row_id, data=data)
        )
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        self._tasks.spawn(
            self.events.emit(
                DiagnosticEvent(
                    name="mpris",
                    ts=time.time(),
                    data={"kind": kind, "row_id": row_id, **data},
                    correlation_id=current_correlation_id(),
                )
            )
        )

    async def _broadcast_chrome_media(self, state: "ChromeMediaState") -> None:
        """No debounce: the backend fires only on owner changes and Playing-boundary crossings."""
        if not self._sessions:
            return
        msg = self._chrome_message(state)
        dead: list[Session] = []
        for session in list(self._sessions):
            try:
                await session.send(msg)
            except (ConnectionResetError, RuntimeError, ConnectionError):
                dead.append(session)
        for session in dead:
            self._sessions.discard(session)

    async def push_chrome_media_snapshot(self, session: Session) -> None:
        """Replay chrome-media state to a new session; the broadcast fires only on transitions.

        On an unsupported host (no dbus-fast, or the backend couldn't start)
        still send ``supported=False``: silence would read as "no media players
        detected" forever.
        """
        if self.mpris is None:
            if self._mpris_unsupported:
                await session.send(
                    p.ChromeMediaMessage(
                        type="chrome_media",
                        available=False,
                        playing=False,
                        playing_count=0,
                        supported=False,
                    )
                )
            return
        await session.send(self._chrome_message(self.mpris.chrome_media_snapshot()))

    async def push_media_snapshot(self, session: Session) -> None:
        """Replay MPRIS rows to a new or view-switched session.

        The pump broadcasts only on change, and a steadily playing track never
        changes, so without this a reload shows "no players detected"."""
        if self.mpris is None or not self._has_nowplaying():
            return
        for row_id in self.mpris.row_ids():
            state = await self._mpris_row_state(row_id)
            if state is None:
                continue
            with contextlib.suppress(
                ConnectionResetError, RuntimeError, ConnectionError
            ):
                await session.send(self._media_message(f"mpris.{row_id}", state, []))

    def start_sensor_pump(self) -> asyncio.Task[None] | None:
        if self.sensors is None or self._sensor_task is not None:
            return None
        # ``__init__`` doesn't subscribe, so do it before the pump's first tick.
        self._sync_sensor_subscriptions()
        self._sensor_task = asyncio.create_task(self.run_sensor_pump())
        return self._sensor_task

    def start_media_pump(self) -> asyncio.Task[None] | None:
        if (self.media is None and self.mpris is None) or self._media_task is not None:
            return None
        self._media_task = asyncio.create_task(self.run_media_pump())
        return self._media_task

    # Auth checks only the password in the ``hello`` frame / header, never the
    # peer IP, so it stays correct behind any proxy (Vite dev, TLS terminator).

    @property
    def _auth_required(self) -> bool:
        return self.password is not None

    def _check_password(self, candidate: str | None) -> bool:
        """Constant-time compare; always True when auth is disabled."""
        if not self._auth_required:
            return True
        if candidate is None:
            return False
        return hmac.compare_digest(candidate, self.password or "")

    def _http_authorized(self, req: web.Request) -> bool:
        ok = self._check_password(req.headers.get(PASSWORD_HEADER))
        if not ok:
            self._record_http_auth_failure(req)
        return ok

    def _record_http_auth_failure(self, req: web.Request) -> None:
        self.metrics.http_auth_failures_total += 1
        self._publish_auth_event("http_rejected", reason="bad_password", path=req.path)

    def _publish_auth_event(self, name: str, **data: object) -> None:
        """Emit an ``auth`` diagnostic event for a failed credentials check."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        self._tasks.spawn(
            self.events.emit(
                DiagnosticEvent(
                    name="auth",
                    ts=time.time(),
                    data={"outcome": name, **data},
                    correlation_id=current_correlation_id(),
                )
            )
        )

    async def _authenticate_ws(self, ws: web.WebSocketResponse) -> p.HelloMessage | None:
        """Require the first frame to be a ``hello`` with the right password;
        return it (it may carry a demo pin), or ``None``."""
        try:
            msg = await asyncio.wait_for(ws.receive(), timeout=WS_AUTH_TIMEOUT_S)
        except (asyncio.TimeoutError, ConnectionError):
            return None
        if msg.type != WSMsgType.TEXT:
            return None
        try:
            hello = p.HelloMessage.model_validate_json(msg.data)
        except ValidationError:
            self.metrics.ws_auth_failures_total += 1
            self._publish_auth_event("ws_rejected", reason="bad_hello_frame")
            return None
        if not self._check_password(hello.password):
            self.metrics.ws_auth_failures_total += 1
            self._publish_auth_event("ws_rejected", reason="bad_password")
            return None
        return hello

    def _pin_session(self, session: "Session", name: str | None) -> bool:
        """Apply a hello frame's ``?deck=`` demo pin; True if the pin changed.

        Resolved leniently (id, display name, any match token, any case) so
        ``tilix`` finds ``com.gexperts.Tilix``."""
        if not name:
            return False
        deck_id = self.decks.resolve_id(name)
        if deck_id is None:
            log.warning("ignoring unknown demo pin deck: %s", name)
            return False
        if session.pinned_deck_id == deck_id:
            return False
        session.pinned_deck_id = deck_id
        log.info("session pinned to deck %s (demo, requested %r)", deck_id, name)
        return True

    @web.middleware
    async def _origin_guard(
        self, request: web.Request, handler: Handler
    ) -> web.StreamResponse:
        """Refuse a request a page on another site sent through a visitor's
        browser: without this, ``--no-auth`` would let any site write a deck
        with a ``shell:`` button and press it over the WebSocket."""
        raw = request.headers.get("Origin")
        if raw is None or request.path == "/health":
            return await handler(request)
        origin = parse_origin(raw)
        if origin is not None and origin in self.allowed_origins:
            response = await handler(request)
            if not response.prepared:  # a WebSocket has already sent its headers
                response.headers["Access-Control-Allow-Origin"] = raw
                response.headers.add("Vary", "Origin")
            return response
        if origin is not None and is_same_origin(origin, request.headers):
            return await handler(request)
        log.warning(
            "refused %s %s from origin %r (host %r)",
            request.method, request.path, raw, request.headers.get("Host"),
        )
        return web.json_response(
            {
                "ok": False,
                "error": f"cross-origin request refused; to allow it, start deckd with --allow-origin {raw}",
            },
            status=403,
        )

    @staticmethod
    def _require_json(req: web.Request) -> web.Response | None:
        """``415`` unless the body is declared JSON. A cross-site form or
        ``text/plain`` fetch is a "simple request" that skips CORS preflight."""
        if req.content_type == "application/json":
            return None
        return web.json_response(
            {"ok": False, "error": "Content-Type must be application/json"}, status=415
        )

    def _setup_routes(self) -> None:
        self.app.router.add_get("/ws", self._ws_handler)
        self.app.router.add_get("/health", self._health)
        self.app.router.add_get("/diag", self._diag)
        self.app.router.add_get("/decks", self._decks_list)
        self.app.router.add_get("/actions/recent", self._actions_recent)
        self.app.router.add_get("/metrics", self._metrics)
        self.app.router.add_post("/reload", self._reload)
        self.app.router.add_post("/deck/{deck_id}", self._set_deck)
        self.app.router.add_put("/decks/{deck_id}", self._put_deck)
        self.app.router.add_post("/decks", self._post_deck)
        self.app.router.add_post("/decks/{deck_id}/rename", self._rename_deck)
        self.app.router.add_get("/keys", self._keys)
        self.app.router.add_post("/actions/try", self._try_action)
        # Unauthenticated: an <img> can't carry the password header and art is
        # low-value. Proxying means the phone never needs VLC's credentials.
        self.app.router.add_get("/media/{widget_id}/art", self._media_art)
        # Same rationale; the URL served is the row's own ``mpris:artUrl``,
        # never client-supplied.
        self.app.router.add_get("/mpris/{row_id}/art", self._mpris_art)
        # ``POST .../command`` is authed and accepts only the protocol's
        # validated command set, so nothing arbitrary can be invoked.
        self.app.router.add_get("/mpris/players", self._mpris_players)
        self.app.router.add_get("/mpris/events/recent", self._mpris_events_recent)
        self.app.router.add_post("/mpris/{row_id}/command", self._mpris_command)
        # The list is authed (it names installed apps). The icon isn't, since an
        # <img> can't carry the header, and it serves only indexed ids.
        self.app.router.add_get("/desktop-apps", self._desktop_apps)
        self.app.router.add_get("/desktop-apps/{desktop_id}/icon", self._desktop_app_icon)

    async def _health(self, _req: web.Request) -> web.Response:
        # Left open when auth is on: the Settings panel fetches it before the
        # password is entered, and it neither mutates state nor injects input.
        # The one route readable from any origin: a client built with an
        # off-origin ``VITE_DECKD_WS`` probes it before connecting.
        from .bind import url_for as _bind_url_for

        binds = self._resolved_binds()
        port = self._bound_port(_req)
        body = {
            "ok": True,
            # Readable before the password: the first thing a bug report needs.
            "version": __version__,
            "sessions": len(self._sessions),
            "app": self._current_app_id,
            "hostname": _hostname(),
            "os": _os_pretty(),
            "desktop": _desktop_env(),
            # ``bind`` is what the operator asked for, ``addresses`` what it
            # resolved to, ``url`` the preferred pairing URL (see ``bind.url_for``).
            "bind": list(self._bind_specs),
            "addresses": [f"{_url_host_for_log(b)}:{port}" for b in binds],
            "url": _bind_url_for(binds, port),
        }
        return web.json_response(body, headers={"Access-Control-Allow-Origin": "*"})

    async def _diag(self, req: web.Request) -> web.Response:
        # Unauthenticated like /health (no secrets) and deliberately uncached,
        # so ``watch -n1 curl`` sees live values.
        self.metrics.sessions_active = len(self._sessions)
        bound_port = self._bound_port(req)
        body = await build_diag_snapshot(
            server=self, started_at=self._started_at, bound_port=bound_port
        )
        return web.json_response(body)

    def _bound_port(self, req: web.Request | None = None) -> int:
        """The actually-listening port, which differs from ``self.port`` under
        ``--port 0``: resolved binds after ``start()``, else the runner's or the
        request's socket (``TestServer`` never calls ``start()``)."""
        resolved = getattr(self, "_bind_resolved", None)
        if resolved:
            return self.port
        runner = getattr(self, "_runner", None)
        if runner is not None and getattr(runner, "sites", None):
            # ``AppRunner.sites`` is a set: take the first site with a socket.
            for site in runner.sites:
                try:
                    abstract_server = site._server  # type: ignore[attr-defined]
                    sockets = (
                        getattr(abstract_server, "sockets", None)
                        if abstract_server is not None
                        else None
                    )
                    if sockets:
                        return int(sockets[0].getsockname()[1])
                except Exception:  # pragma: no cover -- defensive
                    continue
        if req is not None:
            try:
                sock = req.transport.get_extra_info("sockname")  # type: ignore[union-attr]
                if sock:
                    return int(sock[1])
            except Exception:
                pass
        return self.port

    def _resolved_binds(self) -> list["ResolvedBind"]:
        """The binds listened on; before ``start()`` (TestServer, early
        ``/health``) falls back to the first bind spec."""
        resolved = getattr(self, "_bind_resolved", None)
        if resolved:
            return [b for b, _ in resolved]
        from .bind import ResolvedBind

        family = socket.AF_INET6 if ":" in self.host else socket.AF_INET
        return [ResolvedBind(host=self.host, family=family, original=self.host)]

    def _bound_addresses(self, req: web.Request | None = None) -> list[tuple[str, int]]:
        port = self._bound_port(req)
        return [(b.host, port) for b in self._resolved_binds()]

    async def _decks_list(self, req: web.Request) -> web.Response:
        # Only authenticated editors get action bodies; anyone else gets a
        # summary without shell/dbus/key strings. Asking anonymously is
        # normal (CLI, Editor before a password is stored), but a wrong
        # password is a guess.
        candidate = req.headers.get(PASSWORD_HEADER)
        full = self._check_password(candidate)
        if not full and candidate is not None:
            self._record_http_auth_failure(req)
        body = build_decks_snapshot(self.decks, full=full)
        return web.json_response(body)

    async def _actions_recent(self, req: web.Request) -> web.Response:
        # Entries never carry command text: a ``type:`` action could leak
        # keystrokes through this route.
        try:
            limit = int(req.query.get("limit", "64"))
        except ValueError:
            limit = 64
        records = self.recent_actions.snapshot(limit)
        body = {"ok": True, "events": [r.to_wire() for r in records]}
        return web.json_response(body)

    async def _metrics(self, _req: web.Request) -> web.Response:
        self.metrics.sessions_active = len(self._sessions)
        body = self.metrics.render()
        return web.Response(text=body, content_type="text/plain", charset="utf-8")

    async def _mpris_players(self, _req: web.Request) -> web.Response:
        body = await build_mpris_players_snapshot(self.mpris, raise_via=self._mpris_raise_via)
        return web.json_response(body)

    async def _mpris_raise_via(self, row_id: str) -> str | None:
        """How ``raise`` would bring the row's player forward now
        (``"window"`` / ``"mpris"`` / ``None``), for ``/mpris/players``."""
        plan = await self._mpris_raise_plan(row_id)
        return plan.via if plan is not None and plan.available else None

    async def _mpris_events_recent(self, req: web.Request) -> web.Response:
        try:
            limit = int(req.query.get("limit", "64"))
        except ValueError:
            limit = 64
        records = self.mpris_events.snapshot(limit)
        body = {"ok": True, "events": [r.to_wire() for r in records]}
        return web.json_response(body)

    async def _mpris_command(self, req: web.Request) -> web.Response:
        # Only the protocol's validated command set is accepted, so a caller
        # can't invoke an arbitrary D-Bus method.
        if not self._http_authorized(req):
            return web.json_response({"ok": False, "error": "unauthorized"}, status=401)
        if (refused := self._require_json(req)) is not None:
            return refused
        if self.mpris is None:
            return web.json_response({"ok": False, "error": "no MPRIS backend"}, status=503)
        row_id = req.match_info["row_id"]
        try:
            payload = p.MprisCommandRequest.model_validate(await req.json() or {})
        except Exception as exc:
            return web.json_response(
                {"ok": False, "error": f"invalid body: {exc}"}, status=400
            )
        trace = req.headers.get("X-Deckd-Trace") or new_correlation_id()
        if payload.command == "raise":
            with correlation_scope(trace):
                return await self._mpris_raise_response(row_id)
        with correlation_scope(trace):
            try:
                await self.mpris.send_command(row_id, payload.command, payload.value)
                self.metrics.record_mpris_command(payload.command, ok=True)
                return web.json_response(
                    {"ok": True, "row_id": row_id, "command": payload.command}
                )
            except MprisCommandError as exc:
                self.metrics.record_mpris_command(payload.command, ok=False)
                log.warning("MPRIS command %s on %s failed: %s", payload.command, row_id, exc)
                if exc.message == "player disappeared":
                    status = 404
                elif not exc.retryable:
                    status = 422
                else:
                    status = 502
                return web.json_response({"ok": False, "error": exc.message}, status=status)
            except Exception as exc:
                self.metrics.record_mpris_command(payload.command, ok=False)
                log.warning("MPRIS command %s on %s failed: %s", payload.command, row_id, exc)
                return web.json_response(
                    {"ok": False, "error": repr(exc)}, status=502
                )

    async def _mpris_raise_response(self, row_id: str) -> web.Response:
        """The ``raise`` command: 423 while locked, 409 when nothing can raise the player."""
        if self._lock_gate_active():
            self._record_lock_refusal(f"mpris.{row_id}", "raise")
            return web.json_response({"ok": False, "error": "screen locked"}, status=423)
        try:
            via = await self._raise_mpris_row(row_id)
        except MprisCommandError as exc:
            self.metrics.record_mpris_command("raise", ok=False)
            log.info("MPRIS raise on %s failed: %s", row_id, exc)
            if exc.message == "player disappeared":
                status = 404
            elif not exc.retryable:
                status = 409
            else:
                status = 502
            return web.json_response({"ok": False, "error": exc.message}, status=status)
        except Exception as exc:
            self.metrics.record_mpris_command("raise", ok=False)
            log.warning("MPRIS raise on %s failed: %s", row_id, exc)
            return web.json_response({"ok": False, "error": repr(exc)}, status=502)
        self.metrics.record_mpris_command("raise", ok=True)
        return web.json_response(
            {"ok": True, "row_id": row_id, "command": "raise", "via": via}
        )

    async def _media_art(self, req: web.Request) -> web.StreamResponse:
        # An HTTP request carries no session, so look across every deck on
        # screen (a pinned client's media widget is not on the focus deck).
        widget = self._find_media_widget(req.match_info["widget_id"])
        if widget is None or self.media is None or widget.media_http is None:
            raise web.HTTPNotFound()
        config = widget.media_http
        art = await self.media.art(
            widget.id,
            host=config.host,
            port=config.port,
            password_ref=config.password_ref,
            sources=widget.art_source or ["vlc"],
        )
        if art is None:
            raise web.HTTPNotFound()
        content_type, data = art
        # The client cache-busts with ?token=<art_token>, so each URL is immutable.
        return web.Response(
            body=data,
            content_type=content_type,
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )

    async def _mpris_art(self, req: web.Request) -> web.StreamResponse:
        # Safe by construction: the URL served is the row's own ``art_url``,
        # never read off the request, and the resolver only handles
        # ``file://`` / ``http(s)://`` / ``data:``.
        if self.mpris is None:
            raise web.HTTPNotFound()
        row_id = req.match_info["row_id"]
        art = None
        for art_url in filter(None, (self.mpris.art_url(row_id), self.mpris.art_fallback_url(row_id))):
            art = await self._mpris_art_resolver(art_url)
            if art is not None:
                break
        if art is None:
            raise web.HTTPNotFound()
        content_type, data = art
        # Immutable for the same reason as ``/media/<id>/art``.
        return web.Response(
            body=data,
            content_type=content_type,
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )

    async def _desktop_apps(self, req: web.Request) -> web.Response:
        if not self._http_authorized(req):
            return web.json_response({"ok": False, "error": "unauthorized"}, status=401)
        # The (re)scan walks the XDG data dirs / .app bundles — tens of ms on
        # a real host — so keep it off the event loop.
        apps = await asyncio.to_thread(self.desktop_icons.apps)
        body = {"ok": True, "apps": [{"id": a.id, "name": a.name} for a in apps]}
        return web.json_response(body)

    async def _desktop_app_icon(self, req: web.Request) -> web.Response:
        # The id is only ever a key into the resolver's index; an unknown or
        # path-like id simply misses and 404s. On macOS this may convert the
        # app's icon to PNG on first request (sips / AppKit), hence the thread.
        path = await asyncio.to_thread(self.desktop_icons.icon_path, req.match_info["desktop_id"])
        if path is None:
            raise web.HTTPNotFound()
        try:
            data = await asyncio.to_thread(path.read_bytes)
        except OSError:
            raise web.HTTPNotFound()
        return web.Response(
            body=data,
            content_type=DESKTOP_ICON_CONTENT_TYPES[path.suffix],
            headers={
                # Not immutable: an app update can replace its icon in place.
                "Cache-Control": "public, max-age=86400",
                # Icons come from whatever apps are installed. Inside an
                # <img> an SVG can't run script, but opened top-level on the
                # daemon origin it could — and reach the stored password.
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
                "X-Content-Type-Options": "nosniff",
            },
        )

    async def _reload(self, req: web.Request) -> web.Response:
        if not self._http_authorized(req):
            return web.json_response({"ok": False, "error": "unauthorized"}, status=401)
        await self.reload_and_push()
        body: dict = {
            "ok": self._current_error is None,
            "sessions": len(self._sessions),
            "app": self._current_app_id,
        }
        if self._current_error is not None:
            body["error"] = self._current_error
        return web.json_response(body, status=200 if self._current_error is None else 400)

    async def _set_deck(self, req: web.Request) -> web.Response:
        if not self._http_authorized(req):
            return web.json_response({"ok": False, "error": "unauthorized"}, status=401)
        # Lenient like the ``?deck=`` pin, so pre-ADR-0016 ids (``match[0]``)
        # keep working in deckctl and scripts.
        name = req.match_info["deck_id"]
        deck_id = self.decks.resolve_id(name)
        if deck_id is None:
            return web.json_response(
                {"ok": False, "error": f"unknown deck: {name}"}, status=404
            )
        deck = self.decks[deck_id]
        await self._apply_deck_override(deck_id, deck)
        return web.json_response(
            {"ok": True, "app": deck_id, "sessions": len(self._sessions)}
        )

    async def _read_and_validate_deck(
        self, req: web.Request
    ) -> tuple[dict, Deck] | web.Response:
        """Shared ``PUT``/``POST`` preamble: auth, JSON parse, schema validation.

        Returns the raw snapshot and the validated ``Deck``, or an error
        response. Writes use the raw snapshot so omitted fields keep
        full-snapshot semantics.
        """
        if not self._http_authorized(req):
            return web.json_response({"ok": False, "error": "unauthorized"}, status=401)
        if (refused := self._require_json(req)) is not None:
            return refused
        try:
            snapshot = await req.json()
        except Exception:
            return web.json_response(
                {"ok": False, "error": "request body must be JSON"}, status=400
            )
        if not isinstance(snapshot, dict):
            return _derivation_failed([], "request body must be a JSON object")
        try:
            deck = Deck.model_validate(snapshot)
        except ValidationError as exc:
            return _validation_failed(exc)
        return snapshot, deck

    async def _put_deck(self, req: web.Request) -> web.Response:
        """``PUT /decks/{id}``: full-snapshot save onto a fresh on-disk re-read,
        so YAML comments survive.

        ``{id}`` is the file name (ADR-0016), so ``match`` may change, reorder
        or empty; renaming is ``POST /decks/{id}/rename``.
        """
        deck_id = req.match_info["deck_id"]
        path = self.decks.source_path(deck_id)
        if path is None:
            return web.json_response(
                {"ok": False, "error": f"unknown deck: {deck_id}"}, status=404
            )
        parsed = await self._read_and_validate_deck(req)
        if isinstance(parsed, web.Response):
            return parsed
        snapshot, _deck = parsed
        return self._write_and_echo(path, snapshot)

    async def _keys(self, req: web.Request) -> web.Response:
        """``GET /keys``: key names for the editor's key-combo field."""
        if not self._http_authorized(req):
            return web.json_response({"ok": False, "error": "unauthorized"}, status=401)
        return web.json_response({"ok": True, **key_names()})

    async def _try_action(self, req: web.Request) -> web.Response:
        """``POST /actions/try`` with ``{"action": {...}}``: run an unsaved action
        once against the focused window, as a press would.

        No new privilege: an authed client can already save any action and press
        it. Unlike a press, unknown key tokens are refused rather than dropped,
        because the point is to catch the typo before the deck is saved.
        """
        if not self._http_authorized(req):
            return web.json_response({"ok": False, "error": "unauthorized"}, status=401)
        try:
            body = await req.json()
        except Exception:
            return web.json_response({"ok": False, "error": "request body must be JSON"}, status=400)
        raw = body.get("action") if isinstance(body, dict) else None
        if not isinstance(raw, dict):
            return web.json_response({"ok": False, "error": "body must be {\"action\": {...}}"}, status=400)
        try:
            action = Action.model_validate(raw)
        except ValidationError as exc:
            return _validation_failed(exc)
        if action.key is not None:
            unknown = unknown_key_tokens(action.key)
            if unknown:
                return web.json_response(
                    {"ok": False, "error": f"unknown key: {', '.join(unknown)}", "unknown_keys": unknown},
                    status=400,
                )
        if self._lock_gate_active():
            return web.json_response({"ok": False, "error": "the desktop is locked"}, status=423)
        widget = Widget(id="editor:try", kind="button", action=action)
        primitive, command_text = _action_primitive(action)
        ctx = ActionContext(
            current_app=self._current_app_id,
            key_sink=self.key_sink,
            dbus_bus_factory=self.dbus_bus_factory,
            focus_backend=self.focus_backend,
        )
        try:
            await run_action(widget, ctx)
        except PermissionDenied as exc:
            outcome, error, status = "permission_denied", exc.message, 403
        except Exception as exc:  # noqa: BLE001
            log.warning("try action failed: %s", exc)
            outcome, error, status = "error", str(exc) or type(exc).__name__, 500
        else:
            outcome, error, status = "ok", None, 200
        self.metrics.record_action(primitive, outcome)
        self.recent_actions.add(
            ActionRecord(
                ts=time.time(),
                deck_id=self._current_app_id,
                widget_id="editor:try",
                primitive=primitive,
                outcome=outcome,
                command_text=command_text,
                error=error,
            )
        )
        if error is not None:
            return web.json_response({"ok": False, "error": error}, status=status)
        return web.json_response({"ok": True})

    async def _post_deck(self, req: web.Request) -> web.Response:
        """``POST /decks``: create a deck; 409 if its id or file exists.

        The id is the file name (ADR-0016): the body's ``id``, else slugified
        ``display_name`` ("Apple TV" → ``apple-tv``), else slugified ``match[0]``.
        """
        parsed = await self._read_and_validate_deck(req)
        if isinstance(parsed, web.Response):
            return parsed
        snapshot, _deck = parsed
        match = snapshot.get("match") or []
        explicit = snapshot.get("id")
        display_name = snapshot.get("display_name")
        loc: list[str | int]
        if isinstance(explicit, str) and explicit.strip():
            source = explicit
            loc = ["id"]
        elif isinstance(display_name, str) and display_name.strip():
            source = display_name
            loc = ["display_name"]
        elif match:
            source = match[0]
            loc = ["match", 0]
        else:
            return _derivation_failed(["match"], "a new deck needs an id, a display_name or a match pattern to name its file")
        try:
            stem = slugify_deck_id(source)
        except ValueError as exc:
            return _derivation_failed(loc, str(exc))
        new_path = self.decks_dir / f"{stem}.yaml"
        if stem in self.decks or new_path.exists() or new_path.with_suffix(".yml").exists():
            return web.json_response(
                {"ok": False, "error": f"deck already exists: {stem}"}, status=409
            )
        return self._write_and_echo(new_path, snapshot)

    async def _rename_deck(self, req: web.Request) -> web.Response:
        """``POST /decks/{id}/rename`` with ``{"id": "<new>"}``.

        The new id must already be what :func:`slugify_deck_id` would produce,
        so the name the user picked is the name they get rather than a silent
        rewrite of it.
        """
        if not self._http_authorized(req):
            return web.json_response({"ok": False, "error": "unauthorized"}, status=401)
        if (refused := self._require_json(req)) is not None:
            return refused
        deck_id = req.match_info["deck_id"]
        path = self.decks.source_path(deck_id)
        if path is None:
            return web.json_response({"ok": False, "error": f"unknown deck: {deck_id}"}, status=404)
        try:
            body = await req.json()
        except Exception:
            return web.json_response({"ok": False, "error": "request body must be JSON"}, status=400)
        new_id = body.get("id") if isinstance(body, dict) else None
        if not isinstance(new_id, str) or not new_id:
            return _derivation_failed(["id"], "id must be a non-empty string")
        try:
            clean = slugify_deck_id(new_id)
        except ValueError as exc:
            return _derivation_failed(["id"], str(exc))
        if clean != new_id:
            return _derivation_failed(["id"], f"not a valid deck file name; try {clean!r}")
        if deck_id == DEFAULT_APP_ID:
            return web.json_response(
                {"ok": False, "error": "the default deck can't be renamed"}, status=409
            )
        new_path = path.with_name(f"{new_id}{path.suffix}")
        if new_id in self.decks or new_path.exists() or new_path.with_suffix(".yml" if path.suffix == ".yaml" else ".yaml").exists():
            return web.json_response({"ok": False, "error": f"deck already exists: {new_id}"}, status=409)
        try:
            path.rename(new_path)
        except OSError as exc:
            log.error("deck rename failed %s -> %s: %s", path, new_path, exc)
            return web.json_response({"ok": False, "error": f"rename failed: {exc}"}, status=500)
        log.info("deck renamed %s -> %s", deck_id, new_id)
        if self._current_app_id == deck_id:
            self._current_app_id = new_id
        for session in self._sessions:
            if session.pinned_deck_id == deck_id:
                session.pinned_deck_id = new_id
        self.reload_decks()
        return web.json_response({"ok": True, "deck": load_deck(new_path).model_dump()})

    def _write_and_echo(self, path: Path, snapshot: dict) -> web.Response:
        """Reconcile-and-write ``snapshot``, echoing the canonical re-read;
        the file watcher owns the live-deck reload."""
        try:
            reconcile_and_write_deck(path, snapshot)
            canonical = load_deck(path)
        except DeckLoadError as exc:
            log.error("deck write/re-read failed for %s: %s", path, exc)
            return web.json_response(
                {"ok": False, "error": f"deck write failed: {exc}"}, status=500
            )
        except OSError as exc:
            log.error("deck write failed for %s: %s", path, exc)
            return web.json_response(
                {"ok": False, "error": f"deck write failed: {exc}"}, status=500
            )
        log.info("deck saved -> %s", path)
        return web.json_response(
            {"ok": True, "deck": canonical.model_dump()}
        )

    async def _apply_deck_override(self, deck_id: str, deck: Deck) -> None:
        """Force every client to ``deck`` until the next genuine focus change re-resolves."""
        self._current_app_id = deck_id
        self._current_deck = deck
        # Not focus-driven, so never report it as the default fallback.
        self._current_is_default = False
        log.info("deck override -> %s", deck_id)
        await self._push_to_all()

    async def _ws_handler(self, req: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=30)
        await ws.prepare(req)
        # Authenticate before adding the session or leaking any deck.
        session = Session(ws, self)
        trace = req.headers.get("X-Deckd-Trace")
        if self._auth_required:
            hello = await self._authenticate_ws(ws)
            if hello is None:
                log.info("ws auth failed from %s; closing", req.remote)
                # The client has often already closed the socket, so the
                # rejection is best-effort.
                with contextlib.suppress(ConnectionError, RuntimeError):
                    await ws.send_json({"type": "error", "reason": "unauthorized"})
                    # Browsers coalesce a data frame with an immediately
                    # following close and drop it, leaving the client
                    # reconnect-looping. Defend twice: a beat before closing,
                    # and a close code the client also reads as unauthorized.
                    await asyncio.sleep(WS_AUTH_REJECT_GRACE_S)
                    await ws.close(code=WS_CLOSE_UNAUTHORIZED, message=b"unauthorized")
                return ws
            # Auth consumed the hello, so apply its demo pin before the initial
            # push. (No-auth clients' hellos arrive via _dispatch instead.)
            self._pin_session(session, hello.deck)
            if not trace and hello.trace:
                trace = hello.trace
        if not trace:
            trace = new_correlation_id()
        session.trace_id = trace
        token = correlation_id_var.set(trace)
        try:
            await self._ws_loop(req, ws, session)
        finally:
            correlation_id_var.reset(token)
            if session.events_unsub is not None:
                session.events_unsub()
                session.events_unsub = None
        return ws

    async def _ws_loop(
        self, req: web.Request, ws: web.WebSocketResponse, session: Session
    ) -> None:
        self._sessions.add(session)
        log.info(
            "client connected (%d, app=%s)", len(self._sessions), self._current_app_id
        )
        try:
            await session.push_current()
            # Pumps and watchers broadcast only on change, so replay every
            # snapshot to this fresh session.
            await self.push_media_snapshot(session)
            await self.push_chrome_media_snapshot(session)
            await self.push_running_windows_snapshot(session)
            await self.push_session_state_snapshot(session)
            await self.push_health_snapshot(session)
            async for raw in ws:
                if raw.type != WSMsgType.TEXT:
                    continue
                await self._handle_frame(session, raw.data)
        finally:
            self._sessions.discard(session)
            self.sync_app_state_watch()
            self._sync_sensor_subscriptions()
            # Cancel pending confirm timeouts; the withheld actions are dropped.
            for pending in list(session.pending_confirms.values()):
                pending.timeout_task.cancel()
            session.pending_confirms.clear()
            log.info("client disconnected (%d remaining)", len(self._sessions))

    async def _handle_frame(self, session: Session, raw: str) -> None:
        """Parse and dispatch one text frame. Bad input and handler failures
        are answered with an ``error`` frame: closing the socket would reset
        the client's whole session over one message."""
        try:
            msg = _CLIENT_MESSAGES.validate_json(raw)
        except ValidationError as exc:
            detail = _bad_message_detail(exc)
            log.warning("rejected client message: %s", detail)
            await self._send_error(session, "bad_message", detail)
            return
        try:
            await self._dispatch(session, msg)
        except ConnectionError:
            raise
        except Exception:
            log.exception("handling client %s message failed", msg.type)
            await self._send_error(session, "internal_error")

    async def _send_error(
        self, session: Session, reason: str, detail: str | None = None
    ) -> None:
        with contextlib.suppress(ConnectionResetError, RuntimeError, ConnectionError):
            await session.send(p.ErrorMessage(type="error", reason=reason, detail=detail))

    async def _dispatch(self, session: Session, msg: p.ClientMessage) -> None:
        if isinstance(msg, p.PingMessage):
            await session.send(p.PongMessage(type="pong"))
            return
        if isinstance(msg, p.HelloMessage):
            log.info("client hello (token=%s)", bool(msg.token))
            if msg.trace:
                session.trace_id = msg.trace
                correlation_id_var.set(msg.trace)
            # No-auth path: the hello arrives here (after the initial push), so
            # applying a demo pin needs a re-push to switch this client over.
            if self._pin_session(session, msg.deck):
                await session.push_current()
            return
        if isinstance(msg, p.JogMessage):
            if self._lock_gate_active():
                return  # high-frequency scroll: drop, don't flood error frames
            self.scroll.jog(msg.id, msg.delta)
            return
        if isinstance(msg, p.JogEndMessage):
            if self._lock_gate_active():
                return
            self.scroll.jog_end(msg.id, msg.velocity)
            return
        if isinstance(msg, p.PadMessage):
            if self._lock_gate_active():
                await self._refuse_locked(session, "pad", "pad")
                return
            if self.key_sink is not None:
                self.key_sink.emit_pointer(msg.dx, msg.dy)
            return
        if isinstance(msg, p.PadTapMessage):
            if self._lock_gate_active():
                await self._refuse_locked(session, "pad_tap", "pad_tap")
                return
            if self.key_sink is not None:
                button = "right" if msg.fingers == 2 else "left"
                self.key_sink.emit_click(button, True)
                self.key_sink.emit_click(button, False)
            return
        if isinstance(msg, p.PadDragMessage):
            if self._lock_gate_active():
                await self._refuse_locked(session, "pad_drag", "pad_drag")
                return
            if self.key_sink is not None:
                self.key_sink.emit_click("left", msg.state == "start")
            return
        if isinstance(msg, p.TypeMessage):
            tmsg = msg
            if self._injection_blocked(tmsg.text):
                return
            # uinput is a kernel-level device the lock screen can't tell from a
            # real keyboard, so injected text would land on the unlock prompt.
            if self._lock_gate_active():
                await self._refuse_locked(session, tmsg.text, "type")
                return
            if self.key_sink is not None:
                try:
                    for combo in text_to_combos(tmsg.text):
                        self.key_sink.emit_key(combo)
                except PermissionDenied as exc:
                    # No command_text: typed text stays out of the ring.
                    await self._report_permission_denied(
                        session, exc, primitive="type", widget_id=None
                    )
            return
        if isinstance(msg, p.KeyMessage):
            kmsg = msg
            if self._injection_blocked(kmsg.combo):
                return
            if self._lock_gate_active():
                await self._refuse_locked(session, kmsg.combo, "key")
                return
            if self.key_sink is not None:
                try:
                    self.key_sink.emit_key(parse_key_combo(kmsg.combo))
                except PermissionDenied as exc:
                    await self._report_permission_denied(
                        session, exc, primitive="key", widget_id=None,
                        command_text=kmsg.combo,
                    )
            return
        if isinstance(msg, p.MediaCommandMessage):
            media_command = msg
            if media_command.id.startswith("mpris."):
                if self.mpris is None:
                    return
                row_id = media_command.id.removeprefix("mpris.")
                if media_command.command == "raise" and self._lock_gate_active():
                    # The lock screen won't hand focus over, so refuse explicitly.
                    await self._refuse_locked(session, media_command.id, "raise")
                    return
                try:
                    if media_command.command == "raise":
                        await self._raise_mpris_row(row_id)
                    else:
                        # ``value`` carries seek seconds, rate, or volume.
                        await self.mpris.send_command(
                            row_id, media_command.command, media_command.value
                        )
                    self.metrics.record_mpris_command(media_command.command, ok=True)
                except MprisCommandError as exc:
                    # The row may be gone, so name it from the cached Identity
                    # when possible.
                    self.metrics.record_mpris_command(media_command.command, ok=False)
                    log.warning("MPRIS command %s failed: %s", media_command.command, exc)
                    await self._send_media_error(
                        session,
                        widget_id=media_command.id,
                        player=self.mpris.identity(exc.row_id) or exc.row_id,
                        message=exc.message,
                        retryable=exc.retryable,
                    )
                except Exception as exc:
                    self.metrics.record_mpris_command(media_command.command, ok=False)
                    log.warning("MPRIS command %s failed: %s", media_command.command, exc)
                return
            if media_command.command == "raise":
                # Only an MPRIS row has a player window to raise.
                log.debug("ignoring raise for non-MPRIS id %r", media_command.id)
                return
            widget = self._find_widget(session.current_deck, media_command.id)
            if widget is None or self.media is None or widget.media_http is None:
                return
            config = widget.media_http
            try:
                await self.media.command(
                    widget.id,
                    media_command.command,
                    media_command.value if media_command.value is not None else 0.0,
                    host=config.host,
                    port=config.port,
                    password_ref=config.password_ref,
                )
            except Exception as exc:
                # Must not tear down the websocket (which would reset the
                # client UI); report it to the requesting session instead.
                log.warning("media command %s failed: %s", media_command.command, exc)
                await self._send_media_error(
                    session,
                    widget_id=media_command.id,
                    player=widget.label or widget.id,
                    message="player rejected the command",
                )
            return
        if isinstance(msg, p.SelectViewMessage):
            log.info("session selected view %r", msg.view)
            session.view = msg.view
            await session.push_current()
            await self.push_media_snapshot(session)
            return
        if isinstance(msg, p.ClearViewMessage):
            log.info("session cleared view")
            session.view = None
            await session.push_current()
            return
        if isinstance(msg, p.RaiseWindowMessage):
            if self._lock_gate_active():
                # Raising needs focus the lock screen won't grant.
                await self._refuse_locked(session, msg.window_id, "raise")
                return
            await self._dispatch_raise_window(msg)
            return
        if isinstance(msg, p.EnableEventsMessage):
            session.events_enabled = msg.events or []
            if session.events_unsub is None:
                async def _forward(event: DiagnosticEvent) -> None:
                    await session.send_event(event)

                session.events_unsub = self.events.subscribe(_forward)
            return
        if isinstance(msg, p.DisableEventsMessage):
            if session.events_unsub is not None:
                session.events_unsub()
                session.events_unsub = None
            session.events_enabled = None
            return
        if isinstance(msg, p.ConfirmResponseMessage):
            await self._handle_confirm_response(session, msg)
            return
        await self._dispatch_press(session, msg)

    async def _dispatch_raise_window(self, msg: "p.RaiseWindowMessage") -> None:
        """Route ``raise_window`` to the backend; every failure becomes a
        ``raise_failed`` event, never a torn-down websocket."""
        from .platform import RaiseWindowFailed, UnimplementedCapability

        backend = self.focus_backend
        if backend is None or "raise_window" not in backend.capabilities():
            await self._emit_raise_failed(msg.window_id, "unsupported")
            return
        try:
            await backend.raise_window(msg.window_id)
        except RaiseWindowFailed as exc:
            log.info("raise_window declined for %r", exc.window_id)
            await self._emit_raise_failed(msg.window_id, "declined")
        except UnimplementedCapability:
            await self._emit_raise_failed(msg.window_id, "unsupported")
        except Exception as exc:
            log.warning("raise_window failed for %r: %s", msg.window_id, exc)
            await self._emit_raise_failed(msg.window_id, "error")

    async def _emit_raise_failed(self, window_id: str, reason: str) -> None:
        await self.events.emit(
            DiagnosticEvent(
                name="raise_failed",
                ts=time.time(),
                data={"window_id": window_id, "reason": reason},
                correlation_id=current_correlation_id(),
            )
        )

    def _injection_blocked(self, what: str) -> bool:
        if not self._deckd_window_focused:
            return False
        log.info("[guard] dropping %r; deckd window focused", what)
        # Lets diagnostics tell a guard-suppressed press from one that ran.
        self.metrics.record_action("press", "guard_dropped")
        self.recent_actions.add(
            ActionRecord(
                ts=time.time(),
                deck_id=self._current_app_id,
                widget_id=str(what)[:64],
                primitive="press",
                outcome="guard_dropped",
                command_text=None,
                error=None,
            )
        )
        return True

    async def _dispatch_press(self, session: Session, press: p.PressMessage) -> None:
        # ``shell:``/``url:`` would bypass the lock screen and ``key:``/``type:``
        # would land on the unlock prompt. The client mirrors this policy; the
        # gate catches one that missed the transition.
        if self._lock_gate_active():
            await self._refuse_locked(session, press.id, "press")
            return
        # Resolve against the deck this client renders: a pinned session
        # (``?deck=`` or a chrome view) shows a deck other than the focus one.
        deck = session.current_deck
        deck_id = session.app_id
        widget = self._find_widget(deck, press.id)
        action_widget_id = press.id
        if widget is None and ":" in press.id:
            base_id, control = press.id.rsplit(":", 1)
            widget = self._find_widget(deck, base_id)
            if widget is not None and control in {"previous", "next", "volume_up", "volume_down"}:
                action_widget_id = control
        if widget is None:
            log.warning("press for unknown widget id=%s", press.id)
            self.metrics.record_action("press", "no_widget")
            self.recent_actions.add(
                ActionRecord(
                    ts=time.time(),
                    deck_id=deck_id,
                    widget_id=press.id,
                    primitive="press",
                    outcome="no_widget",
                    command_text=None,
                    error="unknown widget id",
                )
            )
            return
        ctx = ActionContext(
            current_app=deck_id,
            key_sink=self.key_sink,
            dbus_bus_factory=self.dbus_bus_factory,
            focus_backend=self.focus_backend,
        )
        if action_widget_id in {"previous", "next", "volume_up", "volume_down"}:
            # Transport sub-actions are never confirm-gated: a confirm on
            # "next track" is absurd.
            action = getattr(widget, f"{action_widget_id}_action")
            if action is None:
                self.metrics.record_action("press", "skipped")
                return
            # A copy: the deck is shared by every session and served by ``GET /decks``.
            try:
                await run_action(widget.model_copy(update={"action": action}), ctx)
            except PermissionDenied as exc:
                primitive, command_text = _action_primitive(action)
                await self._report_permission_denied(
                    session, exc, primitive=primitive, widget_id=press.id,
                    command_text=command_text,
                )
            return
        # A ``confirm: true`` press is withheld before running and before any
        # bookkeeping: the ring buffer and ``action`` event describe real runs.
        widget = self._face_widget(widget, deck.id)
        if widget.confirm:
            await self._begin_confirm(session, widget, ctx)
            return
        await self._run_confirmed_action(session, widget, ctx)

    async def _begin_confirm(
        self, session: Session, widget: "Widget", ctx: ActionContext
    ) -> None:
        """Send a confirm request and arm its timeout.

        A second press of the same widget supersedes the first.
        """
        confirm_id = secrets.token_urlsafe(12)
        primitive, command_text = _action_primitive(widget.action, widget.macro)
        # The superseded token's late response becomes an unknown-id no-op.
        for old in [
            p for p in session.pending_confirms.values() if p.widget_id == widget.id
        ]:
            old.timeout_task.cancel()
            session.pending_confirms.pop(old.confirm_id, None)
        timeout_task = asyncio.create_task(
            self._confirm_timeout(session, confirm_id, widget.id)
        )
        pending = PendingConfirm(
            confirm_id=confirm_id,
            widget_id=widget.id,
            widget=widget,
            ctx=ctx,
            primitive=primitive,
            command_text=command_text,
            timeout_task=timeout_task,
        )
        session.pending_confirms[confirm_id] = pending
        self._emit_confirm_event(pending, "requested")
        # Best-effort: a dropped session's pending task is cancelled on disconnect.
        with contextlib.suppress(ConnectionResetError, RuntimeError, ConnectionError):
            await session.send(
                p.ConfirmRequestMessage(
                    type="confirm_request",
                    confirm_id=confirm_id,
                    widget_id=widget.id,
                )
            )

    async def _confirm_timeout(
        self, session: Session, confirm_id: str, widget_id: str
    ) -> None:
        """Drop the pending confirm after ``CONFIRM_TIMEOUT_S``; the action never runs."""
        try:
            await asyncio.sleep(CONFIRM_TIMEOUT_S)
        except asyncio.CancelledError:
            return
        pending = session.pending_confirms.pop(confirm_id, None)
        if pending is None:
            return
        self._record_confirm_outcome(pending, "expired")

    async def _handle_confirm_response(
        self, session: Session, response: p.ConfirmResponseMessage
    ) -> None:
        """Run or cancel the pending action; unknown, expired or superseded tokens never run."""
        pending = session.pending_confirms.pop(response.confirm_id, None)
        if pending is None:
            log.debug("confirm_response for unknown id=%s; dropping", response.confirm_id)
            return
        pending.timeout_task.cancel()
        if response.decision == "confirm":
            # The screen may have locked while the prompt was up.
            if self._lock_gate_active():
                self._emit_confirm_event(pending, "lock_dropped")
                await self._refuse_locked(session, pending.widget_id, pending.primitive)
                return
            # Emit the verdict first so watchers see it before the ``action`` event.
            self._emit_confirm_event(pending, "confirmed")
            await self._run_confirmed_action(
                session, pending.widget, pending.ctx, confirm_id=pending.confirm_id
            )
            return
        # decision == "cancel"
        self._record_confirm_outcome(pending, "cancelled")

    def _record_confirm_outcome(self, pending: PendingConfirm, outcome: str) -> None:
        """Ring + event bookkeeping for verdicts where the action never ran."""
        assert outcome in {"cancelled", "expired"}
        self.recent_actions.add(
            ActionRecord(
                ts=time.time(),
                deck_id=pending.ctx.current_app,
                widget_id=pending.widget_id,
                primitive=pending.primitive,
                outcome=outcome,
                command_text=pending.command_text,
                error=None,
            )
        )
        self._emit_confirm_event(pending, outcome)

    def _emit_confirm_event(self, pending: PendingConfirm, outcome: str) -> None:
        """One ``confirm`` event per lifecycle point, joined by ``confirm_id``."""
        self._tasks.spawn(
            self.events.emit(
                DiagnosticEvent(
                    name="confirm",
                    ts=time.time(),
                    data={
                        "outcome": outcome,
                        "widget_id": pending.widget_id,
                        "deck_id": pending.ctx.current_app,
                        "confirm_id": pending.confirm_id,
                    },
                    correlation_id=current_correlation_id(),
                )
            )
        )

    async def _run_confirmed_action(
        self,
        session: Session,
        widget: "Widget",
        ctx: ActionContext,
        *,
        confirm_id: str | None = None,
    ) -> None:
        """Record, emit the ``action`` event, run, and forward any macro result."""
        action = widget.action
        macro = widget.macro
        primitive, command_text = _action_primitive(action, macro)
        self.metrics.record_action(primitive, "ok")
        self.recent_actions.add(
            ActionRecord(
                ts=time.time(),
                deck_id=ctx.current_app,
                widget_id=widget.id,
                primitive=primitive,
                outcome="ok",
                command_text=command_text,
                error=None,
            )
        )
        action_event_data: dict[str, object] = {
            "widget_id": widget.id,
            "deck_id": ctx.current_app,
            "primitive": primitive,
        }
        if confirm_id is not None:
            action_event_data["confirm_id"] = confirm_id
        self._tasks.spawn(
            self.events.emit(
                DiagnosticEvent(
                    name="action",
                    ts=time.time(),
                    data=action_event_data,
                    correlation_id=current_correlation_id(),
                )
            )
        )
        try:
            outcome = await run_action(widget, ctx)
        except PermissionDenied as exc:
            await self._report_permission_denied(
                session, exc, primitive=primitive, widget_id=widget.id,
                command_text=command_text,
            )
            return
        if isinstance(outcome, MacroOutcome) and outcome.outcome != "ok":
            self.metrics.record_action(primitive, outcome.outcome)
            self.recent_actions.add(
                ActionRecord(
                    ts=time.time(),
                    deck_id=ctx.current_app,
                    widget_id=widget.id,
                    primitive=primitive,
                    outcome=outcome.outcome,
                    command_text=command_text,
                    error=outcome.error,
                )
            )
        if outcome is not None:
            result_msg = p.MacroResultMessage(
                type="macro_result",
                id=widget.id,
                outcome=outcome.outcome,
                failed_step=outcome.failed_step,
                error=outcome.error,
            )
            with contextlib.suppress(ConnectionResetError, RuntimeError, ConnectionError):
                await session.send(result_msg)

    @staticmethod
    def _find_widget(deck: Deck, widget_id: str) -> Widget | None:
        """Callers serving a client pass ``session.current_deck``, which a pin
        may make differ from the focus-driven deck."""
        for w in deck.widgets:
            if w.id == widget_id:
                return w
        return None

    async def start(self) -> None:
        from .bind import ResolvedBind, resolve_bind

        resolved = resolve_bind(self._bind_specs)
        runner = web.AppRunner(self.app, access_log=None)
        await runner.setup()
        # Pre-bind one socket per resolved address (``iface:wlan0`` may yield
        # v4 + v6) so all share one port; separate sites given ``port=0`` would
        # each get their own ephemeral port, useless for pairing.
        try:
            server_sockets = _open_bind_sockets(resolved, self.port)
        except OSError as exc:
            await runner.cleanup()
            if exc.errno == errno.EADDRINUSE:
                raise PortInUseError(resolved[0].host, self.port) from exc
            raise
        if not server_sockets:
            await runner.cleanup()
            raise OSError(
                errno.EADDRINUSE,
                f"could not bind any of: {', '.join(self._bind_specs)}:{self.port}",
            )
        actual_port = int(server_sockets[0].getsockname()[1])
        if actual_port != self.port:
            self.port = actual_port
        opened: list[tuple["ResolvedBind", web.BaseSite]] = []
        for sock in server_sockets:
            site = web.SockSite(runner, sock)
            try:
                await site.start()
            except OSError as exc:
                if exc.errno == errno.EADDRINUSE:
                    await runner.cleanup()
                    raise PortInUseError(sock.getsockname()[0], self.port) from exc
                raise
            host, _port, *_ = sock.getsockname()
            bind = _match_resolved(resolved, host)
            opened.append((bind, site))
        self._bind_resolved = opened
        addresses = ", ".join(
            f"http://{_url_host_for_log(b)}:{self.port}/" for b, _ in opened
        )
        log.info(
            "listening on %s (ws=%s/ws); bind specs: %s",
            addresses,
            _url_host_for_log(opened[0][0]),
            ", ".join(self._bind_specs),
        )
        self._runner = runner
        # Start the bus before the pump's first ``row_ids()``; a failure leaves
        # the daemon running without MPRIS.
        if isinstance(self.mpris, DbusMprisBackend):
            try:
                await self.mpris.start()
            except Exception as exc:
                log.warning("MPRIS backend start failed: %s", exc)
                self.mpris = None
                # Structural, not "nothing playing": the client is told so
                # (see push_chrome_media_snapshot).
                self._mpris_unsupported = True
        self.start_decks_watcher()
        self.start_sensor_pump()
        self.start_media_pump()
        self.app_state.start()
        while True:
            await asyncio.sleep(3600)

    async def _close_sessions(self, _app: web.Application) -> None:
        # Shutdown waits on every open handler, and a WebSocket handler only
        # returns when its client hangs up, so close them from this side.
        await asyncio.gather(
            *(s.ws.close(code=WSCloseCode.GOING_AWAY, message=b"daemon shutting down") for s in list(self._sessions)),
            return_exceptions=True,
        )

    async def stop(self) -> None:
        await self.app_state.stop()
        for task in (self._focus_task, self._windows_task, self._session_state_task, self._health_task, self._decks_task, self._sensor_task, self._media_task):
            if task is not None:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
        await self._tasks.cancel_all()
        if self.focus_backend is not None:
            try:
                await self.focus_backend.stop()
            except Exception as exc:
                log.debug("focus backend stop failed: %s", exc)
        if self.sensors is not None:
            self.sensors.stop()
        if self.media is not None:
            self.media.stop()
        if self.mpris is not None and isinstance(self.mpris, DbusMprisBackend):
            try:
                await self.mpris.stop()
            except Exception as exc:
                log.debug("MPRIS backend stop failed: %s", exc)
        runner = getattr(self, "_runner", None)
        if runner is not None:
            await runner.cleanup()
        await self.scroll.close()
        if self.key_sink is not None:
            self.key_sink.close()
