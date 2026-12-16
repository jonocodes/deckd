"""Smoke test: boot server, hit /health, send WS press, verify shell + page.

Run with: python smoke.py

Uses a stable fixture deck (``scripts/smoke_fixtures/default.yaml``)
rather than the shipping ``decks/`` directory (#77) — so a deck
edit can't break CI and the smoke harness has a deterministic widget
set to press. Override the directory with ``--decks-dir``.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

print("importing...", flush=True)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "daemon"))

import websockets
from aiohttp import ClientSession, web

from deckd.input import ScrollController
from deckd.server import Server
import deckd.actions as actions_mod


called: list[str] = []
scrolls: list[int] = []


async def fake_shell(cmd: str) -> None:
    called.append(cmd)
    print(f"  [fake-shell] {cmd}")


async def fake_terminal(target: bool | str = True) -> None:
    called.append(f"__terminal__({target!r})")
    print(f"  [fake-terminal] target={target!r}")


async def fake_url(url: str) -> None:
    called.append(f"__url__({url})")
    print(f"  [fake-url] {url}")


# Stub every primitive that reaches the real desktop. url: actions go through
# _dispatch_url (xdg-open), not _run_shell — without this stub every smoke run
# (and so every `just test-all`) opened a real browser tab.
actions_mod._run_shell = fake_shell
actions_mod.run_terminal = fake_terminal
actions_mod._dispatch_url = fake_url


class FakeScrollSink:
    def emit_scroll(self, delta: int) -> None:
        scrolls.append(delta)
        print(f"  [fake-scroll] {delta}")

    def close(self) -> None:
        pass


# Port for the throwaway in-process server. Fixed high port by default so the
# smoke run never touches a live daemon; overridable so two worktrees can run
# `just smoke` (or `just test-all`) at once — see
# docs/ONBOARDING.md#worktrees-git-worktree.
PORT = int(os.environ.get("DECKD_SMOKE_PORT", "18765"))
BASE = f"http://127.0.0.1:{PORT}"


async def main(decks_dir: Path) -> None:
    print(f"starting server (decks: {decks_dir})...", flush=True)
    server = Server(
        decks_dir=decks_dir,
        host="127.0.0.1",
        port=PORT,
        scroll=ScrollController(FakeScrollSink()),
    )
    runner = web.AppRunner(server.app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", PORT)
    await site.start()
    print("server up", flush=True)
    try:
        print("hitting health...", flush=True)
        async with ClientSession() as http:
            async with http.get(f"{BASE}/health") as r:
                body = await r.json()
                print("health:", body, flush=True)

            # /reload
            async with http.post(f"{BASE}/reload") as r:
                print("reload:", await r.json(), flush=True)

        print("connecting ws...", flush=True)
        async with websockets.connect(f"ws://127.0.0.1:{PORT}/ws", open_timeout=2, close_timeout=2) as ws:
            print("ws open", flush=True)
            first = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
            print("first:", first["type"], [w["id"] for w in first["widgets"]])

            await ws.send(json.dumps({"type": "press", "id": "open-url"}))
            await asyncio.sleep(0.05)
            print("shell called:", called)
            assert "__url__(https://github.com)" in called, called

            await ws.send(json.dumps({"type": "press", "id": "open-terminal"}))
            await asyncio.sleep(0.05)
            print("after terminal press, called:", called)

            await ws.send(json.dumps({"type": "press", "id": "xterm"}))
            await asyncio.sleep(0.05)
            print("after xterm press, called:", called)

            await ws.send(json.dumps({"type": "press", "id": "tilix"}))
            await asyncio.sleep(0.05)
            print("after tilix press, called:", called)

            await ws.send(json.dumps({"type": "jog", "id": "scroll-strip", "delta": 12}))
            await ws.send(json.dumps({"type": "jog_end", "id": "scroll-strip", "velocity": 0}))
            await asyncio.sleep(0.05)
            assert scrolls == [12]
            print("after jog:", scrolls)

        print("OK")
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    repo_root = Path(__file__).resolve().parent.parent
    default_decks = repo_root / "scripts" / "smoke_fixtures"
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--decks-dir",
        type=Path,
        default=default_decks,
        help=f"Directory to load decks from (default: {default_decks}).",
    )
    args = parser.parse_args()
    asyncio.run(main(args.decks_dir))
