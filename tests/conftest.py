from __future__ import annotations

import asyncio
import importlib.util
import sys
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).parent.parent / "daemon"))

# dbus-fast is an optional extra that setup-macos skips, so tests that import
# it must skip cleanly there.
requires_dbus = pytest.mark.skipif(
    importlib.util.find_spec("dbus_fast") is None,
    reason="dbus-fast optional extra ('[dbus]') not installed (issue #27)",
)

from deckd.input import KeymapTyping, ScrollController, keymap_provider, use_keymap
from deckd.keymap import US_KEYMAP
from deckd.platform import AppInfo
from deckd.server import Server

# Not the shipping ``decks/`` dir: users edit those, and their widget ids drift
# out from under tests that assert on specific widgets.
DECKS_DIR = Path(__file__).parent / "fixtures" / "decks"


class FakeScrollSink:
    def __init__(self) -> None:
        self.deltas: list[int] = []

    def emit_scroll(self, delta: int) -> None:
        self.deltas.append(delta)

    def close(self) -> None:
        pass


class FakePointerSink(KeymapTyping):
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
    """Duck-types ``PlatformBackend``; start/stop exist because run_focus_watcher awaits them."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[AppInfo] = asyncio.Queue()
        self._initial: AppInfo | None = None

    def capabilities(self) -> frozenset[str]:
        # Tests that need ``watch_windows`` set ``_capabilities`` or override this.
        return getattr(self, "_capabilities", frozenset({"watch_active_app"}))

    async def start(self) -> None:
        pass

    async def stop(self) -> None:
        pass

    async def get_active_app(self) -> AppInfo | None:
        return self._initial

    def set_initial(self, app_info: AppInfo | None) -> None:
        self._initial = app_info

    async def push(self, app_info: AppInfo) -> None:
        await self._queue.put(app_info)

    async def watch_active_app(self, *, interval_s: float = 0.1) -> AsyncIterator[AppInfo]:
        while True:
            yield await self._queue.get()


class FakeDbusBus:
    """Stand-in for ``dbus_fast.aio.MessageBus``; every bus records into one shared ``all_calls``."""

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
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.buses: list[FakeDbusBus] = []
        self.calls: list[dict] = []

    def __call__(self, bus_type: Any) -> Any:
        bus = FakeDbusBus(bus_type, all_calls=self.calls, error=self.error)
        self.buses.append(bus)
        return bus


@pytest.fixture(autouse=True)
def _us_keymap() -> Iterator[None]:
    """``build_server`` installs the host's layout process-wide; tests assert US keycodes."""
    previous = keymap_provider()
    use_keymap(lambda: US_KEYMAP)
    yield
    use_keymap(previous)


@pytest.fixture(autouse=True)
def _no_host_tcc(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep results independent of the developer's real TCC grants and of earlier tests' refusals."""
    import deckd.macos_permissions as tcc

    monkeypatch.setattr(tcc, "_automation_permission", lambda: None)
    monkeypatch.setattr(tcc, "PERMISSIONS", tcc.PermissionLedger())


@pytest.fixture
def as_linux(monkeypatch: pytest.MonkeyPatch) -> None:
    """Code that reads ``sys.platform`` at call time would take the Mac path on a Mac checkout."""
    monkeypatch.setattr(sys, "platform", "linux")


@pytest.fixture
def as_macos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")


@dataclass
class ServerHandle:
    server: Server
    scroll_sink: FakeScrollSink
    key_sink: FakePointerSink
    called: list[tuple[str, str]]  # ("shell"|"terminal", value)
    port: int
    dbus_buses: list  # one per press
    dbus_calls: list[dict]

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


def make_test_server(
    *,
    decks_dir: Path,
    focus_backend=None,
    password: str | None = None,
    media_manager=None,
    mpris_backend=None,
) -> tuple[Server, FakeScrollSink, FakePointerSink, FakeDbusBusFactory]:
    """Caller boots/tears down the ``TestServer`` and fakes the shell actions if needed."""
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
