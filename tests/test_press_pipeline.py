"""``PressPipeline`` rules, driven with a fake session and a recording
``run_action``: no aiohttp server, no WebSocket."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import pytest

import deckd.press as press_mod
from deckd import protocol as p
from deckd.actions import ActionContext, MacroOutcome
from deckd.decks import Deck, DeckStore, Widget
from deckd.diagnostics import Metrics, RecentActions
from deckd.focus import FocusState
from deckd.input import PermissionDenied
from deckd.platform import AppInfo
from deckd.press import PressPipeline, ScreenState

DECK = Deck.model_validate(
    {
        "id": "default",
        "match": ["default"],
        "widgets": [
            {"id": "save", "kind": "button", "action": {"key": "ctrl+s"}},
            {"id": "rm-all", "kind": "button", "action": {"shell": "rm -rf ~/tmp/*"}, "confirm": True},
            {
                "id": "player",
                "kind": "media",
                "action": {"shell": "play"},
                "next_action": {"shell": "next"},
            },
            {
                "id": "macro",
                "kind": "button",
                "macro": {"steps": [{"type": "key", "value": "a"}, {"type": "key", "value": "b"}]},
            },
        ],
    }
)
PINNED = Deck.model_validate(
    {"id": "pinned", "match": [], "widgets": [{"id": "save", "kind": "button", "action": {"shell": "pinned-save"}}]}
)


@dataclass(eq=False)
class FakeSession:
    current_deck: Deck = field(default_factory=lambda: DECK)
    app_id: str = "default"
    sent: list[p.ServerMessage] = field(default_factory=list)

    async def send(self, message: p.ServerMessage) -> None:
        self.sent.append(message)

    def types(self) -> list[str]:
        return [m.type for m in self.sent]


@dataclass
class Harness:
    pipeline: PressPipeline
    screen: ScreenState
    focus: FocusState
    metrics: Metrics
    recent: RecentActions
    events: list[tuple[str, dict]]
    ran: list[tuple[Widget, ActionContext]]
    health_refreshes: list[None]
    # What the fake ``run_action`` returns (or raises) per widget id.
    results: dict[str, object]
    # The face the app shows per widget id; absent means the deck's own.
    faces: dict[str, Widget]

    def outcomes(self) -> list[tuple[str, str, str]]:
        return [(r.widget_id, r.primitive, r.outcome) for r in self.recent.snapshot()]

    def event_outcomes(self, name: str) -> list[object]:
        return [data.get("outcome") for n, data in self.events if n == name]


@pytest.fixture
def h(monkeypatch: pytest.MonkeyPatch) -> Harness:
    ran: list[tuple[Widget, ActionContext]] = []
    results: dict[str, object] = {}
    faces: dict[str, Widget] = {}

    async def fake_run_action(widget: Widget, ctx: ActionContext):
        ran.append((widget, ctx))
        result = results.get(widget.id)
        if isinstance(result, BaseException):
            raise result
        return result

    monkeypatch.setattr(press_mod, "run_action", fake_run_action)
    screen = ScreenState()
    focus = FocusState(DeckStore([DECK, PINNED]), own_port=lambda: 8765)
    metrics = Metrics()
    recent = RecentActions()
    events: list[tuple[str, dict]] = []
    refreshes: list[None] = []
    pipeline = PressPipeline(
        screen=screen,
        focus=focus,
        metrics=metrics,
        recent_actions=recent,
        action_context=lambda deck_id: ActionContext(current_app=deck_id),
        face=lambda widget, _deck_id: faces.get(widget.id, widget),
        publish=lambda name, data: events.append((name, data)),
        on_permission_denied=lambda: refreshes.append(None),
    )
    return Harness(pipeline, screen, focus, metrics, recent, events, ran, refreshes, results, faces)


def _press(widget_id: str) -> p.PressMessage:
    return p.PressMessage(type="press", id=widget_id)


def _verdict(confirm_id: str, decision: str = "confirm") -> p.ConfirmResponseMessage:
    return p.ConfirmResponseMessage.model_validate(
        {"type": "confirm_response", "confirm_id": confirm_id, "decision": decision}
    )


def _confirm_id(session: FakeSession) -> str:
    [req] = [m for m in session.sent if isinstance(m, p.ConfirmRequestMessage)]
    session.sent.remove(req)
    return req.confirm_id


async def test_a_press_runs_and_records_its_primitive(h: Harness) -> None:
    session = FakeSession()
    await h.pipeline.press(session, _press("save"))
    [(widget, ctx)] = h.ran
    assert widget.id == "save" and ctx.current_app == "default"
    assert h.outcomes() == [("save", "key", "ok")]
    assert h.metrics.action_outcome_total == {"key/ok": 1}
    assert h.events == [("action", {"widget_id": "save", "deck_id": "default", "primitive": "key"})]


async def test_a_pinned_session_presses_what_it_renders(h: Harness) -> None:
    session = FakeSession(current_deck=PINNED, app_id="pinned")
    await h.pipeline.press(session, _press("save"))
    [(widget, ctx)] = h.ran
    assert widget.action is not None and widget.action.shell == "pinned-save"
    assert ctx.current_app == "pinned"


async def test_an_unknown_widget_is_recorded_not_run(h: Harness) -> None:
    await h.pipeline.press(FakeSession(), _press("nope"))
    assert h.ran == []
    assert h.outcomes() == [("nope", "press", "no_widget")]


async def test_a_locked_screen_refuses_the_press(h: Harness) -> None:
    h.screen.locked = True
    session = FakeSession()
    await h.pipeline.press(session, _press("save"))
    assert h.ran == []
    assert session.sent == [p.ErrorMessage(type="error", reason="screen_locked")]
    assert h.outcomes() == [("save", "press", "lock_dropped")]


async def test_a_blanked_but_unlocked_screen_still_takes_the_press(h: Harness) -> None:
    h.screen.update(locked=False, blanked=True)
    await h.pipeline.press(FakeSession(), _press("save"))
    assert len(h.ran) == 1


async def test_allow_while_locked_opts_out_of_the_gate(h: Harness) -> None:
    h.screen.locked = True
    h.screen.allow_while_locked = True
    await h.pipeline.press(FakeSession(), _press("save"))
    assert len(h.ran) == 1


async def test_a_confirm_press_is_withheld_until_confirmed(h: Harness) -> None:
    session = FakeSession()
    await h.pipeline.press(session, _press("rm-all"))
    assert h.ran == [] and h.recent.snapshot() == []
    confirm_id = _confirm_id(session)
    await h.pipeline.respond(session, _verdict(confirm_id))
    assert [w.id for w, _ in h.ran] == ["rm-all"]
    assert h.outcomes() == [("rm-all", "shell", "ok")]
    assert [n for n, _ in h.events] == ["confirm", "confirm", "action"]
    assert h.event_outcomes("confirm") == ["requested", "confirmed"]
    assert h.events[-1][1]["confirm_id"] == confirm_id


async def test_a_cancelled_confirm_never_runs(h: Harness) -> None:
    session = FakeSession()
    await h.pipeline.press(session, _press("rm-all"))
    await h.pipeline.respond(session, _verdict(_confirm_id(session), "cancel"))
    assert h.ran == []
    assert h.outcomes() == [("rm-all", "shell", "cancelled")]
    assert h.event_outcomes("confirm") == ["requested", "cancelled"]


async def test_a_second_press_supersedes_the_first_confirm(h: Harness) -> None:
    session = FakeSession()
    await h.pipeline.press(session, _press("rm-all"))
    first = _confirm_id(session)
    await h.pipeline.press(session, _press("rm-all"))
    second = _confirm_id(session)
    await h.pipeline.respond(session, _verdict(first))
    assert h.ran == []
    await h.pipeline.respond(session, _verdict(second))
    assert len(h.ran) == 1


async def test_a_confirm_token_belongs_to_its_session(h: Harness) -> None:
    owner, other = FakeSession(), FakeSession()
    await h.pipeline.press(owner, _press("rm-all"))
    await h.pipeline.respond(other, _verdict(_confirm_id(owner)))
    assert h.ran == []


async def test_an_unanswered_confirm_expires(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(press_mod, "CONFIRM_TIMEOUT_S", 0.01)
    session = FakeSession()
    await h.pipeline.press(session, _press("rm-all"))
    confirm_id = _confirm_id(session)
    await asyncio.sleep(0.05)
    assert h.outcomes() == [("rm-all", "shell", "expired")]
    await h.pipeline.respond(session, _verdict(confirm_id))
    assert h.ran == []


async def test_the_lock_gate_is_rechecked_at_confirm_time(h: Harness) -> None:
    session = FakeSession()
    await h.pipeline.press(session, _press("rm-all"))
    confirm_id = _confirm_id(session)
    h.screen.locked = True
    await h.pipeline.respond(session, _verdict(confirm_id))
    assert h.ran == []
    assert session.sent == [p.ErrorMessage(type="error", reason="screen_locked")]
    assert h.event_outcomes("confirm") == ["requested", "lock_dropped"]
    assert h.outcomes() == [("rm-all", "shell", "lock_dropped")]


async def test_forget_drops_a_disconnected_sessions_confirms(h: Harness) -> None:
    session = FakeSession()
    await h.pipeline.press(session, _press("rm-all"))
    confirm_id = _confirm_id(session)
    h.pipeline.forget(session)
    await h.pipeline.respond(session, _verdict(confirm_id))
    assert h.ran == []


async def test_a_transport_sub_press_runs_a_copy(h: Harness) -> None:
    session = FakeSession()
    await h.pipeline.press(session, _press("player:next"))
    [(widget, _ctx)] = h.ran
    assert widget.action is not None and widget.action.shell == "next"
    stored = next(w for w in DECK.widgets if w.id == "player")
    assert stored.action is not None and stored.action.shell == "play"


async def test_a_transport_sub_press_without_an_action_is_skipped(h: Harness) -> None:
    await h.pipeline.press(FakeSession(), _press("player:previous"))
    assert h.ran == []
    assert h.metrics.action_outcome_total == {"press/skipped": 1}


async def test_a_permission_denied_press_toasts_and_refreshes_health(h: Harness) -> None:
    h.results["save"] = PermissionDenied("accessibility", "grant Accessibility")
    session = FakeSession()
    await h.pipeline.press(session, _press("save"))
    [msg] = session.sent
    assert isinstance(msg, p.ActionErrorMessage)
    assert (msg.id, msg.reason, msg.issue_id) == ("save", "permission_denied", "accessibility")
    assert h.outcomes()[-1] == ("save", "key", "permission_denied")
    assert h.health_refreshes == [None]


async def test_a_failed_macro_records_and_reports_its_step(h: Harness) -> None:
    h.results["macro"] = MacroOutcome(outcome="failed-at-step", failed_step=1, error="boom")
    session = FakeSession()
    await h.pipeline.press(session, _press("macro"))
    assert h.outcomes() == [("macro", "macro", "ok"), ("macro", "macro", "failed-at-step")]
    [msg] = session.sent
    assert isinstance(msg, p.MacroResultMessage)
    assert (msg.outcome, msg.failed_step) == ("failed-at-step", 1)


async def test_the_press_runs_the_face_the_app_shows(h: Harness) -> None:
    shown = Widget.model_validate({"id": "save", "kind": "button", "action": {"key": "ctrl+shift+s"}})
    h.faces["save"] = shown
    await h.pipeline.press(FakeSession(), _press("save"))
    assert h.ran[0][0] is shown


def test_injection_is_blocked_while_the_deckd_window_has_focus(h: Harness) -> None:
    assert not h.pipeline.injection_blocked("ctrl+c")
    h.focus.focus(AppInfo(app_id="firefox", wm_class=None, title="deckd"))
    assert h.pipeline.injection_blocked("ctrl+c")
    assert h.outcomes() == [("ctrl+c", "press", "guard_dropped")]


async def test_refuse_if_locked_passes_when_unlocked(h: Harness) -> None:
    session = FakeSession()
    assert not await h.pipeline.refuse_if_locked(session, "pad", "pad")
    h.screen.locked = True
    assert await h.pipeline.refuse_if_locked(session, "pad", "pad")
    assert h.outcomes() == [("pad", "pad", "lock_dropped")]


async def test_try_action_records_against_the_focus_deck(h: Harness) -> None:
    from deckd.decks import Action

    outcome, error = await h.pipeline.try_action(Action.model_validate({"key": "ctrl+z"}))
    assert (outcome, error) == ("ok", None)
    assert h.outcomes() == [("editor:try", "key", "ok")]
    assert h.ran[0][1].current_app == "default"
