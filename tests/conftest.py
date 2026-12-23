"""Shared test fixtures for deckd daemon tests."""
from __future__ import annotations

import asyncio
import importlib.util
import sys
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).parent.parent / "daemon"))

# ``dbus-fast`` is an optional extra (issue #27): setup-linux installs the
# `[dbus]` extra, setup-macos skips it. Tests that drive the real parse /
# dispatch path (which imports ``dbus_fast.BusType``) carry this marker so
# they skip cleanly on a macOS checkout without the extra.
requires_dbus = pytest.mark.skipif(
    importlib.util.find_spec("dbus_fast") is None,
    reason="dbus-fast optional extra ('[dbus]') not installed (issue #27)",
)

from deckd.input import ScrollController
from deckd.platform import AppInfo
from deckd.server import Server

# Stable fixture decks for the server behaviour tests. Deliberately NOT the
# shipping ``decks/`` dir — that's a user-editable file whose widget ids and
# app-badge fields drift, which would (and did) break tests that assert on
# specific widgets. A separate smoke test loads the real decks.
DECKS_DIR = Path(__file__).parent / "fixtures" / "decks"


# ---------------------------------------------------------------------------
# Fake sinks
# ---------------------------------------------------------------------------


class FakeScrollSink:
    """Records scroll deltas emitted by ScrollController."""

    def __init__(self) -> None:
        self.deltas: list[int] = []

    def emit_scroll(self, delta: int) -> None:
        self.deltas.append(delta)

    def close(self) -> None:
        pass


class FakePointerSink:
    """Records pointer and key events emitted by a uinput device.

    Each entry is a dict: {"type": "key"|"pointer"|"click", ...}
    """

    def __init__(self) -> None:
        self.events: list[dict] = []

    def emit_key(self, keycodes: list[int]) -> None:
        self.events.append({"type": "key", "keycodes": keycodes})

    def emit_pointer(self, dx: int, dy: int) -> None:
        self.events.append({"type": "pointer", "dx": dx, "dy": dy})

    def emit_click(self, button: str, pressed: bool) -> None:
        self.events.append({"type": "click", "button": button, "pressed": pressed})

    def close(self) -> None:
        pass


class FakeFocusBackend:
    """Async iterator of AppInfo values driven by the test.

    Usage::

        backend = FakeFocusBackend()
        await backend.push(AppInfo(app_id="firefox", wm_class="firefox"))

    Duck-types ``PlatformBackend``: implements ``start`` / ``stop`` as
    no-ops so the daemon's run_focus_watcher — which now awaits
    ``backend.start()`` before the first poll (issue #31, KDE backend
    owns a session-bus name there) — works against this fake unchanged.
    """

    def __init__(self) -> None:
        self._queue: asyncio.Queue[AppInfo] = asyncio.Queue()
        self._initial: AppInfo | None = None

    def capabilities(self) -> frozenset[str]:
        # Default: legacy focus-only surface. Tests that need the
        # ``watch_windows`` capability either swap in a fake that
        # overrides this or set ``_capabilities`` directly.
        return getattr(self, "_capabilities", frozenset({"watch_active_app"}))

    async def start(self) -> None:  # mirror PlatformBackend.start no-op
        pass

    async def stop(self) -> None:  # mirror PlatformBackend.stop no-op
        pass

    async def get_active_app(self) -> AppInfo | None:
        """Return the seeded ``initial`` app, or ``None`` when no test
        value was set. The daemon's :meth:`Server.run_focus_watcher`
        awaits this once at startup.
        """
        return self._initial

    def set_initial(self, app_info: AppInfo | None) -> None:
        self._initial = app_info

    async def push(self, app_info: AppInfo) -> None:
        await self._queue.put(app_info)

    async def watch_active_app(self, *, interval_s: float = 0.1) -> AsyncIterator[AppInfo]:
        while True:
            yield await self._queue.get()


