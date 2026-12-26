"""The daemon's URL paths, shared by ``server.py``, ``deckctl`` and the client.

Dependency-free so ``deckctl`` can import it without pulling in pydantic or
aiohttp. ``scripts/codegen_protocol_ts.py`` emits every constant here into
``client/src/protocol.generated.ts`` as ``ROUTES``; ``{name}`` segments are
aiohttp path parameters.
"""
from __future__ import annotations

WS = "/ws"
HEALTH = "/health"
DIAG = "/diag"
METRICS = "/metrics"
RELOAD = "/reload"
KEYS = "/keys"
DECKS = "/decks"
DECK = "/decks/{deck_id}"
DECK_RENAME = "/decks/{deck_id}/rename"
SET_DECK = "/deck/{deck_id}"
ACTIONS_RECENT = "/actions/recent"
ACTIONS_TRY = "/actions/try"
MEDIA_ART = "/media/{widget_id}/art"
MPRIS_ART = "/mpris/{row_id}/art"
MPRIS_PLAYERS = "/mpris/players"
MPRIS_EVENTS_RECENT = "/mpris/events/recent"
MPRIS_COMMAND = "/mpris/{row_id}/command"
DESKTOP_APPS = "/desktop-apps"
DESKTOP_APP_ICON = "/desktop-apps/{desktop_id}/icon"
