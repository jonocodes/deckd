from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
import websockets
from aiohttp.test_utils import TestServer

from conftest import (
    FakeDbusBusFactory,
    FakeFocusBackend,
    FakePointerSink,
    FakeScrollSink,
    ServerHandle,
    make_test_server,
)


CONFIRM_TIMEOUT_S = 0.5  # shorten the test backstop


CONFIRM_DECK = """
match:
  - default
widgets:
  - id: rm-all
    kind: button
    label: Remove all
    confirm: true
    action:
      shell: "rm -rf /"
  - id: multi-shot
    kind: button
    label: Multi step
    confirm: true
    macro:
      steps:
        - type: key
          value: "a"
"""


async def _boot(monkeypatch, tmp_path: Path, *, decks_yaml: str = CONFIRM_DECK):
    import deckd.actions as actions_mod

    called: list[tuple[str, str]] = []

    async def fake_shell(cmd: str) -> None:
        called.append(("shell", cmd))

    async def fake_terminal(target: bool | str = True) -> None:
        called.append(("terminal", str(target)))

    monkeypatch.setattr(actions_mod, "_run_shell", fake_shell)
    monkeypatch.setattr(actions_mod, "run_terminal", fake_terminal)
    # Shorten the confirm timeout so tests don't sleep 30s.
    monkeypatch.setattr("deckd.server.CONFIRM_TIMEOUT_S", CONFIRM_TIMEOUT_S)

    (tmp_path / "default.yaml").write_text(decks_yaml)
    server, _scroll, _key, _dbus = make_test_server(decks_dir=tmp_path)
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    return ts, server, called


async def _read_until(ws, predicate, *, timeout: float = 2.0):
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        raw = await asyncio.wait_for(ws.recv(), timeout=deadline - asyncio.get_event_loop().time())
        msg = json.loads(raw)
        if predicate(msg):
            return msg
    raise AssertionError("timeout waiting for predicate")


async def _enable_events(ws) -> None:
    await ws.send(json.dumps({"type": "enable_events"}))
    await asyncio.sleep(0.05)


def _confirm_request_for(msg: dict, widget_id: str) -> dict | None:
    if msg.get("type") == "confirm_request" and msg.get("widget_id") == widget_id:
        return msg
    return None


async def test_deck_push_carries_confirm_flag(monkeypatch, tmp_path: Path) -> None:
    ts, _server, _called = await _boot(monkeypatch, tmp_path)
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            deck = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
            widgets = {w["id"]: w for w in deck["widgets"]}
            assert widgets["rm-all"]["confirm"] is True
            assert widgets["multi-shot"]["confirm"] is True
    finally:
        await ts.close()
        await _server.scroll.close()


async def test_confirm_press_withholds_and_sends_request(monkeypatch, tmp_path: Path) -> None:
    ts, server, called = await _boot(monkeypatch, tmp_path)
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            await asyncio.wait_for(ws.recv(), timeout=2)  # initial deck
            await ws.send(json.dumps({"type": "press", "id": "rm-all"}))
            req = await _read_until(ws, lambda m: bool(_confirm_request_for(m, "rm-all")))
            assert req["type"] == "confirm_request"
            assert req["widget_id"] == "rm-all"
            assert req["confirm_id"]
            await asyncio.sleep(0.1)
            assert called == []  # action never ran
    finally:
        await ts.close()
        await server.scroll.close()


async def test_confirm_press_emits_requested_event_no_action_event(
    monkeypatch, tmp_path: Path
) -> None:
    ts, server, _called = await _boot(monkeypatch, tmp_path)
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            await asyncio.wait_for(ws.recv(), timeout=2)
            await _enable_events(ws)
            await ws.send(json.dumps({"type": "press", "id": "rm-all"}))
            # Find a confirm/requested event (might not be the first frame).
            deadline = asyncio.get_event_loop().time() + 1.0
            saw_requested = False
            saw_action = False
            while asyncio.get_event_loop().time() < deadline and not saw_requested:
                raw = await asyncio.wait_for(ws.recv(), timeout=0.5)
                msg = json.loads(raw)
                if msg.get("type") == "event" and msg.get("name") == "confirm":
                    if msg["data"].get("outcome") == "requested":
                        saw_requested = True
                        assert msg["data"]["widget_id"] == "rm-all"
                        assert msg["data"]["confirm_id"]
                if msg.get("type") == "event" and msg.get("name") == "action":
                    saw_action = True
            assert saw_requested, "expected confirm/requested event"
            assert not saw_action, "action event must NOT fire for a withheld press"
    finally:
        await ts.close()
        await server.scroll.close()


