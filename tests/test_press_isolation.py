"""A transport sub-press runs a copy of the widget; the shared deck every
client renders, and that ``GET /decks`` serves, never changes."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import aiohttp
import websockets
from aiohttp.test_utils import TestServer

from conftest import make_test_server

MEDIA_DECK = """
match: [default]
widgets:
  - id: player
    kind: media
    controls: [play, previous, next]
    action: {shell: "play"}
    previous_action: {shell: "previous"}
    next_action: {shell: "next"}
"""


async def test_transport_press_never_mutates_the_shared_deck(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "default.yaml").write_text(MEDIA_DECK)
    server, *_ = make_test_server(decks_dir=tmp_path)
    seen: list[tuple[str, str]] = []
    release = asyncio.Event()

    async def fake_run_action(widget, _ctx):
        stored = next(w for w in server.current_deck.widgets if w.id == widget.id)
        seen.append((widget.action.shell, stored.action.shell))
        await release.wait()

    monkeypatch.setattr("deckd.server.run_action", fake_run_action)
    ts = TestServer(server.app, host="127.0.0.1")
    await ts.start_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{ts.port}/ws") as ws:
            await asyncio.wait_for(ws.recv(), timeout=2)
            await ws.send(json.dumps({"type": "press", "id": "player:next"}))
            for _ in range(50):
                if seen:
                    break
                await asyncio.sleep(0.01)
            async with aiohttp.ClientSession() as http:
                async with http.get(f"http://127.0.0.1:{ts.port}/decks") as r:
                    decks = await r.json()
            release.set()
            await asyncio.sleep(0.05)
    finally:
        await ts.close()
        await server.scroll.close()

    assert seen == [("next", "play")]
    widget = next(
        w for d in decks["decks"] for w in d["widgets"] if w["id"] == "player"
    )
    assert widget["action"] == {"shell": "play"}
