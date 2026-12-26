"""``deckd.routes`` is the whole route table: the client and the Vite dev
proxy only learn about paths listed there."""
from __future__ import annotations

from conftest import DECKS_DIR, make_test_server

from deckd import routes


def test_server_registers_exactly_the_declared_routes() -> None:
    server, *_ = make_test_server(decks_dir=DECKS_DIR)
    registered = {route.resource.canonical for route in server.app.router.routes()}
    declared = {value for name, value in vars(routes).items() if name.isupper()}
    assert registered == declared
