"""Every action kind, end to end: what a press runs, and what it records.

One table drives a real press per kind (deck YAML -> WebSocket ``press`` ->
the sink, subprocess or bus call that ran -> the recent-actions entry), so
the recorded primitive can't drift from what actually ran. A second table
pins each kind's failure policy: a press logs and carries on, a macro step
fails the macro.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import sys
from pathlib import Path
from typing import Any, get_args

import pytest
import websockets
from aiohttp.test_utils import TestServer

import deckd.actions as actions_mod
import deckd.applescript as applescript_mod
from deckd.actions import ActionContext, action_label, execute, execute_macro
from deckd.decks import Action, Macro, MacroStep, MacroStepType, Widget
from deckd.input import parse_key_combo, text_to_combos

from conftest import FakeDbusBusFactory, FakeFocusBackend, FakePointerSink, make_test_server


class _RaisingBackend(FakeFocusBackend):
    def __init__(self) -> None:
        super().__init__()
        self.raised: list[str] = []

    def capabilities(self) -> frozenset[str]:
        return frozenset({"watch_active_app", "raise_app"})

    async def raise_app(self, identity: str) -> bool:
        self.raised.append(identity)
        return True


class _Effects:
    """Every observable side effect of running an action, in one place."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.ran: list[tuple[str, Any]] = []
        self.keys = FakePointerSink()
        self.dbus = FakeDbusBusFactory()
        self.focus = _RaisingBackend()

        async def fake_shell(command: str, **_kw: Any) -> None:
            self.ran.append(("subprocess_shell", command))

        async def fake_exec(*argv: str, **_kw: Any) -> None:
            self.ran.append(("subprocess_exec", list(argv)))

        async def fake_applescript(script: str, **_kw: Any) -> str:
            self.ran.append(("osascript", script))
            return ""

        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.setenv("TERMINAL", "foot")
        monkeypatch.setattr(actions_mod.shutil, "which", lambda name: f"/usr/bin/{name}")
        monkeypatch.setattr(actions_mod.asyncio, "create_subprocess_shell", fake_shell)
        monkeypatch.setattr(actions_mod.asyncio, "create_subprocess_exec", fake_exec)
        monkeypatch.setattr(applescript_mod, "run_applescript", fake_applescript)

    def observed(self) -> list[tuple[str, Any]]:
        out = list(self.ran)
        out += [("key", e["keycodes"]) for e in self.keys.events]
        out += [("dbus", f"{c['interface']}.{c['method']}") for c in self.dbus.calls]
        out += [("raise", identity) for identity in self.focus.raised]
        return out


# kind -> (action YAML body, what running it does, recorded command_text)
PRESS_CASES: dict[str, tuple[dict[str, Any], list[tuple[str, Any]], str | None]] = {
    "key": ({"key": "ctrl+t"}, [("key", parse_key_combo("ctrl+t"))], "ctrl+t"),
    "shell": ({"shell": "echo hi"}, [("subprocess_shell", "echo hi")], "echo hi"),
    "terminal": ({"terminal": True}, [("subprocess_shell", "foot")], None),
    "dbus": (
        {"dbus": "org.example.Svc:/org/example org.example.I.Ping"},
        [("dbus", "org.example.I.Ping")],
        "org.example.Svc:/org/example org.example.I.Ping",
    ),
    "applescript": (
        {"applescript": 'tell application "Music" to playpause'},
        [("osascript", 'tell application "Music" to playpause')],
        'tell application "Music" to playpause',
    ),
    "raise": ({"raise": "firefox"}, [("raise", "firefox")], "firefox"),
    "url": (
        {"url": "https://example.com"},
        [("subprocess_exec", ["open", "https://example.com"])],
        "https://example.com",
    ),
    "text": (
        {"text": "ab"},
        [("key", combo) for combo in text_to_combos("ab")],
        "[simulate] ab",
    ),
}


def test_every_action_kind_has_a_press_case() -> None:
    assert set(PRESS_CASES) == set(actions_mod.ACTION_KINDS)


def test_every_macro_step_but_delay_is_an_action_kind() -> None:
    assert set(get_args(MacroStepType)) - {"delay"} <= set(actions_mod.ACTION_KINDS)


