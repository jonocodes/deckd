"""A row's whole cached view appears and disappears with its player."""
from __future__ import annotations

import asyncio
from typing import Any, Callable

import pytest

from conftest import requires_dbus
from deckd.mpris import PLAYER_INTERFACE, DbusMprisBackend
from test_mpris_dbus import FakeDbusBus

pytestmark = requires_dbus

VLC = "org.mpris.MediaPlayer2.vlc"
SPOTIFY = "org.mpris.MediaPlayer2.spotify"


class _HookBus(FakeDbusBus):
    """Runs ``hooks[member]`` once, before that call's reply: a signal that
    lands while the backend awaits it."""

    def __init__(self) -> None:
        super().__init__()
        self.hooks: dict[str, Callable[[], None]] = {}

    async def call(self, message: Any) -> Any:
        hook = self.hooks.pop(message.member, None)
        if hook is not None:
            hook()
            await asyncio.sleep(0)
        return await super().call(message)


def _vlc_as(bus: FakeDbusBus, owner: str, *, title: str, identity: str, pid: int) -> None:
    bus.set_owner(VLC, owner)
    bus.set_player_properties(VLC, {"PlaybackStatus": "Paused", "Metadata": {"xesam:title": title}})
    bus.set_root_properties(VLC, {"Identity": identity})
    bus.set_pid(VLC, pid)


def _attached(bus: FakeDbusBus) -> DbusMprisBackend:
    backend = DbusMprisBackend()
    backend._bus = bus
    bus.add_message_handler(backend._on_message)
    return backend


def _getalls(bus: FakeDbusBus) -> int:
    return sum(1 for c in bus.calls if c["member"] == "GetAll")


async def test_a_player_that_leaves_and_returns_is_read_afresh() -> None:
    bus = FakeDbusBus()
    backend = _attached(bus)
    _vlc_as(bus, ":1.1", title="Old", identity="VLC A", pid=100)
    bus.emit_name_owner_changed(VLC, None, ":1.1")
    state = await backend.read_state("vlc")
    hints = await backend.window_hints("vlc")
    assert state is not None and state.title == "Old" and state.app_name == "VLC A"
    assert hints is not None and hints.pid == 100

    bus.emit_name_owner_changed(VLC, ":1.1", None)
    assert backend.row_ids() == []
    assert backend.identity("vlc") is None
    assert await backend.read_state("vlc") is None

    _vlc_as(bus, ":1.2", title="New", identity="VLC B", pid=200)
    bus.emit_name_owner_changed(VLC, None, ":1.2")
    state = await backend.read_state("vlc")
    hints = await backend.window_hints("vlc")
    assert state is not None and state.title == "New" and state.app_name == "VLC B"
    assert hints is not None and hints.pid == 200 and hints.identity == "VLC B"


async def test_a_handoff_rebuilds_the_rows_cache() -> None:
    bus = FakeDbusBus()
    backend = _attached(bus)
    _vlc_as(bus, ":1.1", title="Old", identity="VLC A", pid=100)
    bus.emit_name_owner_changed(VLC, None, ":1.1")
    await backend.read_state("vlc")
    await backend.window_hints("vlc")

    _vlc_as(bus, ":1.2", title="New", identity="VLC B", pid=200)
    bus.emit_name_owner_changed(VLC, ":1.1", ":1.2")
    assert backend.row_ids() == ["vlc"]
    assert backend.identity("vlc") is None
    state = await backend.read_state("vlc")
    hints = await backend.window_hints("vlc")
    assert state is not None and state.title == "New" and state.app_name == "VLC B"
    assert hints is not None and hints.pid == 200


async def test_refresh_names_keeps_the_cache_of_rows_that_stay_in_reply_order() -> None:
    bus = FakeDbusBus()
    backend = _attached(bus)
    for name in (VLC, SPOTIFY):
        bus.set_player_properties(name, {"PlaybackStatus": "Paused"})
    backend.list_names = lambda: [VLC, SPOTIFY]
    await backend.refresh_names()
    await backend.read_state("vlc")
    await backend.read_state("spotify")
    reads = _getalls(bus)

    backend.list_names = lambda: ["org.mpris.MediaPlayer2.mpv", SPOTIFY]
    await backend.refresh_names()

    assert backend.row_ids() == ["mpv", "spotify"]
    assert await backend.read_state("spotify") is not None
    assert _getalls(bus) == reads
    assert await backend.read_state("vlc") is None