async def test_confirm_response_confirm_runs_action_and_emits_action_event(
    monkeypatch, tmp_path: Path
) -> None:
    ts, server, called = await _boot(monkeypatch, tmp_path)
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            await asyncio.wait_for(ws.recv(), timeout=2)
            await _enable_events(ws)
            await ws.send(json.dumps({"type": "press", "id": "rm-all"}))
            req = await _read_until(ws, lambda m: bool(_confirm_request_for(m, "rm-all")))
            confirm_id = req["confirm_id"]

            await ws.send(json.dumps(
                {"type": "confirm_response", "confirm_id": confirm_id, "decision": "confirm"}
            ))
            deadline = asyncio.get_event_loop().time() + 1.0
            saw_action = False
            saw_confirmed = False
            while asyncio.get_event_loop().time() < deadline and not (saw_action and saw_confirmed):
                raw = await asyncio.wait_for(ws.recv(), timeout=0.5)
                msg = json.loads(raw)
                if msg.get("type") == "event" and msg.get("name") == "action":
                    saw_action = True
                    assert msg["data"]["widget_id"] == "rm-all"
                    assert msg["data"].get("confirm_id") == confirm_id
                if msg.get("type") == "event" and msg.get("name") == "confirm":
                    if msg["data"].get("outcome") == "confirmed":
                        saw_confirmed = True
                        assert msg["data"]["confirm_id"] == confirm_id
            assert saw_action
            assert saw_confirmed
            await asyncio.sleep(0.05)
            assert any(kind == "shell" and "rm" in val for kind, val in called)
    finally:
        await ts.close()
        await server.scroll.close()


async def _read_events_until(
    ws,
    predicate,
    *,
    timeout: float = 2.0,
):
    """The predicate may be async so it can accumulate frames across calls."""
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=0.3)
        except asyncio.TimeoutError:
            continue
        msg = json.loads(raw)
        result = predicate(msg)
        if asyncio.iscoroutine(result):
            result = await result
        if result:
            return msg
    raise AssertionError("timeout waiting for predicate")


async def test_confirm_response_cancel_does_not_run_action_records_cancelled(
    monkeypatch, tmp_path: Path
) -> None:
    ts, server, called = await _boot(monkeypatch, tmp_path)
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            await asyncio.wait_for(ws.recv(), timeout=2)
            await _enable_events(ws)
            await ws.send(json.dumps({"type": "press", "id": "rm-all"}))
            req = await _read_until(ws, lambda m: bool(_confirm_request_for(m, "rm-all")))
            confirm_id = req["confirm_id"]

            await ws.send(json.dumps(
                {"type": "confirm_response", "confirm_id": confirm_id, "decision": "cancel"}
            ))
            seen: list[dict] = []
            async def _collect_cancel(m: dict) -> bool:
                if m.get("type") == "event" and m.get("name") == "confirm":
                    if m["data"].get("outcome") == "cancelled":
                        seen.append(m)
                        return True
                if m.get("type") == "event" and m.get("name") == "action":
                    seen.append(m)
                return False

            await _read_events_until(ws, _collect_cancel, timeout=1.0)
            assert not any(
                m.get("type") == "event" and m.get("name") == "action"
                for m in seen
            ), "cancelled press must NOT emit an action event"
            await asyncio.sleep(0.05)
            assert called == []
            snap = server.recent_actions.snapshot()
            assert any(
                r.widget_id == "rm-all" and r.outcome == "cancelled" for r in snap
            ), f"expected cancelled ring record, got: {snap}"
    finally:
        await ts.close()
        await server.scroll.close()


async def test_confirm_response_unknown_id_is_noop(monkeypatch, tmp_path: Path) -> None:
    ts, server, called = await _boot(monkeypatch, tmp_path)
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            await asyncio.wait_for(ws.recv(), timeout=2)
            await ws.send(json.dumps(
                {"type": "confirm_response", "confirm_id": "nope", "decision": "confirm"}
            ))
            await asyncio.sleep(0.1)
            assert called == []
    finally:
        await ts.close()
        await server.scroll.close()


