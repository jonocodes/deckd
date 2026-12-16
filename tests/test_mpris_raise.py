"""Bring a now-playing player to the front, end to end (issue #233).

The pure matching rules live in ``tests/test_player_raise.py``; this file
covers the server: the order it tries (deckd's window raise → MPRIS
``Raise`` → refuse), the locked-screen refusal, both entry points (the
websocket ``media_command`` and ``POST /mpris/<row>/command``), and the
``can_raise`` flag every MPRIS ``media_state`` frame carries so the
client can hide the button.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import aiohttp
import pytest
import websockets
from aiohttp.test_utils import TestServer

from conftest import make_test_server
from deckd.media import MediaState
from deckd.mpris import FakeMprisBackend
from deckd.platform import RaiseWindowFailed, WindowInfo


_DECK = """
match: [default]
widgets:
  - id: browser
    kind: nowplaying
"""


class _WindowBackend:
    """Focus-backend double with the running-windows raise surface."""

    def __init__(
        self,
        *,
        capabilities: frozenset[str] = frozenset({"watch_windows", "raise_window"}),
        fail_with: Exception | None = None,
    ) -> None:
        self._capabilities = capabilities
        self._fail_with = fail_with
        self.raised: list[str] = []

    def capabilities(self) -> frozenset[str]:
        return self._capabilities

    async def raise_window(self, window_id: str) -> None:
        self.raised.append(window_id)
        if self._fail_with is not None:
            raise self._fail_with


def _window(window_id: str, wm_class: str) -> WindowInfo:
    return WindowInfo(
        window_id=window_id,
        wm_class=wm_class,
        gtk_application_id=None,
        sandboxed_app_id=None,
        title=None,
        workspace=0,
        minimized=False,
    )


def _players() -> FakeMprisBackend:
    return FakeMprisBackend(
        {
            # VLC: CanRaise=false, but its window is open.
            "vlc": MediaState(
                available=True, app_name="VLC media player", desktop_entry="vlc", can_raise=False
            ),
            # Rhythmbox: CanRaise=true, no window in the list.
            "rhythmbox": MediaState(
                available=True, app_name="Rhythmbox", desktop_entry="rhythmbox", can_raise=True
            ),
            # Spotify: CanRaise=false and no window — can't be raised.
            "spotify": MediaState(
                available=True, app_name="Spotify", desktop_entry="spotify", can_raise=False
            ),
        }
    )


def _server(tmp_path: Path, *, focus_backend: Any = None, windows: list[WindowInfo] | None = None):
    (tmp_path / "default.yaml").write_text(_DECK)
    mpris = _players()
    server, *_ = make_test_server(
        decks_dir=tmp_path, mpris_backend=mpris, focus_backend=focus_backend
    )
    server._last_running_windows = windows
    return server, mpris


# ---------------------------------------------------------------------------
# Order: window → MPRIS Raise → refuse
# ---------------------------------------------------------------------------


async def test_a_matching_window_is_raised_through_deckd(tmp_path: Path) -> None:
    focus = _WindowBackend()
    server, mpris = _server(tmp_path, focus_backend=focus, windows=[_window("w1", "vlc")])

    assert await server._raise_mpris_row("vlc") == "window"
    assert focus.raised == ["w1"]
    assert mpris.commands == []


async def test_mpris_raise_when_no_window_matches_and_can_raise(tmp_path: Path) -> None:
    focus = _WindowBackend()
    server, mpris = _server(tmp_path, focus_backend=focus, windows=[_window("w1", "vlc")])

    assert await server._raise_mpris_row("rhythmbox") == "mpris"
    assert focus.raised == []
    assert mpris.commands == [("rhythmbox", "raise")]


async def test_mpris_raise_when_the_backend_cannot_raise_windows(tmp_path: Path) -> None:
    """X11 / macOS / headless: no ``raise_window`` capability, so even a
    window in a stale snapshot is ignored."""
    focus = _WindowBackend(capabilities=frozenset({"watch_active_app"}))
    server, mpris = _server(
        tmp_path, focus_backend=focus, windows=[_window("w2", "rhythmbox")]
    )

    assert await server._raise_mpris_row("rhythmbox") == "mpris"
    assert focus.raised == []


async def test_a_failed_window_raise_falls_back_to_mpris_raise(tmp_path: Path) -> None:
    focus = _WindowBackend(fail_with=RaiseWindowFailed("w2"))
    server, mpris = _server(
        tmp_path, focus_backend=focus, windows=[_window("w2", "rhythmbox")]
    )

    assert await server._raise_mpris_row("rhythmbox") == "mpris"
    assert focus.raised == ["w2"]
    assert mpris.commands == [("rhythmbox", "raise")]


async def test_a_failed_window_raise_without_can_raise_is_an_error(tmp_path: Path) -> None:
    from deckd.mpris import MprisCommandError

    focus = _WindowBackend(fail_with=RuntimeError("extension gone"))
    server, mpris = _server(tmp_path, focus_backend=focus, windows=[_window("w1", "vlc")])

    with pytest.raises(MprisCommandError) as excinfo:
        await server._raise_mpris_row("vlc")
    assert excinfo.value.retryable is True
    assert mpris.commands == []


async def test_neither_path_refuses_without_touching_the_desktop(tmp_path: Path) -> None:
    from deckd.mpris import MprisCommandError

    focus = _WindowBackend()
    server, mpris = _server(tmp_path, focus_backend=focus, windows=[_window("w1", "vlc")])

    with pytest.raises(MprisCommandError) as excinfo:
        await server._raise_mpris_row("spotify")
    assert excinfo.value.retryable is False
    assert focus.raised == []
    assert mpris.commands == []


async def test_an_unknown_row_is_a_vanished_player(tmp_path: Path) -> None:
    from deckd.mpris import MprisCommandError

    server, _ = _server(tmp_path)
    with pytest.raises(MprisCommandError) as excinfo:
        await server._raise_mpris_row("gone")
    assert excinfo.value.message == "player disappeared"


# ---------------------------------------------------------------------------
# can_raise on the wire
# ---------------------------------------------------------------------------


async def test_media_state_can_raise_reflects_the_plan(tmp_path: Path) -> None:
    focus = _WindowBackend()
    server, _ = _server(tmp_path, focus_backend=focus, windows=[_window("w1", "vlc")])

    vlc = await server._mpris_row_state("vlc")
    rhythmbox = await server._mpris_row_state("rhythmbox")
    spotify = await server._mpris_row_state("spotify")
    assert vlc is not None and vlc.can_raise is True  # window
    assert rhythmbox is not None and rhythmbox.can_raise is True  # CanRaise
    assert spotify is not None and spotify.can_raise is False  # neither

    # The VLC window closes: the next frame says it can't be raised.
    server._last_running_windows = []
    vlc = await server._mpris_row_state("vlc")
    assert vlc is not None and vlc.can_raise is False


async def _recv_until(ws: Any, predicate, timeout: float = 2.0) -> dict:
    async def _loop() -> dict:
        while True:
            frame = json.loads(await ws.recv())
            if predicate(frame):
                return frame

    return await asyncio.wait_for(_loop(), timeout)


async def test_snapshot_frames_carry_can_raise(tmp_path: Path) -> None:
    focus = _WindowBackend()
    server, _ = _server(tmp_path, focus_backend=focus, windows=[_window("w1", "vlc")])
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            vlc = await _recv_until(ws, lambda f: f.get("id") == "mpris.vlc")
            spotify = await _recv_until(ws, lambda f: f.get("id") == "mpris.spotify")
        assert vlc["can_raise"] is True
        assert spotify["can_raise"] is False
    finally:
        await ts.close()


# ---------------------------------------------------------------------------
# Websocket entry point + the lock gate
# ---------------------------------------------------------------------------


async def test_websocket_raise_command(tmp_path: Path) -> None:
    focus = _WindowBackend()
    server, _ = _server(tmp_path, focus_backend=focus, windows=[_window("w1", "vlc")])
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            await _recv_until(ws, lambda f: f.get("type") == "deck")
            await ws.send(json.dumps({"type": "media_command", "id": "mpris.vlc", "command": "raise"}))
            for _ in range(50):
                if focus.raised:
                    break
                await asyncio.sleep(0.01)
        assert focus.raised == ["w1"]
    finally:
        await ts.close()


async def test_websocket_raise_without_a_path_reports_a_media_error(tmp_path: Path) -> None:
    focus = _WindowBackend()
    server, mpris = _server(tmp_path, focus_backend=focus, windows=[])
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            await _recv_until(ws, lambda f: f.get("type") == "deck")
            await ws.send(
                json.dumps({"type": "media_command", "id": "mpris.spotify", "command": "raise"})
            )
            error = await _recv_until(ws, lambda f: f.get("type") == "media_error")
        assert error["id"] == "mpris.spotify"
        assert error["player"] == "Spotify"
        assert error["retryable"] is False
        assert mpris.commands == []
    finally:
        await ts.close()


async def test_websocket_raise_is_refused_while_locked(tmp_path: Path) -> None:
    focus = _WindowBackend()
    server, mpris = _server(tmp_path, focus_backend=focus, windows=[_window("w1", "vlc")])
    server._session_locked = True
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            await _recv_until(ws, lambda f: f.get("type") == "deck")
            await ws.send(json.dumps({"type": "media_command", "id": "mpris.vlc", "command": "raise"}))
            reply = await _recv_until(ws, lambda f: f.get("type") == "error")
        assert reply == {"type": "error", "reason": "screen_locked"}
        assert focus.raised == []
        assert mpris.commands == []
        outcomes = {r.outcome for r in server.recent_actions.snapshot()}
        assert "lock_dropped" in outcomes
    finally:
        await ts.close()


async def test_other_mpris_commands_are_not_lock_gated(tmp_path: Path) -> None:
    """Only the raise needs the desktop; play / pause keep working from a
    locked screen, as before."""
    server, mpris = _server(tmp_path)
    server._session_locked = True
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            await _recv_until(ws, lambda f: f.get("type") == "deck")
            await ws.send(
                json.dumps({"type": "media_command", "id": "mpris.vlc", "command": "play-pause"})
            )
            for _ in range(50):
                if mpris.commands:
                    break
                await asyncio.sleep(0.01)
        assert mpris.commands == [("vlc", "play-pause")]
    finally:
        await ts.close()


async def test_raise_on_a_non_mpris_id_is_ignored(tmp_path: Path) -> None:
    """``raise`` means nothing for the VLC media widget; it must not reach
    the VLC HTTP client (or tear down the session)."""
    focus = _WindowBackend()
    server, mpris = _server(tmp_path, focus_backend=focus, windows=[_window("w1", "vlc")])
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            await _recv_until(ws, lambda f: f.get("type") == "deck")
            await ws.send(json.dumps({"type": "media_command", "id": "media", "command": "raise"}))
            await ws.send(
                json.dumps({"type": "media_command", "id": "mpris.vlc", "command": "play-pause"})
            )
            for _ in range(50):
                if mpris.commands:
                    break
                await asyncio.sleep(0.01)
        assert focus.raised == []
        assert mpris.commands == [("vlc", "play-pause")]
    finally:
        await ts.close()


# ---------------------------------------------------------------------------
# REST entry point
# ---------------------------------------------------------------------------


async def _post(port: int, row: str, command: str) -> tuple[int, dict]:
    async with aiohttp.ClientSession() as http:
        async with http.post(
            f"http://127.0.0.1:{port}/mpris/{row}/command", json={"command": command}
        ) as r:
            return r.status, await r.json()


async def test_rest_raise(tmp_path: Path) -> None:
    focus = _WindowBackend()
    server, mpris = _server(tmp_path, focus_backend=focus, windows=[_window("w1", "vlc")])
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        assert await _post(ts.port, "vlc", "raise") == (
            200,
            {"ok": True, "row_id": "vlc", "command": "raise", "via": "window"},
        )
        status, body = await _post(ts.port, "rhythmbox", "raise")
        assert (status, body["via"]) == (200, "mpris")
        status, body = await _post(ts.port, "spotify", "raise")
        assert status == 409 and body["ok"] is False
        status, body = await _post(ts.port, "gone", "raise")
        assert status == 404
        assert focus.raised == ["w1"]
        assert mpris.commands == [("rhythmbox", "raise")]
    finally:
        await ts.close()


async def test_rest_raise_is_refused_while_locked(tmp_path: Path) -> None:
    focus = _WindowBackend()
    server, _ = _server(tmp_path, focus_backend=focus, windows=[_window("w1", "vlc")])
    server._session_locked = True
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        status, body = await _post(ts.port, "vlc", "raise")
        assert status == 423
        assert body == {"ok": False, "error": "screen locked"}
        assert focus.raised == []
    finally:
        await ts.close()


async def test_players_endpoint_reports_the_raise_path(tmp_path: Path) -> None:
    """``GET /mpris/players`` says how each player would be raised — the
    quickest check when a hand-test raise does nothing."""
    focus = _WindowBackend()
    server, _ = _server(tmp_path, focus_backend=focus, windows=[_window("w1", "vlc")])
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        async with aiohttp.ClientSession() as http:
            async with http.get(f"http://127.0.0.1:{ts.port}/mpris/players") as r:
                body = await r.json()
        via = {p["row_id"]: p["raise"] for p in body["players"]}
        assert via == {"vlc": "window", "rhythmbox": "mpris", "spotify": None}
    finally:
        await ts.close()