class FakeDbusBus:
    """Stand-in for ``dbus_fast.aio.MessageBus`` at the ActionContext seam.

    Records every ``call(message)`` into the shared ``all_calls`` list passed
    at construction time so a test can assert on the destination, path,
    interface, method, and body across every bus opened. Optionally raises
    a configured exception from ``call`` to exercise the error path.
    """

    def __init__(
        self,
        bus_type: Any,
        all_calls: list[dict] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.bus_type = bus_type
        self.all_calls = all_calls if all_calls is not None else []
        self._error = error
        self.connected = False
        self.disconnected = False

    async def connect(self) -> "FakeDbusBus":
        self.connected = True
        return self

    def disconnect(self) -> None:
        self.disconnected = True

    async def introspect(self, bus_name: str, path: str) -> Any:
        raise RuntimeError("fake bus has no introspection data")

    async def call(self, message: Any) -> Any:
        if self._error is not None:
            raise self._error
        self.all_calls.append(
            {
                "bus_type": self.bus_type,
                "destination": message.destination,
                "path": message.path,
                "interface": message.interface,
                "method": message.member,
                "args": list(message.body or []),
            }
        )
        return None


class FakeDbusBusFactory:
    """Callable returning ``FakeDbusBus`` instances, one per call.

    Buses are appended to ``self.buses`` and every call made on any bus is
    appended to ``self.calls`` so a test can inspect them after the fact.
    """

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.buses: list[FakeDbusBus] = []
        self.calls: list[dict] = []

    def __call__(self, bus_type: Any) -> Any:
        bus = FakeDbusBus(bus_type, all_calls=self.calls, error=self.error)
        self.buses.append(bus)
        return bus


# ---------------------------------------------------------------------------
# Server fixture
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _no_host_tcc(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the macOS permission checks off the host's real TCC state (#196).

    ``MacFocusBackend.health_issues`` asks TCC whether this process may
    automate System Events, and the process-wide ledger remembers refusals
    across calls. On a Mac checkout either would make a test's result
    depend on the developer's own grants (or on an earlier test), so every
    test starts with "can't tell" and an empty ledger.
    """
    import deckd.platform_macos as mac

    monkeypatch.setattr(mac, "_automation_permission", lambda: None)
    monkeypatch.setattr(mac, "PERMISSIONS", mac.PermissionLedger())


@pytest.fixture
def as_linux(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin ``sys.platform`` to Linux for tests that assert the Linux branch.

    Several forks read ``sys.platform`` at call time — the URL opener
    (``xdg-open`` vs ``open``), the clipboard tools (``wl-copy`` vs
    ``pbcopy``), and ``default_backend()``'s GNOME / KDE / X11 dispatch.
    On a macOS checkout those take the Mac path and the Linux assertions
    fail, a false negative CI (Linux-only) never sees. Mac-branch tests
    pin the other way with :func:`as_macos`.
    """
    monkeypatch.setattr(sys, "platform", "linux")


@pytest.fixture
def as_macos(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin ``sys.platform`` to macOS — the counterpart to :func:`as_linux`,
    so the Mac branch is covered from a Linux checkout too."""
    monkeypatch.setattr(sys, "platform", "darwin")


@dataclass
class ServerHandle:
    """Everything a test needs to interact with a running daemon instance."""

    server: Server
    scroll_sink: FakeScrollSink
    key_sink: FakePointerSink
    called: list[tuple[str, str]]  # ("shell"|"terminal", value)
    port: int
    dbus_buses: list  # list of fake dbus buses (one per press)
    dbus_calls: list[dict]  # all dbus call records from the session

    @property
    def ws_url(self) -> str:
        return f"ws://127.0.0.1:{self.port}/ws"

    @property
    def http_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


@pytest_asyncio.fixture
async def srv(monkeypatch) -> AsyncIterator[ServerHandle]:
    """Start a Server on a random port with all real I/O replaced by fakes."""
    import deckd.actions as actions_mod

    called: list[tuple[str, str]] = []

    async def fake_shell(cmd: str) -> None:
        called.append(("shell", cmd))

    async def fake_terminal(target: bool | str = True) -> None:
        called.append(("terminal", str(target)))

    monkeypatch.setattr(actions_mod, "_run_shell", fake_shell)
    monkeypatch.setattr(actions_mod, "run_terminal", fake_terminal)

    scroll_sink = FakeScrollSink()
    key_sink = FakePointerSink()
    dbus_factory = FakeDbusBusFactory()

    server = Server(
        decks_dir=DECKS_DIR,
        host="127.0.0.1",
        port=0,
        scroll=ScrollController(scroll_sink),
        key_sink=key_sink,
        dbus_bus_factory=dbus_factory,
    )

    test_server = TestServer(server.app, host="127.0.0.1")
    await test_server.start_server()
    port = test_server.port

    handle = ServerHandle(
        server=server,
        scroll_sink=scroll_sink,
        key_sink=key_sink,
        called=called,
        port=port or 0,
        dbus_buses=dbus_factory.buses,
        dbus_calls=dbus_factory.calls,
    )
    yield handle

    await test_server.close()
    await server.scroll.close()


# ---------------------------------------------------------------------------
# Shared test helpers
# ---------------------------------------------------------------------------


def make_test_server(
    *,
    decks_dir: Path,
    focus_backend=None,
    password: str | None = None,
    media_manager=None,
    mpris_backend=None,
) -> tuple[Server, FakeScrollSink, FakePointerSink, FakeDbusBusFactory]:
    """Build a ``Server`` with the same fake sinks used by the fixtures.

    Returns ``(server, scroll_sink, key_sink, dbus_factory)``; the caller
    is responsible for booting and tearing down the ``TestServer`` and
    for the ``monkeypatch`` of ``actions._run_shell`` / ``run_terminal``
    if it wants the fake shell behaviour.
    """
    scroll_sink = FakeScrollSink()
    key_sink = FakePointerSink()
    dbus_factory = FakeDbusBusFactory()
    server = Server(
        decks_dir=decks_dir,
        host="127.0.0.1",
        port=0,
        scroll=ScrollController(scroll_sink),
        key_sink=key_sink,
        dbus_bus_factory=dbus_factory,
        focus_backend=focus_backend,
        password=password,
        media_manager=media_manager,
        mpris_backend=mpris_backend,
    )
    return server, scroll_sink, key_sink, dbus_factory
