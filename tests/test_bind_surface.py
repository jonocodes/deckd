from __future__ import annotations

import asyncio
import json
import socket
from pathlib import Path

import aiohttp
import pytest
from aiohttp.test_utils import TestServer

from conftest import (
    FakeDbusBusFactory,
    FakePointerSink,
    FakeScrollSink,
    DECKS_DIR,
    ServerHandle,
)
from deckd.input import ScrollController
from deckd.server import PortInUseError, Server


async def test_default_bind_is_localhost_only() -> None:
    server = Server(
        decks_dir=DECKS_DIR,
        bind=None,
        port=0,
        scroll=ScrollController(FakeScrollSink()),
        key_sink=FakePointerSink(),
        dbus_bus_factory=FakeDbusBusFactory(),
    )
    assert server._bind_specs == ("127.0.0.1", "::1")
    # ``server.host`` stays as the first bind for legacy code paths.
    assert server.host == "127.0.0.1"


async def test_host_kwarg_is_legacy_shortcut() -> None:
    """Kept so existing test fixtures and the spike module don't break."""
    from conftest import make_test_server

    server, *_ = make_test_server(decks_dir=DECKS_DIR)
    assert server._bind_specs == ("127.0.0.1",)


async def test_bind_explicit_list_takes_precedence() -> None:
    from conftest import make_test_server

    # The make_test_server helper doesn't expose bind, so build a
    # bare Server here for the explicit-list path.
    server = Server(
        decks_dir=DECKS_DIR,
        host="10.0.0.99",  # would-be legacy address
        bind=["127.0.0.1", "::1"],
        port=0,
    )
    assert server._bind_specs == ("127.0.0.1", "::1")


async def test_start_binds_all_addresses_on_same_port(tmp_path: Path) -> None:
    """Even with ``port=0``; otherwise ``/diag`` would report different
    ports for IPv4 and IPv6 and a phone couldn't pair."""
    server = Server(
        decks_dir=DECKS_DIR,
        bind=["127.0.0.1", "::1"],
        port=0,
        scroll=ScrollController(FakeScrollSink()),
        key_sink=FakePointerSink(),
        dbus_bus_factory=FakeDbusBusFactory(),
    )
    task = asyncio.create_task(server.start())
    try:
        # Poll until the daemon has bound at least one socket.
        for _ in range(50):
            await asyncio.sleep(0.05)
            addrs = server._bound_addresses()
            if addrs and addrs[0][1] != 0:
                break
        assert len(addrs) == 2
        ports = {port for _, port in addrs}
        assert len(ports) == 1, f"binds must share a port, got {addrs}"
        for host, port in addrs:
            family = socket.AF_INET6 if ":" in host else socket.AF_INET
            reader, writer = await asyncio.open_connection(host, port, family=family)
            writer.close()
            await writer.wait_closed()
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        await server.stop()


async def test_start_collapses_default_if_ipv6_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """E.g. a container without IPv6."""
    # Force ``resolve_bind`` (imported inside ``start()``) to drop
    # the IPv6 entry, simulating a host without a working IPv6 stack.
    from deckd.bind import ResolvedBind

    def fake_resolve(specs):
        return [
            ResolvedBind(host="127.0.0.1", family=socket.AF_INET, original="127.0.0.1")
        ]

    monkeypatch.setattr("deckd.bind.resolve_bind", fake_resolve)
    server = Server(
        decks_dir=DECKS_DIR,
        bind=None,
        port=0,
        scroll=ScrollController(FakeScrollSink()),
        key_sink=FakePointerSink(),
        dbus_bus_factory=FakeDbusBusFactory(),
    )
    task = asyncio.create_task(server.start())
    try:
        for _ in range(50):
            await asyncio.sleep(0.05)
            addrs = server._bound_addresses()
            if addrs and addrs[0][1] != 0:
                break
        assert addrs == [("127.0.0.1", server.port)]
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        await server.stop()


async def test_start_port_in_use_with_multi_bind(tmp_path: Path) -> None:
    """So a stale daemon doesn't leak past the startup gate."""
    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    busy_port = blocker.getsockname()[1]
    try:
        server = Server(
            decks_dir=DECKS_DIR,
            bind=["127.0.0.1", "::1"],
            port=busy_port,
            scroll=ScrollController(FakeScrollSink()),
            key_sink=FakePointerSink(),
            dbus_bus_factory=FakeDbusBusFactory(),
        )
        with pytest.raises(PortInUseError) as excinfo:
            await server.start()
        assert excinfo.value.port == busy_port
    finally:
        blocker.close()


async def test_health_reports_bind_and_pairing_url(
    tmp_path: Path,
) -> None:
    (tmp_path / "default.yaml").write_text(
        "match:\n  - default\nwidgets: []\n"
    )
    server = Server(
        decks_dir=tmp_path,
        bind=["127.0.0.1"],
        port=0,
        scroll=ScrollController(FakeScrollSink()),
        key_sink=FakePointerSink(),
        dbus_bus_factory=FakeDbusBusFactory(),
    )
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    try:
        port = test_server.port
        async with aiohttp.ClientSession() as http:
            async with http.get(f"http://127.0.0.1:{port}/health") as r:
                assert r.status == 200
                body = await r.json()
        # On the open-auth endpoint so a phone pairing via this machine
        # can read the URL it should hit.
        assert body["bind"] == ["127.0.0.1"]
        assert body["addresses"] == [f"127.0.0.1:{port}"]
        assert body["url"] == f"http://127.0.0.1:{port}/"
    finally:
        await test_server.close()
        await server.scroll.close()