async def test_confirm_response_after_timeout_is_noop(monkeypatch, tmp_path: Path) -> None:
    ts, server, called = await _boot(monkeypatch, tmp_path)
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            await asyncio.wait_for(ws.recv(), timeout=2)
            await ws.send(json.dumps({"type": "press", "id": "rm-all"}))
            req = await _read_until(ws, lambda m: bool(_confirm_request_for(m, "rm-all")))
            confirm_id = req["confirm_id"]
            # Wait for the timeout to expire.
            await asyncio.sleep(CONFIRM_TIMEOUT_S + 0.2)
            await ws.send(json.dumps(
                {"type": "confirm_response", "confirm_id": confirm_id, "decision": "confirm"}
            ))
            await asyncio.sleep(0.1)
            assert called == []
    finally:
        await ts.close()
        await server.scroll.close()


async def test_confirm_timeout_records_expired(monkeypatch, tmp_path: Path) -> None:
    ts, server, _called = await _boot(monkeypatch, tmp_path)
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            await asyncio.wait_for(ws.recv(), timeout=2)
            await _enable_events(ws)
            await ws.send(json.dumps({"type": "press", "id": "rm-all"}))
            await _read_until(ws, lambda m: bool(_confirm_request_for(m, "rm-all")))

            async def _saw_expired(m: dict) -> bool:
                return (
                    m.get("type") == "event"
                    and m.get("name") == "confirm"
                    and m["data"].get("outcome") == "expired"
                )

            await _read_events_until(ws, _saw_expired, timeout=CONFIRM_TIMEOUT_S + 1.0)
            snap = server.recent_actions.snapshot()
            assert any(
                r.widget_id == "rm-all" and r.outcome == "expired" for r in snap
            ), f"expected expired ring record, got: {snap}"
    finally:
        await ts.close()
        await server.scroll.close()


async def test_re_press_supersedes_pending_token(monkeypatch, tmp_path: Path) -> None:
    ts, server, called = await _boot(monkeypatch, tmp_path)
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            await asyncio.wait_for(ws.recv(), timeout=2)
            await ws.send(json.dumps({"type": "press", "id": "rm-all"}))
            req1 = await _read_until(ws, lambda m: bool(_confirm_request_for(m, "rm-all")))
            old_id = req1["confirm_id"]
            await ws.send(json.dumps({"type": "press", "id": "rm-all"}))
            req2 = await _read_until(
                ws,
                lambda m: bool(
                    _confirm_request_for(m, "rm-all") and m["confirm_id"] != old_id
                ),
            )
            new_id = req2["confirm_id"]
            await ws.send(json.dumps(
                {"type": "confirm_response", "confirm_id": old_id, "decision": "confirm"}
            ))
            await asyncio.sleep(0.05)
            assert called == []
            await ws.send(json.dumps(
                {"type": "confirm_response", "confirm_id": new_id, "decision": "confirm"}
            ))
            await asyncio.sleep(0.1)
            assert any(kind == "shell" and "rm" in val for kind, val in called)
    finally:
        await ts.close()
        await server.scroll.close()


async def test_disconnect_discards_pending_confirm(monkeypatch, tmp_path: Path) -> None:
    ts, server, called = await _boot(monkeypatch, tmp_path)
    try:
        ws = await websockets.connect(f"ws://127.0.0.1:{ts.port}/ws")
        await asyncio.wait_for(ws.recv(), timeout=2)
        await ws.send(json.dumps({"type": "press", "id": "rm-all"}))
        deadline = asyncio.get_event_loop().time() + 1.0
        while asyncio.get_event_loop().time() < deadline:
            raw = await asyncio.wait_for(ws.recv(), timeout=0.5)
            msg = json.loads(raw)
            if msg.get("type") == "confirm_request":
                break
        await ws.close()
        # Give the daemon a beat to settle the close.
        await asyncio.sleep(0.1)
        # Wait past the timeout window to ensure no late execution.
        await asyncio.sleep(CONFIRM_TIMEOUT_S + 0.2)
        assert called == []
    finally:
        await ts.close()
        await server.scroll.close()


