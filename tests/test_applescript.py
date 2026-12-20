"""The ``applescript:`` action: macOS's counterpart to ``dbus:``.

Seam under test: pressing a button with an ``applescript:`` action runs
``osascript`` with the script as ``-e`` arguments (never through a shell),
waits for it with a timeout, and maps a refusal for want of a permission to
:class:`PermissionDenied` so the server toasts it (#196). Off macOS the
action logs and does nothing, like ``dbus:`` without ``dbus-fast``.
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import pytest
import websockets
from aiohttp.test_utils import TestServer
from pydantic import ValidationError

import deckd.applescript as applescript_mod
import deckd.platform_macos as mac
from deckd.actions import ActionContext, execute as run_action
from deckd.decks import Action, Macro, MacroStep, Widget, load_deck
from deckd.input import PermissionDenied
from deckd.server import _action_primitive

from conftest import make_test_server


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class _FakeProc:
    def __init__(
        self,
        returncode: int = 0,
        stdout: bytes = b"",
        stderr: bytes = b"",
        hang: bool = False,
    ) -> None:
        self._rc = returncode
        self.returncode: int | None = None
        self._stdout = stdout
        self._stderr = stderr
        self._hang = hang
        self.killed = False

    async def communicate(self) -> tuple[bytes, bytes]:
        if self._hang:
            await asyncio.Event().wait()  # never set: a hung app
        self.returncode = self._rc
        return self._stdout, self._stderr

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9

    async def wait(self) -> int:
        assert self.returncode is not None
        return self.returncode


class _Spawner:
    """Stands in for ``asyncio.create_subprocess_exec``."""

    def __init__(self, proc: _FakeProc | None = None) -> None:
        self.proc = proc or _FakeProc()
        self.calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    async def __call__(self, *args: Any, **kwargs: Any) -> _FakeProc:
        self.calls.append((args, kwargs))
        return self.proc


@pytest.fixture
def spawner(monkeypatch: pytest.MonkeyPatch) -> _Spawner:
    s = _Spawner()

    async def no_shell(*_a: Any, **_k: Any) -> None:
        raise AssertionError("applescript must not go through a shell")

    monkeypatch.setattr(applescript_mod.asyncio, "create_subprocess_exec", s)
    monkeypatch.setattr(applescript_mod.asyncio, "create_subprocess_shell", no_shell)
    return s


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> mac.PermissionLedger:
    """A fresh process-wide ledger, so tests don't leak denials."""
    fresh = mac.PermissionLedger()
    monkeypatch.setattr(mac, "PERMISSIONS", fresh)
    monkeypatch.setattr(mac, "_responsible_app_name", lambda: "deckd.app")
    return fresh


def _ctx() -> ActionContext:
    return ActionContext(
        send_deck=lambda: asyncio.sleep(0),
        get_current_deck=lambda: None,  # type: ignore[arg-type,return-value]
        current_app="default",
    )


def _widget(script: str) -> Widget:
    return Widget(id="as-btn", kind="button", action=Action(applescript=script))


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------


def test_deck_loads_single_line_and_block_scripts(tmp_path: Path) -> None:
    path = tmp_path / "music.yaml"
    path.write_text(
        "match: [default]\n"
        "widgets:\n"
        "  - id: playpause\n"
        "    kind: button\n"
        "    action:\n"
        "      applescript: tell application \"Music\" to playpause\n"
        "  - id: volume\n"
        "    kind: button\n"
        "    action:\n"
        "      applescript: |\n"
        "        tell application \"Music\"\n"
        "          set sound volume to 40\n"
        "        end tell\n"
    )
    deck = load_deck(path)
    assert deck.widgets[0].action is not None
    assert deck.widgets[0].action.applescript == 'tell application "Music" to playpause'
    assert deck.widgets[1].action is not None
    assert deck.widgets[1].action.applescript == (
        'tell application "Music"\n  set sound volume to 40\nend tell\n'
    )


