from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import TYPE_CHECKING

import websockets
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).parent))

from conftest import FakeFocusBackend, make_test_server
from deckd.platform import WindowInfo

if TYPE_CHECKING:
    from deckd.server import Server


class FakeWindowsBackend(FakeFocusBackend):
    """Advertises ``watch_windows`` so the daemon actually starts the watcher."""

    def __init__(self) -> None:
        super().__init__()
        self._windows_queue: asyncio.Queue[list[WindowInfo]] = asyncio.Queue()
        self._windows_snapshots: list[list[WindowInfo]] = []
        self._capabilities = frozenset({"watch_active_app", "watch_windows"})

    async def watch_windows(
        self, *, interval_s: float = 0.1
    ) -> AsyncIterator[list[WindowInfo]]:
        while True:
            snapshot = await self._windows_queue.get()
            self._windows_snapshots.append(snapshot)
            yield snapshot

    async def push_windows(self, snapshot: list[WindowInfo]) -> None:
        await self._windows_queue.put(snapshot)


async def _drain_initial(ws) -> None:
    assert json.loads(await asyncio.wait_for(ws.recv(), 2))["type"] == "deck"


async def _next_running_windows(ws) -> dict:
    while True:
        msg = json.loads(await asyncio.wait_for(ws.recv(), 2))
        if msg["type"] == "running_windows":
            return msg


async def _boot_running_windows_server(
    tmp_path: Path, backend: FakeWindowsBackend
) -> tuple[TestServer, "Server"]:
    (tmp_path / "default.yaml").write_text(
        """
match: [default]
widgets:
  - id: x
    kind: blank
"""
    )
    (tmp_path / "firefox.yaml").write_text(
        """
match: [firefox]
display_name: Firefox
icon:
  source: simple-icons
  name: firefox
widgets:
  - id: x
    kind: blank
"""
    )
    server, *_ = make_test_server(decks_dir=tmp_path, focus_backend=backend)
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    server.start_focus_watcher()
    server.start_windows_watcher()
    return test_server, server


async def test_running_windows_emits_on_snapshot_change(tmp_path: Path) -> None:
    """``firefox`` matches the Firefox deck and carries its icon; ``xterm``
    falls through to the default deck and gets none."""
    backend = FakeWindowsBackend()
    test_server, server = await _boot_running_windows_server(tmp_path, backend)
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            await _drain_initial(ws)
            await backend.push_windows(
                [
                    WindowInfo(
                        window_id="1",
                        wm_class="firefox",
                        gtk_application_id=None,
                        sandboxed_app_id=None,
                        title="YouTube",
                        workspace=0,
                        minimized=False,
                    ),
                    WindowInfo(
                        window_id="2",
                        wm_class="xterm",
                        gtk_application_id=None,
                        sandboxed_app_id=None,
                        title="bash",
                        workspace=0,
                        minimized=False,
                    ),
                ]
            )
            frame = await _next_running_windows(ws)
            assert frame == {
                "type": "running_windows",
                "windows": [
                    {
                        "window_id": "1",
                        "label": "Firefox",
                        "icon": {"source": "simple-icons", "name": "firefox"},
                    },
                    {"window_id": "2", "label": "Xterm", "icon": None},
                ],
            }
    finally:
        await server.stop()
        await test_server.close()


async def test_running_windows_does_not_emit_on_identical_snapshot(
    tmp_path: Path,
) -> None:
    """The backend's enumeration is polled, not event-driven, so without the
    dedupe the chrome list would re-render every tick."""
    backend = FakeWindowsBackend()
    test_server, server = await _boot_running_windows_server(tmp_path, backend)
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            await _drain_initial(ws)
            snapshot = [
                WindowInfo(
                    window_id="1",
                    wm_class="firefox",
                    gtk_application_id=None,
                    sandboxed_app_id=None,
                    title="YouTube",
                    workspace=0,
                    minimized=False,
                ),
            ]
            await backend.push_windows(snapshot)
            first = await _next_running_windows(ws)
            assert len(first["windows"]) == 1

            # A timeout is the success path.
            await backend.push_windows(snapshot)
            try:
                stray = await asyncio.wait_for(ws.recv(), 0.3)
            except asyncio.TimeoutError:
                stray = None
            assert stray is None, f"unexpected duplicate frame: {stray}"
    finally:
        await server.stop()
        await test_server.close()


async def test_running_windows_snapshot_replay_to_late_session(
    tmp_path: Path,
) -> None:
    """Otherwise a reload or second client sees an empty list until the next
    genuine change."""
    backend = FakeWindowsBackend()
    test_server, server = await _boot_running_windows_server(tmp_path, backend)
    try:
        # Seed the cache with a snapshot BEFORE any client connects.
        await backend.push_windows(
            [
                WindowInfo(
                    window_id="1",
                    wm_class="firefox",
                    gtk_application_id=None,
                    sandboxed_app_id=None,
                    title="YouTube",
                    workspace=0,
                    minimized=False,
                ),
            ]
        )
        # Let the watcher's first iteration land.
        await asyncio.sleep(0.05)

        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            # After the deck frame, the snapshot replay fires.
            assert json.loads(await asyncio.wait_for(ws.recv(), 2))["type"] == "deck"
            frame = json.loads(await asyncio.wait_for(ws.recv(), 2))
            assert frame == {
                "type": "running_windows",
                "windows": [
                    {
                        "window_id": "1",
                        "label": "Firefox",
                        "icon": {"source": "simple-icons", "name": "firefox"},
                    }
                ],
            }
    finally:
        await server.stop()
        await test_server.close()


async def test_running_windows_skipped_on_backend_without_capability(
    tmp_path: Path,
) -> None:
    """E.g. X11, macOS, headless: the missing frame is what tells the chrome
    view to show its "unsupported on this platform" state."""
    backend = FakeWindowsBackend()
    # Strip the capability so the watcher is a no-op at startup.
    backend._capabilities = frozenset({"watch_active_app"})
    test_server, server = await _boot_running_windows_server(tmp_path, backend)
    try:
        async with websockets.connect(f"ws://127.0.0.1:{test_server.port}/ws") as ws:
            await _drain_initial(ws)
            try:
                stray = await asyncio.wait_for(ws.recv(), 0.3)
            except asyncio.TimeoutError:
                stray = None
            assert stray is None, f"unexpected frame on disabled backend: {stray}"
    finally:
        await server.stop()
        await test_server.close()


async def test_running_windows_broadcasts_to_all_sessions(tmp_path: Path) -> None:
    """The windows list is global chrome, whatever view a session pinned."""
    backend = FakeWindowsBackend()
    test_server, server = await _boot_running_windows_server(tmp_path, backend)
    url = f"ws://127.0.0.1:{test_server.port}/ws"
    try:
        async with websockets.connect(url) as first, websockets.connect(url) as second:
            await _drain_initial(first)
            await _drain_initial(second)
            await backend.push_windows(
                [
                    WindowInfo(
                        window_id="1",
                        wm_class="xterm",
                        gtk_application_id=None,
                        sandboxed_app_id=None,
                        title="bash",
                        workspace=0,
                        minimized=False,
                    ),
                ]
            )
            frame_a = await _next_running_windows(first)
            frame_b = await _next_running_windows(second)
            assert frame_a == frame_b
            assert frame_a["windows"][0]["label"] == "Xterm"
    finally:
        await server.stop()
        await test_server.close()