async def test_health_brackets_ipv6_in_addresses(
    tmp_path: Path,
) -> None:
    """So they read as URLs."""
    (tmp_path / "default.yaml").write_text(
        "match:\n  - default\nwidgets: []\n"
    )
    server = Server(
        decks_dir=tmp_path,
        bind=["::1"],
        port=0,
        scroll=ScrollController(FakeScrollSink()),
        key_sink=FakePointerSink(),
        dbus_bus_factory=FakeDbusBusFactory(),
    )
    test_server = TestServer(server.app, host="::1")
    await test_server.start_server()
    try:
        port = test_server.port
        async with aiohttp.ClientSession() as http:
            async with http.get(f"http://[::1]:{port}/health") as r:
                assert r.status == 200
                body = await r.json()
        assert body["bind"] == ["::1"]
        assert body["addresses"] == [f"[::1]:{port}"]
        assert body["url"] == f"http://[::1]:{port}/"
    finally:
        await test_server.close()
        await server.scroll.close()


@pytest.mark.parametrize("wildcard", ["0.0.0.0", "::"])
async def test_wildcard_bind_reports_lan_pairing_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wildcard: str
) -> None:
    """A phone can't open ``http://0.0.0.0:8765/``. ``addresses`` keeps the
    raw bound socket because that one is accurate."""
    import deckd.bind as bind_mod

    lan = {socket.AF_INET: "192.168.1.20", socket.AF_INET6: "2001:db8:1::20"}
    monkeypatch.setattr(bind_mod, "lan_address", lambda family: lan[family])
    (tmp_path / "default.yaml").write_text(
        "match:\n  - default\nwidgets: []\n"
    )
    server = Server(
        decks_dir=tmp_path,
        bind=[wildcard],
        port=0,
        scroll=ScrollController(FakeScrollSink()),
        key_sink=FakePointerSink(),
        dbus_bus_factory=FakeDbusBusFactory(),
    )
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    try:
        port = test_server.port
        async with aiohttp.ClientSession() as http:
            async with http.get(f"http://127.0.0.1:{port}/health") as r:
                health = await r.json()
            async with http.get(f"http://127.0.0.1:{port}/diag") as r:
                diag = await r.json()
        is_v6 = ":" in wildcard
        raw = f"[{wildcard}]" if is_v6 else wildcard
        # ``::`` is V6ONLY, so its URL must be v6 too.
        lan_host = "[2001:db8:1::20]" if is_v6 else "192.168.1.20"
        assert health["addresses"] == [f"{raw}:{port}"]
        assert health["url"] == f"http://{lan_host}:{port}/"
        assert diag["url"] == f"http://{lan_host}:{port}/"
    finally:
        await test_server.close()
        await server.scroll.close()


async def test_diag_includes_bind_addresses_url(srv: ServerHandle) -> None:
    async with aiohttp.ClientSession() as http:
        async with http.get(f"{srv.http_url}/diag") as r:
            body = await r.json()
    assert body["bind"] == ["127.0.0.1"]
    assert body["addresses"] == [f"127.0.0.1:{srv.port}"]
    assert body["url"] == f"http://127.0.0.1:{srv.port}/"


def test_cli_status_prepends_pairing_line(monkeypatch, capsys) -> None:
    from deckd.cli import _status

    fake_body = {
        "ok": True,
        "sessions": 0,
        "app": "default",
        "hostname": "lute",
        "os": "NixOS",
        "desktop": "GNOME",
        "bind": ["127.0.0.1", "::1"],
        "addresses": ["127.0.0.1:8765", "[::1]:8765"],
        "url": "http://127.0.0.1:8765/",
        "version": "20261114.0",
    }

    class _Resp:
        def __init__(self, body: dict) -> None:
            self._body = body

        def read(self) -> bytes:
            return json.dumps(self._body).encode()

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    monkeypatch.setattr(
        "urllib.request.urlopen", lambda req, timeout=3: _Resp(fake_body)
    )
    _status("http://127.0.0.1:8765", {})
    out = capsys.readouterr().out
    assert "listening on: http://127.0.0.1:8765/" in out
    assert "version:      20261114.0" in out
    assert "127.0.0.1:8765" in out
    # The full JSON body is still printed (so scripts can pipe through jq).
    assert '"url": "http://127.0.0.1:8765/"' in out


async def test_pairing_url_uses_every_address_of_an_iface_bind(
    tmp_path: Path,
) -> None:
    """One ``iface:`` spec can expand to several addresses, so the URL must
    come from the resolved binds, not a positional zip with the specs."""
    from deckd.bind import ResolvedBind

    (tmp_path / "default.yaml").write_text("match:\n  - default\nwidgets: []\n")
    server = Server(
        decks_dir=tmp_path,
        bind=["iface:lo0", "192.168.1.5"],
        port=8765,
        scroll=ScrollController(FakeScrollSink()),
        key_sink=FakePointerSink(),
        dbus_bus_factory=FakeDbusBusFactory(),
    )
    server._bind_resolved = [
        (ResolvedBind("127.0.0.1", socket.AF_INET, "iface:lo0", "lo0"), None),
        (ResolvedBind("::1", socket.AF_INET6, "iface:lo0", "lo0"), None),
        (ResolvedBind("192.168.1.5", socket.AF_INET, "192.168.1.5"), None),
    ]
    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    try:
        port = test_server.port
        async with aiohttp.ClientSession() as http:
            async with http.get(f"http://127.0.0.1:{port}/health") as r:
                health = await r.json()
            async with http.get(f"http://127.0.0.1:{port}/diag") as r:
                diag = await r.json()
        assert health["url"] == "http://192.168.1.5:8765/"
        assert diag["url"] == "http://192.168.1.5:8765/"
        assert health["addresses"] == [
            "127.0.0.1:8765",
            "[::1]:8765",
            "192.168.1.5:8765",
        ]
    finally:
        await test_server.close()
        await server.scroll.close()