@pytest.mark.parametrize("script", ["", "   ", "\n\n"])
def test_empty_script_is_rejected(script: str) -> None:
    with pytest.raises(ValidationError, match="applescript"):
        Action(applescript=script)


def test_macro_accepts_applescript_step() -> None:
    macro = Macro(steps=[MacroStep(type="applescript", value="return 1")])
    assert macro.steps[0].type == "applescript"


def test_action_primitive_names_applescript() -> None:
    action = Action(applescript='tell application "Music" to playpause')
    assert _action_primitive(action) == (
        "applescript", 'tell application "Music" to playpause',
    )


# ---------------------------------------------------------------------------
# argv
# ---------------------------------------------------------------------------


def test_argv_single_line() -> None:
    assert applescript_mod.osascript_argv('tell application "Music" to playpause') == [
        "osascript", "-e", 'tell application "Music" to playpause',
    ]


def test_argv_one_e_per_line_and_trailing_newline_dropped() -> None:
    script = 'tell application "Music"\n  set sound volume to 40\nend tell\n'
    assert applescript_mod.osascript_argv(script) == [
        "osascript",
        "-e", 'tell application "Music"',
        "-e", "  set sound volume to 40",
        "-e", "end tell",
    ]


def test_argv_keeps_blank_lines_inside_the_script() -> None:
    # Line numbers in osascript's error ranges stay right.
    assert applescript_mod.osascript_argv("set x to 1\n\nreturn x") == [
        "osascript", "-e", "set x to 1", "-e", "", "-e", "return x",
    ]


# ---------------------------------------------------------------------------
# Dispatch on macOS
# ---------------------------------------------------------------------------


async def test_press_runs_osascript_without_a_shell(
    spawner: _Spawner, as_macos: None, ledger: mac.PermissionLedger,
) -> None:
    await run_action(_widget('tell application "Music" to playpause'), _ctx())

    assert len(spawner.calls) == 1
    args, kwargs = spawner.calls[0]
    assert list(args) == ["osascript", "-e", 'tell application "Music" to playpause']
    assert kwargs["stdin"] == asyncio.subprocess.DEVNULL
    assert kwargs["stdout"] == asyncio.subprocess.PIPE
    assert kwargs["stderr"] == asyncio.subprocess.PIPE


async def test_press_logs_output_at_debug(
    spawner: _Spawner, as_macos: None, ledger: mac.PermissionLedger,
    caplog: pytest.LogCaptureFixture,
) -> None:
    spawner.proc = _FakeProc(stdout=b"2\n")
    with caplog.at_level(logging.DEBUG, logger="deckd.applescript"):
        await run_action(_widget("return 1 + 1"), _ctx())
    debug = [r.getMessage() for r in caplog.records if r.levelno == logging.DEBUG]
    assert any("2" in m and "stdout" in m for m in debug)


async def test_run_applescript_returns_stdout(
    spawner: _Spawner, as_macos: None, ledger: mac.PermissionLedger,
) -> None:
    spawner.proc = _FakeProc(stdout=b"Finder\n")
    assert await applescript_mod.run_applescript("return 1") == "Finder"