@pytest.mark.parametrize("kind", sorted(PRESS_CASES))
async def test_press_runs_the_kind_and_records_it(
    kind: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    body, expected, command_text = PRESS_CASES[kind]
    effects = _Effects(monkeypatch)
    deck = {"match": ["default"], "widgets": [{"id": "w", "kind": "button", "action": body}]}
    (tmp_path / "default.yaml").write_text(json.dumps(deck))
    server, _scroll, _keys, _dbus = make_test_server(
        decks_dir=tmp_path, focus_backend=effects.focus
    )
    server.key_sink = effects.keys
    server.dbus_bus_factory = effects.dbus
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            await asyncio.wait_for(ws.recv(), timeout=2)
            await ws.send(json.dumps({"type": "press", "id": "w"}))
            for _ in range(100):
                if effects.observed():
                    break
                await asyncio.sleep(0.01)
    finally:
        await ts.close()
        await server.scroll.close()

    assert effects.observed() == expected
    record = server.recent_actions.snapshot()[-1]
    assert (record.widget_id, record.primitive, record.outcome) == ("w", kind, "ok")
    assert record.command_text == command_text


@pytest.mark.parametrize(
    "body",
    [
        *(body for body, _ran, _text in PRESS_CASES.values()),
        {"key": "a", "shell": "echo hi"},
        {"terminal": False, "key": "a"},
        {"text": "hi", "url": "https://example.com"},
    ],
)
async def test_recorded_primitive_is_the_kind_that_ran(
    body: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[str] = []
    for name, kind in actions_mod.ACTION_KINDS.items():

        async def record(_value: Any, _action: Action, _ctx: ActionContext, name: str = name) -> None:
            ran.append(name)

        monkeypatch.setitem(actions_mod.ACTION_KINDS, name, dataclasses.replace(kind, run=record))
    action = Action.model_validate(body)
    await execute(Widget(id="w", kind="button", action=action), ActionContext(current_app="x"))
    assert ran == [action_label(action)[0]]


@pytest.mark.parametrize(
    ("step_type", "expected"),
    [
        ("key", [("key", parse_key_combo("ctrl+t"))]),
        ("shell", [("subprocess_shell", "ctrl+t")]),
        ("text", [("key", combo) for combo in text_to_combos("ctrl+t")]),
        ("applescript", [("osascript", "ctrl+t")]),
    ],
)
async def test_macro_step_runs_like_the_matching_press(
    step_type: str, expected: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    effects = _Effects(monkeypatch)
    ctx = ActionContext(current_app="x", key_sink=effects.keys)
    outcome = await execute_macro(Macro(steps=[MacroStep(type=step_type, value="ctrl+t")]), ctx)
    assert outcome.outcome == "ok"
    assert effects.observed() == expected


async def test_macro_dbus_and_url_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    effects = _Effects(monkeypatch)
    ctx = ActionContext(current_app="x", dbus_bus_factory=effects.dbus)
    macro = Macro(steps=[
        MacroStep(type="dbus", value="org.example.Svc:/org/example org.example.I.Ping"),
        MacroStep(type="url", value="https://example.com"),
    ])
    outcome = await execute_macro(macro, ctx)
    assert outcome.outcome == "ok"
    assert effects.observed() == [
        ("subprocess_exec", ["open", "https://example.com"]),
        ("dbus", "org.example.I.Ping"),
    ]


def _no_opener(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(actions_mod.shutil, "which", lambda _name: None)


def _shell_wont_start(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(*_a: Any, **_k: Any) -> None:
        raise OSError("no /bin/sh")

    monkeypatch.setattr(actions_mod.asyncio, "create_subprocess_shell", boom)


def _off_macos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")


def _nothing(_monkeypatch: pytest.MonkeyPatch) -> None:
    pass


# (kind, value, environment that makes it fail, does a macro step fail?)
FAILURE_CASES = [
    ("shell", "echo hi", _shell_wont_start, True),
    ("key", "mute", _nothing, True),
    ("dbus", "org.example.I.Ping", _nothing, True),  # no bus factory wired
    ("dbus", "not-a-method", _nothing, True),
    ("applescript", "return 1", _off_macos, True),
    ("url", "https://example.com", _no_opener, False),
]


@pytest.mark.parametrize(("kind", "value", "breakage", "step_fails"), FAILURE_CASES)
async def test_failure_policy(
    kind: str, value: str, breakage: Any, step_fails: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    breakage(monkeypatch)
    ctx = ActionContext(current_app="x", key_sink=FakePointerSink())
    widget = Widget(id="w", kind="button", action=Action.model_validate({kind: value}))
    assert await execute(widget, ctx) is None

    outcome = await execute_macro(
        Macro(steps=[MacroStep(type=kind, value=value), MacroStep(type="delay", value="0")]),
        ctx,
    )
    assert (outcome.outcome == "failed-at-step") is step_fails
    if step_fails:
        assert outcome.failed_step == 0
        assert outcome.error


@pytest.mark.parametrize(
    ("body", "breakage"),
    [
        ({"terminal": True}, _no_opener),
        ({"raise": "firefox"}, _nothing),  # backend can't raise
    ],
)
async def test_press_only_kinds_log_their_failures(
    body: dict, breakage: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TERMINAL", raising=False)
    breakage(monkeypatch)
    ctx = ActionContext(current_app="x", focus_backend=FakeFocusBackend())
    widget = Widget(id="w", kind="button", action=Action.model_validate(body))
    assert await execute(widget, ctx) is None


@pytest.mark.parametrize("value", ["soon", "-5"])
async def test_bad_delay_fails_the_step(value: str) -> None:
    outcome = await execute_macro(
        Macro(steps=[MacroStep(type="delay", value=value)]), ActionContext(current_app="x")
    )
    assert (outcome.outcome, outcome.failed_step) == ("failed-at-step", 0)
    assert "delay" in (outcome.error or "")