async def test_signals_from_a_departed_owner_are_ignored() -> None:
    bus = FakeDbusBus()
    backend = _attached(bus)
    bus.set_owner(VLC, ":1.1")
    bus.emit_name_owner_changed(VLC, None, ":1.1")
    bus.emit_name_owner_changed(VLC, ":1.1", None)

    bus.emit_properties_changed(VLC, PLAYER_INTERFACE, {"PlaybackStatus": "Playing"})
    bus.emit_seeked(VLC, [5_000_000])

    assert backend.row_ids() == []
    assert backend.chrome_media_snapshot().playing is False
    assert backend._players == {}


async def test_stop_forgets_every_row() -> None:
    bus = FakeDbusBus()
    backend = _attached(bus)
    _vlc_as(bus, ":1.1", title="Old", identity="VLC A", pid=100)
    bus.emit_name_owner_changed(VLC, None, ":1.1")
    await backend.read_state("vlc")

    await backend.stop()

    assert backend.row_ids() == []
    assert backend.identity("vlc") is None
    assert backend._players == {}


async def _leaves_during(member: str, action: Callable[[DbusMprisBackend], Any]) -> DbusMprisBackend:
    bus = _HookBus()
    backend = _attached(bus)
    _vlc_as(bus, ":1.1", title="Old", identity="VLC A", pid=100)
    bus.emit_name_owner_changed(VLC, None, ":1.1")
    bus.hooks[member] = lambda: bus.emit_name_owner_changed(VLC, ":1.1", None)
    try:
        await action(backend)
    except Exception:
        pass
    return backend


@pytest.mark.parametrize(
    ("member", "action"),
    [
        pytest.param("GetAll", lambda b: b.read_state("vlc"), id="identity read"),
        pytest.param("GetConnectionUnixProcessID", lambda b: b.window_hints("vlc"), id="pid read"),
        pytest.param("PlayPause", lambda b: b.send_command("vlc", "play-pause"), id="command"),
        pytest.param("GetNameOwner", lambda b: b._populate_owners(), id="owner lookup"),
    ],
)
async def test_a_player_that_leaves_mid_call_leaves_nothing_behind(
    member: str, action: Callable[[DbusMprisBackend], Any]
) -> None:
    backend = await _leaves_during(member, action)
    assert backend.row_ids() == []
    assert backend._players == {}


async def test_a_player_that_leaves_mid_player_read_leaves_nothing_behind() -> None:
    bus = _HookBus()
    backend = _attached(bus)
    _vlc_as(bus, ":1.1", title="Old", identity="VLC A", pid=100)
    bus.emit_name_owner_changed(VLC, None, ":1.1")
    await backend.window_hints("vlc")
    bus.hooks["GetAll"] = lambda: bus.emit_name_owner_changed(VLC, ":1.1", None)

    await backend.read_state("vlc")

    assert backend._players == {}


@pytest.mark.parametrize(
    ("member", "read"),
    [
        pytest.param("GetAll", "identity", id="identity"),
        pytest.param("GetConnectionUnixProcessID", "pid", id="pid"),
    ],
)
async def test_a_returning_player_is_not_served_a_read_from_its_predecessor(
    member: str, read: str
) -> None:
    bus = _HookBus()
    backend = _attached(bus)
    _vlc_as(bus, ":1.1", title="Old", identity="VLC A", pid=100)
    bus.emit_name_owner_changed(VLC, None, ":1.1")
    bus.hooks[member] = lambda: bus.emit_name_owner_changed(VLC, ":1.1", None)
    await backend.window_hints("vlc")

    _vlc_as(bus, ":1.2", title="New", identity="VLC B", pid=200)
    bus.emit_name_owner_changed(VLC, None, ":1.2")
    hints = await backend.window_hints("vlc")

    assert hints is not None
    assert (hints.identity, hints.pid) == ("VLC B", 200)


async def test_a_returning_player_is_not_served_its_predecessors_state() -> None:
    bus = _HookBus()
    backend = _attached(bus)
    _vlc_as(bus, ":1.1", title="Old", identity="VLC A", pid=100)
    bus.emit_name_owner_changed(VLC, None, ":1.1")
    await backend.window_hints("vlc")
    bus.hooks["GetAll"] = lambda: bus.emit_name_owner_changed(VLC, ":1.1", None)
    await backend.read_state("vlc")

    _vlc_as(bus, ":1.2", title="New", identity="VLC A", pid=100)
    bus.emit_name_owner_changed(VLC, None, ":1.2")
    state = await backend.read_state("vlc")

    assert state is not None and state.title == "New"