async def test_timeout_kills_osascript_and_logs(
    spawner: _Spawner, as_macos: None, ledger: mac.PermissionLedger,
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(applescript_mod, "OSASCRIPT_TIMEOUT_S", 0.05)
    spawner.proc = _FakeProc(hang=True)
    with caplog.at_level(logging.WARNING, logger="deckd.actions"):
        await asyncio.wait_for(run_action(_widget("delay 60"), _ctx()), timeout=2)
    assert spawner.proc.killed
    assert any("timed out" in r.getMessage() for r in caplog.records)


async def test_timeout_raises_from_run_applescript(
    spawner: _Spawner, as_macos: None, ledger: mac.PermissionLedger,
) -> None:
    spawner.proc = _FakeProc(hang=True)
    with pytest.raises(applescript_mod.AppleScriptFailed, match="timed out"):
        await applescript_mod.run_applescript("delay 60", timeout=0.05)
    assert spawner.proc.killed


async def test_cancelled_press_kills_osascript(
    spawner: _Spawner, as_macos: None, ledger: mac.PermissionLedger,
) -> None:
    spawner.proc = _FakeProc(hang=True)
    task = asyncio.create_task(run_action(_widget("delay 60"), _ctx()))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert spawner.proc.killed


async def test_unrelated_script_error_is_logged_not_raised(
    spawner: _Spawner, as_macos: None, ledger: mac.PermissionLedger,
    caplog: pytest.LogCaptureFixture,
) -> None:
    spawner.proc = _FakeProc(
        returncode=1,
        stderr=b"0:20: execution error: Can't get window 9. (-1728)\n",
    )
    with caplog.at_level(logging.WARNING, logger="deckd.actions"):
        await run_action(_widget("get window 9"), _ctx())
    assert any("-1728" in r.getMessage() for r in caplog.records)
    assert ledger.denied() == frozenset()


# ---------------------------------------------------------------------------
# Permission refusals (#196)
# ---------------------------------------------------------------------------


async def test_automation_refused_for_target_app(
    spawner: _Spawner, as_macos: None, ledger: mac.PermissionLedger,
) -> None:
    spawner.proc = _FakeProc(
        returncode=1,
        stderr=(
            b"0:35: execution error: Not authorized to send Apple events "
            b"to Music. (-1743)\n"
        ),
    )
    with pytest.raises(PermissionDenied) as info:
        await run_action(_widget('tell application "Music" to playpause'), _ctx())
    assert info.value.issue_id == applescript_mod.AUTOMATION_APP_MISSING
    assert "deckd.app" in info.value.message
    assert "Automation" in info.value.message
    assert "Music" in info.value.message
    # The System Events banner is about deckd's own keys and focus; a
    # refused Music script says nothing about that grant.
    assert ledger.denied() == frozenset()


async def test_automation_target_falls_back_to_the_script(
    spawner: _Spawner, as_macos: None, ledger: mac.PermissionLedger,
) -> None:
    """The error text is localised; the number and the script are not."""
    spawner.proc = _FakeProc(
        returncode=1,
        stderr="0:35: execution error: Keine Berechtigung. (-1743)\n".encode(),
    )
    with pytest.raises(PermissionDenied) as info:
        await run_action(_widget('tell app "Music" to playpause'), _ctx())
    assert "Music" in info.value.message


async def test_automation_target_unknown_still_names_the_permission(
    spawner: _Spawner, as_macos: None, ledger: mac.PermissionLedger,
) -> None:
    spawner.proc = _FakeProc(
        returncode=1, stderr=b"0:35: execution error: nope. (-1743)\n",
    )
    script = (
        'tell application "Music" to playpause\n'
        'tell application "Safari" to activate'
    )
    with pytest.raises(PermissionDenied) as info:
        await run_action(_widget(script), _ctx())
    assert "Automation" in info.value.message


async def test_automation_refused_for_system_events_feeds_the_banner(
    spawner: _Spawner, as_macos: None, ledger: mac.PermissionLedger,
) -> None:
    spawner.proc = _FakeProc(
        returncode=1,
        stderr=(
            b"0:60: execution error: Not authorized to send Apple events "
            b"to System Events. (-1743)\n"
        ),
    )
    with pytest.raises(PermissionDenied) as info:
        await run_action(
            _widget('tell application "System Events" to get name of processes'),
            _ctx(),
        )
    assert info.value.issue_id == mac.AUTOMATION_MISSING
    assert "System Events" in info.value.message
    assert ledger.denied() == frozenset({mac.AUTOMATION_MISSING})


async def test_keystroke_refused_maps_to_accessibility(
    spawner: _Spawner, as_macos: None, ledger: mac.PermissionLedger,
) -> None:
    spawner.proc = _FakeProc(
        returncode=1,
        stderr=(
            b"0:50: execution error: System Events got an error: osascript is "
            b"not allowed to send keystrokes. (1002)\n"
        ),
    )
    with pytest.raises(PermissionDenied) as info:
        await run_action(
            _widget('tell application "System Events" to keystroke "a"'), _ctx(),
        )
    assert info.value.issue_id == mac.ACCESSIBILITY_MISSING
    assert "Accessibility" in info.value.message
    assert ledger.denied() == frozenset({mac.ACCESSIBILITY_MISSING})


# ---------------------------------------------------------------------------
# Off macOS
# ---------------------------------------------------------------------------


async def test_non_macos_press_logs_and_does_nothing(
    spawner: _Spawner, as_linux: None, caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger="deckd.actions"):
        await run_action(_widget("return 1"), _ctx())
    assert spawner.calls == []
    assert any("macOS" in r.getMessage() for r in caplog.records)


async def test_non_macos_macro_step_fails_the_step(
    spawner: _Spawner, as_linux: None,
) -> None:
    widget = Widget(
        id="m",
        kind="button",
        macro=Macro(steps=[MacroStep(type="applescript", value="return 1")]),
    )
    outcome = await run_action(widget, _ctx())
    assert outcome is not None
    assert outcome.outcome == "failed-at-step"
    assert outcome.failed_step == 0
    assert spawner.calls == []


async def test_macro_step_runs_osascript_on_macos(
    spawner: _Spawner, as_macos: None, ledger: mac.PermissionLedger,
) -> None:
    widget = Widget(
        id="m",
        kind="button",
        macro=Macro(steps=[MacroStep(type="applescript", value="return 1")]),
    )
    outcome = await run_action(widget, _ctx())
    assert outcome is not None and outcome.outcome == "ok"
    assert list(spawner.calls[0][0]) == ["osascript", "-e", "return 1"]


async def test_macro_step_refusal_propagates(
    spawner: _Spawner, as_macos: None, ledger: mac.PermissionLedger,
) -> None:
    spawner.proc = _FakeProc(
        returncode=1, stderr=b"0:9: execution error: x (-1743)\n",
    )
    widget = Widget(
        id="m",
        kind="button",
        macro=Macro(steps=[
            MacroStep(type="applescript", value='tell app "Music" to play'),
        ]),
    )
    with pytest.raises(PermissionDenied):
        await run_action(widget, _ctx())


# ---------------------------------------------------------------------------
# Server: a refused script toasts the presser
# ---------------------------------------------------------------------------


DECK = """
match:
  - default
widgets:
  - id: playpause
    kind: button
    action:
      applescript: tell application "Music" to playpause
"""


async def _read_until(ws, msg_type: str, timeout: float = 2.0) -> dict:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        raw = await asyncio.wait_for(ws.recv(), timeout=deadline - loop.time())
        msg = json.loads(raw)
        if msg.get("type") == msg_type:
            return msg


async def test_refused_script_toasts_the_presser(
    spawner: _Spawner, as_macos: None, ledger: mac.PermissionLedger,
    tmp_path: Path,
) -> None:
    spawner.proc = _FakeProc(
        returncode=1,
        stderr=(
            b"0:35: execution error: Not authorized to send Apple events "
            b"to Music. (-1743)\n"
        ),
    )
    (tmp_path / "default.yaml").write_text(DECK)
    server, _scroll, _key, _dbus = make_test_server(decks_dir=tmp_path)
    server.focus_backend = None
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            await _read_until(ws, "deck")
            await ws.send(json.dumps({"type": "press", "id": "playpause"}))
            err = await _read_until(ws, "action_error", timeout=1.0)
        assert err["id"] == "playpause"
        assert err["reason"] == "permission_denied"
        assert err["issue_id"] == applescript_mod.AUTOMATION_APP_MISSING
        assert "Music" in err["message"]
        denied = [
            r for r in server.recent_actions.snapshot()
            if r.outcome == "permission_denied"
        ]
        assert [r.primitive for r in denied] == ["applescript"]
    finally:
        await ts.close()
        await server.scroll.close()
