#!/usr/bin/env python3
"""List an app's toggle buttons as deckd's app-state reader sees them.

Use it to write ``control:`` globs for a deck (ADR-0015): run the app, then

    python scripts/probe_app_state.py gimp            # by deck-style name
    python scripts/probe_app_state.py gimp --deck decks/gimp.yaml
    python scripts/probe_app_state.py --list          # every app on the bus

Each line is one toggle: ``*`` marks a checked one, then its label. With
``--deck`` it also prints the faces deckd would push for that deck. Add
``--watch`` to re-print on every change the app reports (switch tools in
GIMP and watch the faces follow).

Linux only: reads the AT-SPI accessibility bus through ``dbus-fast``.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "daemon"))

from deckd.a11y import AtspiToggleSource, app_belongs_to_deck, resolve_deck_faces  # noqa: E402
from deckd.decks import Deck, load_deck  # noqa: E402


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("app", nargs="?", help="app name or match token, e.g. gimp or org.gimp.GIMP")
    ap.add_argument("--deck", type=Path, help="deck YAML: also print the faces it would get")
    ap.add_argument("--list", action="store_true", help="list every app on the accessibility bus")
    ap.add_argument("--watch", action="store_true", help="re-print whenever the app reports a change")
    args = ap.parse_args()

    source = AtspiToggleSource()
    changed = asyncio.Event()
    await source.connect(lambda _app: changed.set())
    try:
        apps = await source.apps()
        if args.list or not (args.app or args.deck):
            for handle, name in apps:
                print(f"{handle:10} {name}")
            return 0
        deck = load_deck(args.deck) if args.deck else Deck.model_validate({"match": [args.app], "widgets": []})
        found = [(h, n) for h, n in apps if app_belongs_to_deck(deck, n)]
        if not found:
            print(f"no app on the accessibility bus matches {args.app or args.deck}; try --list", file=sys.stderr)
            return 1
        handle, name = found[0]
        while True:
            toggles = await source.toggles(handle)
            print(f"# {name} ({handle}): {len(toggles)} toggles")
            for t in toggles:
                print(f"{'*' if t.checked else ' '} {t.label}")
            if args.deck:
                print("# faces:")
                for widget_id, face in resolve_deck_faces(deck, toggles).items():
                    print(f"  {widget_id}: face {face.face}{' (active)' if face.active else ''}")
            if not args.watch:
                return 0
            changed.clear()
            await changed.wait()
            await asyncio.sleep(0.05)
            print()
    finally:
        await source.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
