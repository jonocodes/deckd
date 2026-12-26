"""The press pipeline: the screen-lock and deckd-window gates, the confirm
round-trip, running the action, and recording what happened.

Every collaborator is injected, so the rules run against fakes with no
aiohttp server: a session is anything that can ``send`` a frame and say
which deck it renders.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Protocol

from . import protocol as p
from .actions import ActionContext, MacroOutcome, action_label, execute as run_action
from .decks import Action, Deck, Widget
from .diagnostics import ActionRecord, Metrics, RecentActions
from .input import PermissionDenied
from .sessions import SEND_FAILURES

if TYPE_CHECKING:
    from .focus import FocusState

log = logging.getLogger("deckd.press")

# The client mirrors this window so its confirm modal auto-dismisses in lockstep.
CONFIRM_TIMEOUT_S = 30.0

# Sub-presses of a media widget (``player:next``), each running its own action.
TRANSPORT_CONTROLS = frozenset({"previous", "next", "volume_up", "volume_down"})


class PressSession(Protocol):
    @property
    def app_id(self) -> str: ...

    @property
    def current_deck(self) -> Deck: ...

    async def send(self, message: p.ServerMessage) -> None: ...


@dataclass
class ScreenState:
    """The session's screen state as the platform backend last reported it.

    Starts on "nothing wrong", which is also what a backend without lock
    detection reports forever.
    """

    locked: bool = False
    blanked: bool = False
    allow_while_locked: bool = False

    @property
    def gate_active(self) -> bool:
        """True when input that targets the focused window must refuse.

        Only ``locked`` gates: a blanked-but-unlocked screen must still take the
        first press so it wakes.
        """
        return self.locked and not self.allow_while_locked

    def update(self, locked: bool, blanked: bool) -> bool:
        """Adopt a reported state; True if it changed."""
        if (locked, blanked) == (self.locked, self.blanked):
            return False
        self.locked, self.blanked = locked, blanked
        return True


@dataclass
class PendingConfirm:
    """A withheld ``confirm: true`` press awaiting the client's verdict.

    Keyed by ``confirm_id``, not widget id, so overlapping presses of one widget stay distinct.
    """

    confirm_id: str
    widget_id: str
    widget: Widget
    ctx: ActionContext
    primitive: str
    command_text: str | None
    timeout_task: asyncio.Task[None]


def find_widget(deck: Deck, widget_id: str) -> Widget | None:
    """Callers serving a client pass ``session.current_deck``, which a pin
    may make differ from the focus-driven deck."""
    for w in deck.widgets:
        if w.id == widget_id:
            return w
    return None


class PressPipeline:
    """Turns a client's press into an action run, or a refusal, and records it.

    ``publish(name, data)`` fires a diagnostic event; ``face(widget, deck_id)``
    is the widget with the face the app shows now; ``on_permission_denied``
    runs after the OS refuses an action, so the health banner follows the toast.
    """

    def __init__(
        self,
        *,
        screen: ScreenState,
        focus: "FocusState",
        metrics: Metrics,
        recent_actions: RecentActions,
        action_context: Callable[[str], ActionContext],
        face: Callable[[Widget, str], Widget],
        publish: Callable[[str, dict[str, object]], None],
        on_permission_denied: Callable[[], None],
    ) -> None:
        self._screen = screen
        self._focus = focus
        self._metrics = metrics
        self._recent = recent_actions
        self._context = action_context
        self._face = face
        self._publish = publish
        self._on_permission_denied = on_permission_denied
        self._pending: dict[PressSession, dict[str, PendingConfirm]] = {}

    async def press(self, session: PressSession, press: p.PressMessage) -> None:
        # ``shell:``/``url:`` would bypass the lock screen and ``key:``/``type:``
        # would land on the unlock prompt. The client mirrors this policy; the
        # gate catches one that missed the transition.
        if await self.refuse_if_locked(session, press.id, "press"):
            return
        # Resolve against the deck this client renders: a pinned session
        # (``?deck=`` or a chrome view) shows a deck other than the focus one.
        deck = session.current_deck
        deck_id = session.app_id
        widget = find_widget(deck, press.id)
        action_widget_id = press.id
        if widget is None and ":" in press.id:
            base_id, control = press.id.rsplit(":", 1)
            widget = find_widget(deck, base_id)
            if widget is not None and control in TRANSPORT_CONTROLS:
                action_widget_id = control
        if widget is None:
            log.warning("press for unknown widget id=%s", press.id)
            self._metrics.record_action("press", "no_widget")
            self._record(deck_id, press.id, "press", "no_widget", error="unknown widget id")
            return
        ctx = self._context(deck_id)
        if action_widget_id in TRANSPORT_CONTROLS:
            # Transport sub-actions are never confirm-gated: a confirm on
            # "next track" is absurd.
            action = getattr(widget, f"{action_widget_id}_action")
            if action is None:
                self._metrics.record_action("press", "skipped")
                return
            # A copy: the deck is shared by every session and served by ``GET /decks``.
            try:
                await run_action(widget.model_copy(update={"action": action}), ctx)
            except PermissionDenied as exc:
                primitive, command_text = action_label(action)
                await self.report_permission_denied(
                    session, exc, primitive=primitive, widget_id=press.id,
                    command_text=command_text,
                )
            return
        # A ``confirm: true`` press is withheld before running and before any
        # bookkeeping: the ring buffer and ``action`` event describe real runs.
        widget = self._face(widget, deck.id)
        if widget.confirm:
            await self._begin_confirm(session, widget, ctx)
            return
        await self._run(session, widget, ctx)

    async def respond(self, session: PressSession, response: p.ConfirmResponseMessage) -> None:
        """Run or cancel the pending action; unknown, expired or superseded tokens never run."""
        pending = self._pending.get(session, {}).pop(response.confirm_id, None)
        if pending is None:
            log.debug("confirm_response for unknown id=%s; dropping", response.confirm_id)
            return
        pending.timeout_task.cancel()
        if response.decision == "confirm":
            # The screen may have locked while the prompt was up.
            if self._screen.gate_active:
                self._emit_confirm_event(pending, "lock_dropped")
                await self._refuse_locked(session, pending.widget_id, pending.primitive)
                return
            # Emit the verdict first so watchers see it before the ``action`` event.
            self._emit_confirm_event(pending, "confirmed")
            await self._run(session, pending.widget, pending.ctx, confirm_id=pending.confirm_id)
            return
        self._record_confirm_outcome(pending, "cancelled")

    def forget(self, session: PressSession) -> None:
        """Drop a disconnected session's pending confirms; their actions never run."""
        for pending in self._pending.pop(session, {}).values():
            pending.timeout_task.cancel()

    async def refuse_if_locked(self, session: PressSession, what: str, primitive: str) -> bool:
        """When the lock gate is up, record the refusal and reply with an
        error frame (for a client that missed the transition); True if refused."""
        if not self._screen.gate_active:
            return False
        await self._refuse_locked(session, what, primitive)
        return True

    def record_lock_refusal(self, what: str, primitive: str) -> None:
        """The bookkeeping half of a lock refusal, for callers with no session (HTTP)."""
        log.info("[gate] refusing %r %s; session locked", what, primitive)
        self._metrics.record_action(primitive, "lock_dropped")
        self._record(
            self._focus.app_id, str(what)[:64], primitive, "lock_dropped", error="session locked"
        )

    def injection_blocked(self, what: str) -> bool:
        """True (and recorded) when the deckd window itself has focus, so
        injected input would feed back into the client."""
        if not self._focus.deckd_window_focused:
            return False
        log.info("[guard] dropping %r; deckd window focused", what)
        # Lets diagnostics tell a guard-suppressed press from one that ran.
        self._metrics.record_action("press", "guard_dropped")
        self._record(self._focus.app_id, str(what)[:64], "press", "guard_dropped")
        return True

    async def report_permission_denied(
        self,
        session: PressSession,
        exc: PermissionDenied,
        *,
        primitive: str,
        widget_id: str | None,
        command_text: str | None = None,
    ) -> None:
        """Record an OS-refused action and toast this session."""
        log.info("[%s] refused by the OS: %s", primitive, exc.issue_id)
        self._metrics.record_action(primitive, "permission_denied")
        self._record(
            session.app_id, (widget_id or primitive)[:64], primitive, "permission_denied",
            command_text=command_text, error=exc.message,
        )
        self._on_permission_denied()
        with contextlib.suppress(*SEND_FAILURES):
            await session.send(
                p.ActionErrorMessage(
                    type="action_error",
                    id=widget_id,
                    reason="permission_denied",
                    issue_id=exc.issue_id,
                    message=exc.message,
                )
            )

    async def try_action(self, action: Action) -> tuple[str, str | None]:
        """Run an unsaved action once against the focused window; return
        ``(outcome, error)``. The caller owns the lock gate."""
        widget = Widget(id="editor:try", kind="button", action=action)
        primitive, command_text = action_label(action)
        try:
            await run_action(widget, self._context(self._focus.app_id))
        except PermissionDenied as exc:
            outcome, error = "permission_denied", exc.message
        except Exception as exc:  # noqa: BLE001
            log.warning("try action failed: %s", exc)
            outcome, error = "error", str(exc) or type(exc).__name__
        else:
            outcome, error = "ok", None
        self._metrics.record_action(primitive, outcome)
        self._record(
            self._focus.app_id, "editor:try", primitive, outcome,
            command_text=command_text, error=error,
        )
        return outcome, error

    async def _refuse_locked(self, session: PressSession, what: str, primitive: str) -> None:
        self.record_lock_refusal(what, primitive)
        with contextlib.suppress(*SEND_FAILURES):
            await session.send(p.ErrorMessage(type="error", reason="screen_locked"))

    async def _begin_confirm(
        self, session: PressSession, widget: Widget, ctx: ActionContext
    ) -> None:
        """Send a confirm request and arm its timeout.

        A second press of the same widget supersedes the first.
        """
        confirm_id = secrets.token_urlsafe(12)
        primitive, command_text = action_label(widget.action, widget.macro)
        pending_for_session = self._pending.setdefault(session, {})
        # The superseded token's late response becomes an unknown-id no-op.
        for old in [c for c in pending_for_session.values() if c.widget_id == widget.id]:
            old.timeout_task.cancel()
            pending_for_session.pop(old.confirm_id, None)
        timeout_task = asyncio.create_task(self._confirm_timeout(session, confirm_id))
        pending = PendingConfirm(
            confirm_id=confirm_id,
            widget_id=widget.id,
            widget=widget,
            ctx=ctx,
            primitive=primitive,
            command_text=command_text,
            timeout_task=timeout_task,
        )
        pending_for_session[confirm_id] = pending
        self._emit_confirm_event(pending, "requested")
        # Best-effort: a dropped session's pending task is cancelled on disconnect.
        with contextlib.suppress(*SEND_FAILURES):
            await session.send(
                p.ConfirmRequestMessage(
                    type="confirm_request",
                    confirm_id=confirm_id,
                    widget_id=widget.id,
                )
            )

    async def _confirm_timeout(self, session: PressSession, confirm_id: str) -> None:
        """Drop the pending confirm after ``CONFIRM_TIMEOUT_S``; the action never runs."""
        try:
            await asyncio.sleep(CONFIRM_TIMEOUT_S)
        except asyncio.CancelledError:
            return
        pending = self._pending.get(session, {}).pop(confirm_id, None)
        if pending is None:
            return
        self._record_confirm_outcome(pending, "expired")

    def _record_confirm_outcome(self, pending: PendingConfirm, outcome: str) -> None:
        """Ring + event bookkeeping for verdicts where the action never ran."""
        assert outcome in {"cancelled", "expired"}
        self._record(
            pending.ctx.current_app, pending.widget_id, pending.primitive, outcome,
            command_text=pending.command_text,
        )
        self._emit_confirm_event(pending, outcome)

    def _emit_confirm_event(self, pending: PendingConfirm, outcome: str) -> None:
        """One ``confirm`` event per lifecycle point, joined by ``confirm_id``."""
        self._publish(
            "confirm",
            {
                "outcome": outcome,
                "widget_id": pending.widget_id,
                "deck_id": pending.ctx.current_app,
                "confirm_id": pending.confirm_id,
            },
        )

    async def _run(
        self,
        session: PressSession,
        widget: Widget,
        ctx: ActionContext,
        *,
        confirm_id: str | None = None,
    ) -> None:
        """Record, emit the ``action`` event, run, and forward any macro result."""
        primitive, command_text = action_label(widget.action, widget.macro)
        self._metrics.record_action(primitive, "ok")
        self._record(ctx.current_app, widget.id, primitive, "ok", command_text=command_text)
        action_event_data: dict[str, object] = {
            "widget_id": widget.id,
            "deck_id": ctx.current_app,
            "primitive": primitive,
        }
        if confirm_id is not None:
            action_event_data["confirm_id"] = confirm_id
        self._publish("action", action_event_data)
        try:
            outcome = await run_action(widget, ctx)
        except PermissionDenied as exc:
            await self.report_permission_denied(
                session, exc, primitive=primitive, widget_id=widget.id,
                command_text=command_text,
            )
            return
        if isinstance(outcome, MacroOutcome) and outcome.outcome != "ok":
            self._metrics.record_action(primitive, outcome.outcome)
            self._record(
                ctx.current_app, widget.id, primitive, outcome.outcome,
                command_text=command_text, error=outcome.error,
            )
        if outcome is not None:
            result_msg = p.MacroResultMessage(
                type="macro_result",
                id=widget.id,
                outcome=outcome.outcome,
                failed_step=outcome.failed_step,
                error=outcome.error,
            )
            with contextlib.suppress(*SEND_FAILURES):
                await session.send(result_msg)

    def _record(
        self,
        deck_id: str,
        widget_id: str,
        primitive: str,
        outcome: str,
        *,
        command_text: str | None = None,
        error: str | None = None,
    ) -> None:
        self._recent.add(
            ActionRecord(
                ts=time.time(),
                deck_id=deck_id,
                widget_id=widget_id,
                primitive=primitive,
                outcome=outcome,
                command_text=command_text,
                error=error,
            )
        )