async def test_confirmed_macro_runs_full_sequence(monkeypatch, tmp_path: Path) -> None:
    ts, server, _called = await _boot(monkeypatch, tmp_path)
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            await asyncio.wait_for(ws.recv(), timeout=2)
            await ws.send(json.dumps({"type": "press", "id": "multi-shot"}))
            req = await _read_until(ws, lambda m: bool(_confirm_request_for(m, "multi-shot")))
            await ws.send(json.dumps(
                {"type": "confirm_response", "confirm_id": req["confirm_id"], "decision": "confirm"}
            ))
            deadline = asyncio.get_event_loop().time() + 1.0
            saw_result = False
            while asyncio.get_event_loop().time() < deadline and not saw_result:
                raw = await asyncio.wait_for(ws.recv(), timeout=0.5)
                msg = json.loads(raw)
                if msg.get("type") == "macro_result" and msg.get("id") == "multi-shot":
                    saw_result = True
                    assert msg["outcome"] == "ok"
            assert saw_result, "expected macro_result after confirmed macro"
    finally:
        await ts.close()
        await server.scroll.close()


async def test_non_confirm_button_unaffected(monkeypatch, tmp_path: Path) -> None:
    import deckd.actions as actions_mod

    called: list[tuple[str, str]] = []

    async def fake_shell(cmd: str) -> None:
        called.append(("shell", cmd))

    monkeypatch.setattr(actions_mod, "_run_shell", fake_shell)
    monkeypatch.setattr(actions_mod, "run_terminal", lambda t: None)
    monkeypatch.setattr("deckd.server.CONFIRM_TIMEOUT_S", CONFIRM_TIMEOUT_S)

    (tmp_path / "default.yaml").write_text("""
match:
  - default
widgets:
  - id: safe
    kind: button
    label: Safe
    action:
      shell: "echo hi"
""")
    server, _scroll, _key, _dbus = make_test_server(decks_dir=tmp_path)
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            await asyncio.wait_for(ws.recv(), timeout=2)
            await ws.send(json.dumps({"type": "press", "id": "safe"}))
            await asyncio.sleep(0.1)
        assert any(kind == "shell" and "echo" in val for kind, val in called)
    finally:
        await ts.close()
        await server.scroll.close()


async def test_confirm_after_screen_locks_is_refused(monkeypatch, tmp_path: Path) -> None:
    """The lock gate is checked when the confirmed action would run, not
    only at the original press: the screen can lock inside the confirm window."""
    ts, server, called = await _boot(monkeypatch, tmp_path)
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            await asyncio.wait_for(ws.recv(), timeout=2)
            await _enable_events(ws)
            await ws.send(json.dumps({"type": "press", "id": "rm-all"}))
            req = await _read_until(ws, lambda m: bool(_confirm_request_for(m, "rm-all")))
            server._session_locked = True
            await ws.send(json.dumps(
                {"type": "confirm_response", "confirm_id": req["confirm_id"], "decision": "confirm"}
            ))
            reply = await _read_until(ws, lambda m: m.get("type") == "error")
            assert reply["reason"] == "screen_locked"
            event = await _read_until(
                ws, lambda m: m.get("type") == "event" and m.get("name") == "confirm"
                and m["data"].get("outcome") != "requested",
            )
            assert event["data"]["outcome"] == "lock_dropped"
            await asyncio.sleep(0.05)
            assert called == []
            assert any(
                r.widget_id == "rm-all" and r.outcome == "lock_dropped"
                for r in server.recent_actions.snapshot()
            )
    finally:
        await ts.close()
        await server.scroll.close()


async def test_confirm_with_allow_while_locked_still_runs(monkeypatch, tmp_path: Path) -> None:
    ts, server, called = await _boot(monkeypatch, tmp_path)
    server._allow_while_locked = True
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            await asyncio.wait_for(ws.recv(), timeout=2)
            await ws.send(json.dumps({"type": "press", "id": "rm-all"}))
            req = await _read_until(ws, lambda m: bool(_confirm_request_for(m, "rm-all")))
            server._session_locked = True
            await ws.send(json.dumps(
                {"type": "confirm_response", "confirm_id": req["confirm_id"], "decision": "confirm"}
            ))
            await asyncio.sleep(0.1)
            assert called == [("shell", "rm -rf /")]
    finally:
        await ts.close()
        await server.scroll.close()
