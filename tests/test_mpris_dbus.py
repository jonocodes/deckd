"""Tests for the real D-Bus MprisBackend (issue #52).

Seam under test: ``DbusMprisBackend`` in :mod:`deckd.mpris`. The
backend implements the same :class:`MprisBackend` Protocol as
``FakeMprisBackend`` (row_ids / read_state / send_command) but talks to
the real session bus via ``dbus_fast``. A fake bus — shaped just like
the methods ``DbusMprisBackend`` actually calls (``connect``,
``call``, ``add_message_handler``, ``disconnect``) — stands in for a
real bus here; the production path uses ``dbus_fast.aio.MessageBus``
plus ``org.freedesktop.DBus.ListNames`` plus
``org.freedesktop.DBus.Properties.PropertiesChanged``.

Coverage mirrors the issue's acceptance criteria:
  * enumeration (``row_ids``) skips ``playerctld`` and malformed names
    and returns the order the bus reported them (issue #58 — matches
    GNOME Shell's quick-settings media widget)
  * ``read_state`` pulls documented fields via the Player interface
  * ``send_command`` translates browser commands to MPRIS methods
  * ``NameOwnerChanged`` adds/removes rows (rename = remove then add)
  * ``PropertiesChanged`` updates a row's state live
  * the connect-only-if-needed factory yields ``None`` when no deck
    uses ``nowplaying``
  * the idle-while-no-deck gate is exercised at the pump layer
"""
from __future__ import annotations

from typing import Any, Callable

import pytest

from conftest import requires_dbus

from deckd.media import _art_token
from deckd.mpris import (
    DbusMprisBackend,
    EXCLUDED_PLAYER_SUFFIXES,
    FakeMprisBackend,
    MPRIS_BUS_PREFIX,
    MPRIS_OBJECT_PATH,
    MprisCommandError,
    PLAYER_INTERFACE,
    PROPERTIES_INTERFACE,
    ROOT_INTERFACE,
    SEEK_STEP_SECONDS,
    _ALREADY_THERE,
    _plan_absolute_seek,
    _plan_relative_seek,
    _unwrap,
    connect_mpris_backend,
)

# The whole module drives the real ``dbus_fast``-backed MPRIS backend, so it
# skips wholesale on an install without the `[dbus]` extra (issue #27).
pytestmark = requires_dbus


# ---------------------------------------------------------------------------
# Fake bus — enough of ``dbus_fast.aio.MessageBus`` for ``DbusMprisBackend``
# ---------------------------------------------------------------------------


class FakeDbusBus:
    """Stand-in for ``dbus_fast.aio.MessageBus`` for MPRIS tests.

    Records every method the backend invokes into ``calls`` so a test
    can assert on the destination / path / interface / method / body.
    For ``call(msg)`` it returns a synthetic reply built from a small
    router — the test controls what each Player interface property
    GetAll returns and what each Player method does. Outbound signals
    (PropertiesChanged, NameOwnerChanged) are pushed into the
    backend's registered handlers via ``emit_*``.
    """

    def __init__(self) -> None:
        self.bus_type: Any = None
        self.connected = False
        self.disconnected = False
        self.call_count = 0
        self.calls: list[dict[str, Any]] = []
        self.message_handlers: list[Callable[[Any], Any]] = []
        # Synthetic state: each row's bus name maps to the properties
        # the backend pulls via Properties.GetAll.
        self._properties: dict[str, dict[str, Any]] = {}
        # Root-interface (``org.mpris.MediaPlayer2``) properties per bus
        # name — where ``Identity`` (the human-readable app name) lives.
        self._root_properties: dict[str, dict[str, Any]] = {}
        # Maps bus name to its current unique-name owner (":1.42").
        # ``GetNameOwner`` replies with this value; defaulted to
        # ":1.<n>" derived from insertion order so signals can be
        # routed without an explicit call.
        self._owners: dict[str, str] = {}
        self._owner_counter = 1
        # Optional failure hook for dispatched Player methods. Tests
        # leave it ``None`` unless they want to simulate a method
        # failure; returning ``False`` makes the reply an ERROR.
        self.player_methods: Callable[[str, str], bool] | None = None
        # Bus name -> process id for ``GetConnectionUnixProcessID`` (#233).
        # A name without an entry answers with an ERROR reply, as the bus
        # does for a peer whose credentials it can't read.
        self._pids: dict[str, int] = {}
        # What a ``Properties.Set`` on the Player interface does, given
        # ``(bus_name, property, value)``. ``None`` (the default) stores the
        # value so a later ``Get`` / ``GetAll`` reads it back, like an
        # honest player; a test swaps in a no-op (a player that replies OK
        # and ignores the write) or one that stores something else.
        self.set_handler: Callable[[str, str, Any], None] | None = None

    # -- MessageBus surface the backend touches ----------------------------

    async def connect(self) -> "FakeDbusBus":
        self.connected = True
        return self

    def disconnect(self) -> None:
        self.disconnected = True

    def add_message_handler(self, handler: Callable[[Any], Any]) -> None:
        self.message_handlers.append(handler)

    async def call(self, message: Any) -> Any:
        from dbus_fast import MessageType
        from dbus_fast.message import Message

        self.call_count += 1
        record = {
            "destination": message.destination,
            "path": message.path,
            "interface": message.interface,
            "member": message.member,
            "signature": message.signature,
            "body": list(message.body or []),
        }
        self.calls.append(record)

        def _ok(signature: str = "", body: list[Any] | None = None) -> Any:
            # ``Message.new_method_return`` requires a non-zero
            # ``reply_serial``; production bus assigns real serials at
            # send time. The fake skips that path (no wire), so we
            # build the reply directly with the inbound serial.
            return Message(
                message_type=MessageType.METHOD_RETURN,
                reply_serial=message.serial or 1,
                signature=signature,
                body=body or [],
            )

        if (
            record["destination"] == "org.freedesktop.DBus"
            and record["interface"] == "org.freedesktop.DBus"
            and record["member"] == "ListNames"
        ):
            names = sorted(self._properties.keys())
            return _ok(signature="as", body=[names])

        if (
            record["destination"] == "org.freedesktop.DBus"
            and record["interface"] == "org.freedesktop.DBus"
            and record["member"] == "GetNameOwner"
        ):
            bus_name = record["body"][0] if record["body"] else ""
            owner = self._owners.get(bus_name, ":1.0")
            return _ok(signature="s", body=[owner])

        if (
            record["destination"] == "org.freedesktop.DBus"
            and record["interface"] == "org.freedesktop.DBus"
            and record["member"] == "GetConnectionUnixProcessID"
        ):
            bus_name = record["body"][0] if record["body"] else ""
            if bus_name not in self._pids:
                return Message(
                    message_type=MessageType.ERROR,
                    reply_serial=message.serial or 1,
                    error_name="org.freedesktop.DBus.Error.NameHasNoOwner",
                    body=[f"no pid for {bus_name}"],
                )
            return _ok(signature="u", body=[self._pids[bus_name]])

        if record["interface"] == ROOT_INTERFACE and record["member"] == "Raise":
            if self.player_methods is not None and not self.player_methods(
                record["destination"], "Raise"
            ):
                return Message(
                    message_type=MessageType.ERROR,
                    reply_serial=message.serial or 1,
                    error_name="org.mpris.MediaPlayer2.Error",
                    body=["synthetic failure"],
                )
            return _ok()

        if (
            record["interface"] == PROPERTIES_INTERFACE
            and record["member"] == "GetAll"
        ):
            destination = record["destination"]
            interface = record["body"][0] if record["body"] else ""
            row_props = self._properties.get(destination, {})
            if interface != PLAYER_INTERFACE:
                root_props = self._root_properties.get(destination, {})
                return _ok(signature="a{sv}", body=[dict(root_props)])
            return _ok(signature="a{sv}", body=[dict(row_props)])

        if (
            record["interface"] == PROPERTIES_INTERFACE
            and record["member"] == "Get"
        ):
            # ``Properties.Get(interface, name)`` — the Position re-read
            # (#226). A property the row doesn't publish answers with an
            # ERROR reply, as a real player does (Rhythmbox errors when
            # nothing is loaded).
            from dbus_fast.signature import Variant

            interface, name = (record["body"] + ["", ""])[:2]
            row_props = self._properties.get(record["destination"], {})
            if interface != PLAYER_INTERFACE or name not in row_props:
                return Message(
                    message_type=MessageType.ERROR,
                    reply_serial=message.serial or 1,
                    error_name="org.freedesktop.DBus.Error.InvalidArgs",
                    body=[f"no property {name}"],
                )
            value = row_props[name]
            if not isinstance(value, Variant):
                if name == "Position":
                    value = Variant("x", value)
                elif isinstance(value, float):
                    value = Variant("d", value)
            return _ok(signature="v", body=[value])

        if (
            record["interface"] == PROPERTIES_INTERFACE
            and record["member"] == "Set"
        ):
            # ``Properties.Set(interface, name, value)`` — the speed
            # chips' ``Rate`` write (#230) and the volume write (#229).
            # ``player_methods`` sees it as member ``"Set"`` and can reject
            # it like a method call; an accepted Player write is stored (or
            # handed to ``set_handler``), so a later GetAll / Get reads it
            # back like a real player.
            interface, name, value = (record["body"] + [None, None, None])[:3]
            destination = record["destination"]
            if self.player_methods is not None and not self.player_methods(destination, "Set"):
                return Message(
                    message_type=MessageType.ERROR,
                    reply_serial=message.serial or 1,
                    error_name="org.freedesktop.DBus.Error.NotSupported",
                    body=["synthetic failure"],
                )
            plain = getattr(value, "value", value)
            if self.set_handler is not None:
                self.set_handler(destination, name, plain)
            elif interface == PLAYER_INTERFACE:
                self._properties.setdefault(destination, {})[name] = plain
            return _ok()

        if (
            record["interface"] == PLAYER_INTERFACE
            and record["member"] in {"Play", "Pause", "PlayPause", "Next", "Previous", "Seek", "SetPosition"}
        ):
            if self.player_methods is not None:
                if not self.player_methods(record["destination"], record["member"]):
                    return Message(
                        message_type=MessageType.ERROR,
                        reply_serial=message.serial or 1,
                        error_name="org.mpris.MediaPlayer2.Player.Error",
                        body=["synthetic failure"],
                    )
            return _ok()

        return _ok()

    # -- test helpers -------------------------------------------------------

    def set_player_properties(self, bus_name: str, properties: dict[str, Any]) -> None:
        self._properties[bus_name] = dict(properties)
        if bus_name not in self._owners:
            self._owners[bus_name] = f":1.{self._owner_counter}"
            self._owner_counter += 1

    def set_root_properties(self, bus_name: str, properties: dict[str, Any]) -> None:
        self._root_properties[bus_name] = dict(properties)

    def set_owner(self, bus_name: str, unique_name: str) -> None:
        self._owners[bus_name] = unique_name

    def set_pid(self, bus_name: str, pid: int) -> None:
        self._pids[bus_name] = pid

    def emit_name_owner_changed(
        self, name: str, old_owner: str | None, new_owner: str | None
    ) -> None:
        """Push a ``NameOwnerChanged`` signal to every registered handler."""
        from dbus_fast.message import Message

        for handler in list(self.message_handlers):
            reply = Message.new_signal(
                path="/org/freedesktop/DBus",
                interface="org.freedesktop.DBus",
                member="NameOwnerChanged",
                signature="sss",
                body=[name, old_owner or "", new_owner or ""],
            )
            handler(reply)

    def emit_properties_changed(
        self,
        bus_name: str,
        interface: str,
        changed: dict[str, Any],
    ) -> None:
        """Push a ``org.freedesktop.DBus.Properties.PropertiesChanged``
        signal to every registered handler. ``sender`` is set to the
        row's current unique-name owner (matches dbus_fast's wire
        behaviour); the backend uses that to map back to a row_id."""
        from dbus_fast.message import Message

        sender = self._owners.get(bus_name, ":1.0")
        for handler in list(self.message_handlers):
            reply = Message.new_signal(
                path=MPRIS_OBJECT_PATH,
                interface=PROPERTIES_INTERFACE,
                member="PropertiesChanged",
                signature="sa{sv}as",
                body=[interface, dict(changed), []],
            )
            reply.sender = sender
            handler(reply)

    def emit_seeked(self, bus_name: str, body: list[Any]) -> None:
        """Push an MPRIS ``Player.Seeked(x position)`` signal from the
        row's current owner. ``body`` is passed through as-is so a test
        can also send a malformed payload."""
        from dbus_fast.message import Message

        sender = self._owners.get(bus_name, ":1.0")
        for handler in list(self.message_handlers):
            signal = Message.new_signal(
                path=MPRIS_OBJECT_PATH,
                interface=PLAYER_INTERFACE,
                member="Seeked",
                signature="x" if body else "",
                body=list(body),
            )
            signal.sender = sender
            handler(signal)


# ---------------------------------------------------------------------------
# Test helpers
# ---------------------------------------------------------------------------


def _static_list_names(names: list[str]) -> Callable[[], list[str]]:
    """A drop-in :class:`DbusMprisBackend.list_names` returning ``names``."""

    def _impl() -> list[str]:
        return list(names)

    return _impl


# ---------------------------------------------------------------------------
# Slice 1 — enumeration: row_ids filters the bus registry correctly
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_row_ids_lists_filtered_mpris_bus_names() -> None:
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend.list_names = _static_list_names(  # type: ignore[attr-defined]
        [
            "org.mpris.MediaPlayer2.vlc",
            "org.mpris.MediaPlayer2.spotify",
            "org.mpris.MediaPlayer2.playerctld",
            "org.mpris.MediaPlayer2.",            # empty suffix -> malformed
            "org.mpris.MediaPlayer2.weird\nname",  # newline -> malformed
            ":1.42",                              # unique name
            "org.freedesktop.DBus",               # unrelated bus name
        ]
    )
    backend._bus = bus
    await backend.refresh_names()

    # Issue #58: order reflects what the bus reported, not alphabetical.
    # ``vlc`` was first in the input list, so it comes out first.
    assert backend.row_ids() == ["vlc", "spotify"]


def test_playerctld_is_excluded_constant() -> None:
    assert "playerctld" in EXCLUDED_PLAYER_SUFFIXES


def test_row_ids_constant_set() -> None:
    assert MPRIS_BUS_PREFIX == "org.mpris.MediaPlayer2"
    assert MPRIS_OBJECT_PATH == "/org/mpris/MediaPlayer2"
    assert PLAYER_INTERFACE == "org.mpris.MediaPlayer2.Player"


# ---------------------------------------------------------------------------
# Slice 2 — read_state maps a Player interface GetAll reply to MediaState
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_read_state_calls_properties_getall_on_player_interface() -> None:
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc",
        {
            "PlaybackStatus": "Playing",
            "Metadata": {
                "xesam:title": "Walk Like an Egyptian",
                "xesam:artist": ["The Bangles"],
                "mpris:artUrl": "file:///tmp/art.png",
            },
            "CanGoNext": True,
            "CanGoPrevious": True,
        },
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}

    state = await backend.read_state("vlc")

    assert state is not None
    assert state.available is True
    assert state.playing is True
    assert state.title == "Walk Like an Egyptian"
    # ``Metadata:artist`` is a list per MPRIS — the daemon joins it so
    # one string travels to the client.
    assert state.artist == "The Bangles"
    # Other MediaState fields the browser doesn't show stay None —
    # the daemon populates only the documented subset.
    assert state.position is None
    assert state.duration is None
    assert state.volume is None
    assert state.rate is None
    # ``mpris:artUrl`` is a string per MPRIS; the daemon hashes it into a
    # stable ``art_token`` so the client cache-busts an ``<img>`` on
    # track change. The shape is opaque here — the proxy endpoint
    # resolves the URL itself (issue #57).
    assert state.art_token is not None
    assert state.art_token == _art_token("file:///tmp/art.png")

    # ``read_state`` issues two GetAll calls: the root interface for the
    # ``Identity`` app name and the Player interface for playback state.
    getalls = [c for c in bus.calls if c["member"] == "GetAll"]
    assert len(getalls) == 2
    call = next(c for c in getalls if c["body"] == [PLAYER_INTERFACE])
    assert call["destination"] == "org.mpris.MediaPlayer2.vlc"
    assert call["path"] == MPRIS_OBJECT_PATH
    assert call["interface"] == PROPERTIES_INTERFACE
    assert call["member"] == "GetAll"


@pytest.mark.asyncio
async def test_read_state_paused_player_reports_playing_false() -> None:
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.spotify", {"PlaybackStatus": "Paused"}
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"spotify"}

    state = await backend.read_state("spotify")
    assert state is not None
    assert state.playing is False


@pytest.mark.asyncio
async def test_read_state_unknown_row_returns_none() -> None:
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}

    assert await backend.read_state("nonexistent") is None
    assert bus.calls == []


# ---------------------------------------------------------------------------
# Slice 3 — send_command translates browser commands to MPRIS methods
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_send_command_play_pause_calls_playpause() -> None:
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}

    await backend.send_command("vlc", "play-pause")
    assert len(bus.calls) == 1
    call = bus.calls[0]
    assert call["destination"] == "org.mpris.MediaPlayer2.vlc"
    assert call["path"] == MPRIS_OBJECT_PATH
    assert call["interface"] == PLAYER_INTERFACE
    assert call["member"] == "PlayPause"


@pytest.mark.parametrize("status", ["Paused", "Stopped"])
@pytest.mark.asyncio
async def test_send_command_play_pause_calls_play_when_player_cannot_pause(status: str) -> None:
    """MPRIS: ``PlayPause`` with ``CanPause = false`` "should have no
    effect and raise an error". A paused / stopped player that can play
    but not pause (a live stream) shows a live Play button (#232), so the
    daemon must send the verb the button means — ``Play`` — instead."""
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc",
        {"PlaybackStatus": status, "CanPlay": True, "CanPause": False},
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}
    await backend.read_state("vlc")
    bus.calls.clear()

    await backend.send_command("vlc", "play-pause")
    assert [c["member"] for c in bus.calls] == ["Play"]
    assert bus.calls[0]["interface"] == PLAYER_INTERFACE


@pytest.mark.parametrize(
    "properties",
    [
        # Can pause: PlayPause is the right toggle either way.
        {"PlaybackStatus": "Paused", "CanPlay": True, "CanPause": True},
        # Pause flag unreported: keep the historic toggle.
        {"PlaybackStatus": "Paused"},
        # Playing and can't pause: the client disables the button; a stray
        # command keeps PlayPause so the player's own error surfaces.
        {"PlaybackStatus": "Playing", "CanPause": False},
    ],
)
@pytest.mark.asyncio
async def test_send_command_play_pause_keeps_playpause_otherwise(
    properties: dict[str, Any],
) -> None:
    bus = FakeDbusBus()
    bus.set_player_properties("org.mpris.MediaPlayer2.vlc", properties)
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}
    await backend.read_state("vlc")
    bus.calls.clear()

    await backend.send_command("vlc", "play-pause")
    assert [c["member"] for c in bus.calls] == ["PlayPause"]


@pytest.mark.asyncio
async def test_send_command_next_calls_next() -> None:
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}

    await backend.send_command("vlc", "next")
    assert bus.calls[0]["member"] == "Next"


@pytest.mark.asyncio
async def test_send_command_previous_calls_previous() -> None:
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}

    await backend.send_command("vlc", "previous")
    assert bus.calls[0]["member"] == "Previous"


def _seek_calls(bus: "FakeDbusBus") -> list[dict[str, Any]]:
    """The transport calls a relative seek made (ignoring its GetAll probe)."""
    return [c for c in bus.calls if c["member"] in {"Seek", "SetPosition"}]


@pytest.mark.parametrize(
    ("command", "offset_us"),
    [("seek-back", -10_000_000), ("seek-forward", 10_000_000)],
)
@pytest.mark.asyncio
async def test_relative_seek_falls_back_to_seek_without_a_position(
    command: str, offset_us: int
) -> None:
    """A player that doesn't report Position / length (a live stream, or
    Firefox after YouTube clears its position state) gets MPRIS
    ``Seek(x)`` with a signed microsecond offset — 10 s each way."""
    assert SEEK_STEP_SECONDS == 10
    bus = FakeDbusBus()
    bus.set_player_properties("org.mpris.MediaPlayer2.vlc", {"PlaybackStatus": "Playing"})
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}

    await backend.send_command("vlc", command)
    # One fresh GetAll probe of the Player interface, then the Seek.
    assert bus.calls[0]["member"] == "GetAll"
    assert bus.calls[0]["body"] == [PLAYER_INTERFACE]
    [call] = _seek_calls(bus)
    assert call["destination"] == "org.mpris.MediaPlayer2.vlc"
    assert call["path"] == MPRIS_OBJECT_PATH
    assert call["interface"] == PLAYER_INTERFACE
    assert call["member"] == "Seek"
    assert call["signature"] == "x"
    assert call["body"] == [offset_us]


@pytest.mark.parametrize(
    ("command", "position", "expected"),
    [
        ("seek-forward", 60_000_000, 70_000_000),
        ("seek-back", 60_000_000, 50_000_000),
        # Clamped: never negative (Rhythmbox wraps a negative SetPosition
        # into a huge seek) and never past the end (the spec ignores it).
        ("seek-back", 4_000_000, 0),
        ("seek-forward", 175_000_000, 180_000_000),
    ],
)
@pytest.mark.asyncio
async def test_relative_seek_uses_set_position_when_position_is_known(
    command: str, position: int, expected: int
) -> None:
    """With a Position, a length and a trackid, the ±10 s skip is an
    absolute ``SetPosition`` computed by deckd — so it moves exactly 10 s
    even where ``Seek(offset)`` doesn't (YouTube steps 5 s, Chromium drops
    the offset, Firefox caps it)."""
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc",
        {
            "PlaybackStatus": "Playing",
            "Position": position,
            "Metadata": {
                "mpris:trackid": "/org/videolan/vlc/playlist/7",
                "mpris:length": 180_000_000,
            },
        },
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}

    await backend.send_command("vlc", command)
    [call] = _seek_calls(bus)
    assert call["member"] == "SetPosition"
    assert call["signature"] == "ox"
    assert call["body"] == ["/org/videolan/vlc/playlist/7", expected]


@pytest.mark.asyncio
async def test_relative_seek_falls_back_when_the_probe_is_rejected() -> None:
    """A GetAll that errors (Rhythmbox with nothing loaded) must not turn
    the tap into an error — it degrades to a plain ``Seek``."""
    bus = FakeDbusBus()
    real_call = bus.call

    async def call(message: Any) -> Any:
        if message.member == "GetAll":
            raise RuntimeError("Playback position not available")
        return await real_call(message)

    bus.call = call  # type: ignore[method-assign]
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}

    await backend.send_command("vlc", "seek-forward")
    [call_record] = _seek_calls(bus)
    assert call_record["member"] == "Seek"
    assert call_record["body"] == [10_000_000]


_KNOWN = {
    "Position": 30_000_000,
    "Metadata": {"mpris:trackid": "/com/spotify/track/abc123", "mpris:length": 200_000_000},
}


@pytest.mark.parametrize(
    ("props", "expected_member"),
    [
        (_KNOWN, "SetPosition"),
        # Missing / unusable pieces -> relative Seek.
        (None, "Seek"),
        ({**_KNOWN, "Position": None}, "Seek"),
        ({**_KNOWN, "Position": -1}, "Seek"),
        ({**_KNOWN, "Position": True}, "Seek"),
        ({**_KNOWN, "Metadata": {**_KNOWN["Metadata"], "mpris:length": 0}}, "Seek"),
        # VLC sends -1 for an unknown length.
        ({**_KNOWN, "Metadata": {**_KNOWN["Metadata"], "mpris:length": -1}}, "Seek"),
        ({**_KNOWN, "Metadata": {"mpris:length": 200_000_000}}, "Seek"),
        (
            {**_KNOWN, "Metadata": {**_KNOWN["Metadata"], "mpris:trackid": "/org/mpris/MediaPlayer2/TrackList/NoTrack"}},
            "Seek",
        ),
        # Not an object path (can't be re-typed as ``o``).
        ({**_KNOWN, "Metadata": {**_KNOWN["Metadata"], "mpris:trackid": "spotify:track:abc"}}, "Seek"),
        ({**_KNOWN, "Metadata": {**_KNOWN["Metadata"], "mpris:trackid": "/bad path"}}, "Seek"),
    ],
)
def test_plan_relative_seek(props: dict[str, Any] | None, expected_member: str) -> None:
    member, signature, body = _plan_relative_seek(props, 10_000_000)
    assert member == expected_member
    if member == "SetPosition":
        # A string-typed trackid (Spotify / Rhythmbox) is sent as ``o``.
        assert signature == "ox"
        assert body == ["/com/spotify/track/abc123", 40_000_000]
    else:
        assert (signature, body) == ("x", [10_000_000])


# ---------------------------------------------------------------------------
# Absolute seek — the expanded player's scrubber (issue #228)
# ---------------------------------------------------------------------------

_TRACK = "/org/videolan/vlc/playlist/7"


def _scrub_props(**metadata: Any) -> dict[str, Any]:
    """Player properties for a 180 s track, 60 s in, with a VLC trackid."""
    return {
        "PlaybackStatus": "Playing",
        "Position": 60_000_000,
        "Metadata": {"mpris:trackid": _TRACK, "mpris:length": 180_000_000, **metadata},
    }


@pytest.mark.parametrize(
    ("seconds", "expected_us"),
    [
        # Seconds on the wire -> microseconds on the bus, rounded.
        (42.5, 42_500_000),
        (0.0, 0),
        (90.0000004, 90_000_000),
        # Clamped to [0, length]: Rhythmbox wraps a negative SetPosition
        # into a huge seek, and the spec ignores one past the end.
        (-5.0, 0),
        (999.0, 180_000_000),
    ],
)
def test_plan_absolute_seek_sets_a_clamped_position(seconds: float, expected_us: int) -> None:
    assert _plan_absolute_seek(_scrub_props(), seconds) == (
        "SetPosition",
        "ox",
        [_TRACK, expected_us],
    )


def test_plan_absolute_seek_retypes_a_string_trackid_as_an_object_path() -> None:
    """Rhythmbox and Spotify publish ``mpris:trackid`` typed ``s``; it is
    still sent as ``o``."""
    from dbus_fast.signature import Variant

    props = _unwrap(_scrub_props(**{"mpris:trackid": Variant("s", "/com/spotify/track/abc123")}))
    assert _plan_absolute_seek(props, 30.0) == (
        "SetPosition",
        "ox",
        ["/com/spotify/track/abc123", 30_000_000],
    )


@pytest.mark.parametrize(
    "props",
    [
        # Old Spotify builds: a URI, not an object path.
        _scrub_props(**{"mpris:trackid": "spotify:track:abc123"}),
        _scrub_props(**{"mpris:trackid": "/org/mpris/MediaPlayer2/TrackList/NoTrack"}),
        {**_scrub_props(), "Metadata": {"mpris:length": 180_000_000}},
    ],
)
def test_plan_absolute_seek_falls_back_to_a_relative_seek_without_a_trackid(
    props: dict[str, Any],
) -> None:
    """No usable trackid but a known Position: ``Seek`` by the difference,
    still clamped to the track."""
    assert _plan_absolute_seek(props, 75.0) == ("Seek", "x", [15_000_000])
    assert _plan_absolute_seek(props, -10.0) == ("Seek", "x", [-60_000_000])
    assert _plan_absolute_seek(props, 500.0) == ("Seek", "x", [120_000_000])


@pytest.mark.parametrize(
    ("props", "seconds"),
    [
        # Nothing to aim from: no Position and no SetPosition target.
        (None, 30.0),
        ({"PlaybackStatus": "Playing"}, 30.0),
        ({**_scrub_props(**{"mpris:trackid": "spotify:x"}), "Position": None}, 30.0),
        # Not a number a client can legitimately send.
        (_scrub_props(), float("nan")),
        (_scrub_props(), float("inf")),
        # Old Spotify builds: a URI trackid and a Position stuck at 0. A
        # ``Seek`` by the difference from 0 would land at the wrong place
        # (1:30 + 2:00 = 3:30), so a zero Position isn't aimed from —
        # playing or paused, and even when the target is 0:00 too.
        ({**_scrub_props(**{"mpris:trackid": "spotify:track:abc123"}), "Position": 0}, 120.0),
        (
            {
                **_scrub_props(**{"mpris:trackid": "spotify:track:abc123"}),
                "Position": 0,
                "PlaybackStatus": "Paused",
            },
            120.0,
        ),
        ({**_scrub_props(**{"mpris:trackid": "spotify:track:abc123"}), "Position": 0}, 0.0),
    ],
)
def test_plan_absolute_seek_returns_none_when_it_cannot_aim(
    props: dict[str, Any] | None, seconds: float
) -> None:
    assert _plan_absolute_seek(props, seconds) is None


@pytest.mark.parametrize("seconds", [60.0, 60.0000004])
def test_plan_absolute_seek_already_there_sends_nothing(seconds: float) -> None:
    """The ``Seek`` fallback's target is the current Position: nothing to
    send (and never ``Seek(0)``, which trips a check in Chromium). That is
    not a failure — it's told apart from "can't aim"."""
    props = _scrub_props(**{"mpris:trackid": "spotify:x"})
    assert _plan_absolute_seek(props, seconds) == _ALREADY_THERE


def test_plan_absolute_seek_with_a_trackid_trusts_a_zero_position() -> None:
    """``SetPosition`` is absolute, so a stale Position can't misdirect
    it: a player at 0 with a usable trackid still scrubs."""
    props = {**_scrub_props(), "Position": 0}
    assert _plan_absolute_seek(props, 120.0) == ("SetPosition", "ox", [_TRACK, 120_000_000])


def test_plan_absolute_seek_without_a_length_never_sets_position() -> None:
    """No usable ``mpris:length`` (VLC's -1 for a live stream): the client
    hides the scrubber, and a stray seek falls back to ``Seek`` rather
    than ``SetPosition``."""
    props = {**_scrub_props(), "Metadata": {"mpris:trackid": _TRACK, "mpris:length": -1}}
    assert _plan_absolute_seek(props, 75.0) == ("Seek", "x", [15_000_000])


@pytest.mark.asyncio
async def test_send_command_seek_passes_the_value_through_as_set_position() -> None:
    """The scrubber's ``media_command`` ``seek`` (absolute seconds) reaches
    the player as one ``SetPosition`` aimed at a fresh ``GetAll``'s
    trackid."""
    bus = FakeDbusBus()
    bus.set_player_properties("org.mpris.MediaPlayer2.vlc", _scrub_props())
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}
    seen: list[tuple[str, str | None, dict[str, Any]]] = []
    backend.set_diagnostic_listener(lambda kind, row, data: seen.append((kind, row, data)))

    await backend.send_command("vlc", "seek", 123.25)
    assert bus.calls[0]["member"] == "GetAll"
    [call] = _seek_calls(bus)
    assert (call["member"], call["signature"], call["body"]) == (
        "SetPosition",
        "ox",
        [_TRACK, 123_250_000],
    )
    assert seen == [("command", "vlc", {"command": "seek", "value": 123.25})]
    # Like the ±10 s skips, it queues a Position re-read.
    assert "vlc" in backend._position_dirty


@pytest.mark.asyncio
async def test_send_command_seek_without_a_value_is_a_noop() -> None:
    bus = FakeDbusBus()
    bus.set_player_properties("org.mpris.MediaPlayer2.vlc", _scrub_props())
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}

    await backend.send_command("vlc", "seek")
    assert bus.calls == []


@pytest.mark.asyncio
async def test_send_command_seek_that_cannot_be_planned_reports_it() -> None:
    """A player that publishes neither a trackid + length nor a Position
    can't be aimed: say so (not retryable) rather than drop the release."""
    bus = FakeDbusBus()
    bus.set_player_properties("org.mpris.MediaPlayer2.vlc", {"PlaybackStatus": "Playing"})
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}

    with pytest.raises(MprisCommandError) as excinfo:
        await backend.send_command("vlc", "seek", 30.0)
    assert excinfo.value.retryable is False
    assert _seek_calls(bus) == []


@pytest.mark.asyncio
async def test_send_command_seek_to_where_the_player_already_is_is_quiet() -> None:
    """A release that lands on the reported Position in the ``Seek``
    fallback sends nothing and raises nothing — no error toast for a seek
    that didn't need sending."""
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.spotify", _scrub_props(**{"mpris:trackid": "spotify:x"})
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"spotify"}
    seen: list[tuple[str, str | None, dict[str, Any]]] = []
    backend.set_diagnostic_listener(lambda kind, row, data: seen.append((kind, row, data)))

    await backend.send_command("spotify", "seek", 60.0)
    assert _seek_calls(bus) == []
    assert seen == [
        ("command", "spotify", {"command": "seek", "value": 60.0, "skipped": "already there"})
    ]


@pytest.mark.asyncio
async def test_send_command_seek_from_a_stuck_zero_position_refuses() -> None:
    """Old Spotify: URI trackid, Position stuck at 0 while it's really at
    1:30. Dragging to 2:00 must not send ``Seek(+120 s)`` (it would land
    at 3:30) — it reports "can't jump" instead."""
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.spotify",
        {**_scrub_props(**{"mpris:trackid": "spotify:track:abc123"}), "Position": 0},
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"spotify"}

    with pytest.raises(MprisCommandError) as excinfo:
        await backend.send_command("spotify", "seek", 120.0)
    assert excinfo.value.retryable is False
    assert _seek_calls(bus) == []


@pytest.mark.asyncio
async def test_send_command_seek_probe_failure_is_retryable() -> None:
    """A failed ``GetAll`` (a busy player, a timeout) is a transient read
    failure, not "this player can't jump": the error offers Retry."""
    bus = FakeDbusBus()
    bus.set_player_properties("org.mpris.MediaPlayer2.vlc", _scrub_props())
    real_call = bus.call

    async def flaky_call(message: Any) -> Any:
        if message.member == "GetAll":
            raise TimeoutError("GetAll timed out")
        return await real_call(message)

    bus.call = flaky_call  # type: ignore[method-assign]
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}

    with pytest.raises(MprisCommandError) as excinfo:
        await backend.send_command("vlc", "seek", 30.0)
    assert excinfo.value.retryable is True
    assert excinfo.value.message == "couldn't read the player's position"
    assert _seek_calls(bus) == []


@pytest.mark.asyncio
async def test_fake_backend_records_the_seek_value() -> None:
    fake = FakeMprisBackend()
    seen: list[tuple[str, str | None, dict[str, Any]]] = []
    fake.set_diagnostic_listener(lambda kind, row, data: seen.append((kind, row, data)))
    await fake.send_command("vlc", "next")
    await fake.send_command("vlc", "seek", 42.0)
    assert fake.commands == [("vlc", "next"), ("vlc", "seek", 42.0)]
    assert seen == [
        ("command", "vlc", {"command": "next"}),
        ("command", "vlc", {"command": "seek", "value": 42.0}),
    ]


@pytest.mark.asyncio
async def test_send_command_seek_rejected_raises_for_feedback() -> None:
    """A player that rejects ``Seek`` surfaces the same structured
    failure as the other transport commands (issue #64)."""
    bus = FakeDbusBus()
    bus.player_methods = lambda _dest, _member: False  # ERROR reply
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}

    with pytest.raises(MprisCommandError) as excinfo:
        await backend.send_command("vlc", "seek-forward")
    assert excinfo.value.message == "player rejected the command"


@pytest.mark.asyncio
async def test_send_command_unknown_command_is_a_noop() -> None:
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}

    await backend.send_command("vlc", "stop")
    assert bus.calls == []


@pytest.mark.asyncio
async def test_send_command_unknown_row_raises_for_feedback() -> None:
    """A row that vanished is reported, not silently dropped (issue #64)."""
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}

    with pytest.raises(MprisCommandError) as excinfo:
        await backend.send_command("nonexistent", "next")
    assert excinfo.value.row_id == "nonexistent"
    assert excinfo.value.retryable is True
    assert bus.calls == []


@pytest.mark.asyncio
async def test_send_command_bus_error_raises_and_still_reports_diagnostic() -> None:
    """A rejected D-Bus call raises for feedback (issue #64) while keeping
    the diagnostic event the ring buffer already relied on."""
    bus = FakeDbusBus()
    bus.player_methods = lambda _dest, _member: False  # ERROR reply
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}
    seen: list[tuple[str, str | None, dict[str, Any]]] = []
    backend.set_diagnostic_listener(lambda kind, row, data: seen.append((kind, row, data)))

    with pytest.raises(MprisCommandError):
        await backend.send_command("vlc", "next")
    assert [kind for kind, _, _ in seen] == ["dbus_error"]


@pytest.mark.asyncio
async def test_identity_returns_cached_mpris_identity() -> None:
    backend = DbusMprisBackend()
    backend._identities["vlc"] = "VLC media player"
    assert backend.identity("vlc") == "VLC media player"
    assert backend.identity("gone") is None


# ---------------------------------------------------------------------------
# Slice 4 — NameOwnerChanged subscribes and reconciles row_ids
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_start_subscribes_to_name_owner_changed() -> None:
    """``start()`` registers a message handler that reconciles the row set
    on every ``org.freedesktop.DBus.NameOwnerChanged`` signal (issue #52
    acceptance criterion 3). The bus factory is called once with the
    session bus type."""

    captured: dict[str, Any] = {}

    def factory(bus_type: Any) -> FakeDbusBus:
        bus = FakeDbusBus()
        bus.bus_type = bus_type
        captured["bus"] = bus
        return bus

    backend = DbusMprisBackend(bus_factory=factory)
    await backend.start()

    from dbus_fast import BusType

    assert captured["bus"].connected is True
    assert captured["bus"].bus_type is BusType.SESSION
    assert captured["bus"].message_handlers, "expected one message handler"


@pytest.mark.asyncio
async def test_name_owner_changed_adds_a_new_row() -> None:
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend.list_names = _static_list_names(["org.mpris.MediaPlayer2.vlc"])
    backend._bus = bus
    bus.add_message_handler(backend._on_message)
    await backend.refresh_names()
    assert backend.row_ids() == ["vlc"]

    # A new player appears: org.mpris.MediaPlayer2.spotify registered
    # with owner ":1.99". The handler extends the row set in
    # bus-discovery order: the new entry sits at the tail (matching
    # GNOME Shell — issue #58).
    bus.emit_name_owner_changed("org.mpris.MediaPlayer2.spotify", None, ":1.99")
    assert backend.row_ids() == ["vlc", "spotify"]


@pytest.mark.asyncio
async def test_name_owner_changed_removes_a_row() -> None:
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend.list_names = _static_list_names(
        ["org.mpris.MediaPlayer2.vlc", "org.mpris.MediaPlayer2.spotify"]
    )
    backend._bus = bus
    bus.add_message_handler(backend._on_message)
    await backend.refresh_names()
    # Initial refresh preserves the input order (vlc first, spotify second).
    assert backend.row_ids() == ["vlc", "spotify"]

    # VLC shuts down; its name is released. The handler must drop
    # ``vlc`` from the row set while leaving ``spotify`` in place.
    bus.emit_name_owner_changed("org.mpris.MediaPlayer2.vlc", ":1.42", None)
    assert backend.row_ids() == ["spotify"]


@pytest.mark.asyncio
async def test_name_owner_changed_rename_is_remove_then_add() -> None:
    """A bus name handoff (same suffix, new owner) is treated as
    remove-then-add: the row's owner and cached state are cleared,
    then re-registered under the new owner. The end state is
    ``vlc`` again with the new unique name (issue #52 acceptance
    criterion 6)."""
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    bus.add_message_handler(backend._on_message)

    # Step 1: only one player, owned by ":1.1".
    backend.list_names = _static_list_names(["org.mpris.MediaPlayer2.vlc"])  # type: ignore[attr-defined]
    await backend.refresh_names()
    backend._owners["vlc"] = ":1.1"
    assert backend.row_ids() == ["vlc"]

    # Step 2: vlc hands its name off to ":1.2". The handler should
    # drop the cached entry, then re-add for the new owner.
    bus.emit_name_owner_changed("org.mpris.MediaPlayer2.vlc", ":1.1", ":1.2")
    assert backend.row_ids() == ["vlc"]
    assert backend._owners["vlc"] == ":1.2"


@pytest.mark.asyncio
async def test_name_owner_changed_reports_add_remove_and_handoff_diagnostics() -> None:
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    bus.add_message_handler(backend._on_message)
    seen: list[tuple[str, str | None, dict[str, Any]]] = []
    backend.set_diagnostic_listener(lambda kind, row, data: seen.append((kind, row, data)))

    bus.emit_name_owner_changed("org.mpris.MediaPlayer2.vlc", None, ":1.1")
    bus.emit_name_owner_changed("org.mpris.MediaPlayer2.vlc", ":1.1", ":1.2")
    bus.emit_name_owner_changed("org.mpris.MediaPlayer2.vlc", ":1.2", None)

    assert seen == [
        ("player_added", "vlc", {"owner": ":1.1"}),
        ("player_added", "vlc", {"owner": ":1.2", "handoff": True}),
        ("player_removed", "vlc", {"old_owner": ":1.2"}),
    ]


# ---------------------------------------------------------------------------
# Slice 5 — PropertiesChanged updates the cached state live
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_properties_changed_updates_cached_state() -> None:
    """A ``PropertiesChanged`` signal for the Player interface refreshes
    the daemon's cached ``MediaState`` so the next ``read_state`` read
    returns the new state without another GetAll round-trip.

    Caching is the implementation detail; the observable seam is that
    a single ``read_state`` after the signal returns the new state
    without any D-Bus call.
    """
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}
    # The owner map is normally populated by the start() path via
    # GetNameOwner; tests bypass start() and inject it directly so the
    # PropertiesChanged sender has somewhere to land.
    backend._owners = {"vlc": ":1.42"}
    bus.set_owner("org.mpris.MediaPlayer2.vlc", ":1.42")
    bus.add_message_handler(backend._on_message)

    # Initial state reads from the bus.
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc", {"PlaybackStatus": "Paused"}
    )
    state = await backend.read_state("vlc")
    assert state is not None
    assert state.playing is False
    # Two GetAll calls on the first read: root (Identity) + Player state.
    assert len(bus.calls) == 2

    # PropertiesChanged: player transitioned to Playing.
    bus.emit_properties_changed(
        "org.mpris.MediaPlayer2.vlc",
        PLAYER_INTERFACE,
        {"PlaybackStatus": "Playing"},
    )

    # Re-read: must reflect the new state without re-issuing GetAll.
    state = await backend.read_state("vlc")
    assert state is not None
    assert state.playing is True
    # No new GetAll: the signal refreshed the Player cache and the
    # Identity is cached from the first read. The only new call is the
    # single ``Position`` re-read a playback transition triggers (#226),
    # since Position itself never signals.
    new_calls = bus.calls[2:]
    assert [c["member"] for c in new_calls] == ["Get"]
    assert new_calls[0]["body"] == [PLAYER_INTERFACE, "Position"]


# ---------------------------------------------------------------------------
# Slice 6a — read_state extracts the documented field subset
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_read_state_extracts_documented_field_subset() -> None:
    """``read_state`` populates only the documented Player fields
    (issue #52 acceptance criterion 4): ``PlaybackStatus``,
    ``Metadata.title`` and ``Metadata.artist``, ``DesktopEntry``,
    ``CanGoNext``, ``CanGoPrevious``. Other ``MediaState`` slots
    stay ``None`` so a future contributor adding new ones knows the
    subset is intentional."""
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc",
        {
            "PlaybackStatus": "Playing",
            "Metadata": {"xesam:title": "Now Playing", "xesam:artist": ["Bangles"]},
            "DesktopEntry": "vlc.desktop",
            "CanGoNext": True,
            "CanGoPrevious": False,
            # The spec says populate only the documented subset; other
            # Player properties the backend sees must be ignored.
            "LoopStatus": "Track",
            "Rate": 1.5,
            "Volume": 0.42,
        },
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}

    state = await backend.read_state("vlc")
    assert state is not None
    assert state.desktop_entry == "vlc.desktop"
    assert state.can_go_next is True
    assert state.can_go_previous is False
    # ``Rate`` drives the client's position extrapolation (#226) and
    # ``Volume`` the expanded player's slider (#229, 0..1 -> 0..100), so
    # both ride along now.
    assert state.rate == 1.5
    assert state.volume == 42


@pytest.mark.parametrize("can_seek", [True, False])
@pytest.mark.asyncio
async def test_read_state_reads_can_seek(can_seek: bool) -> None:
    """``CanSeek`` gates the row's ±10 s buttons, so it rides on the
    state like ``CanGoNext`` / ``CanGoPrevious``."""
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc",
        {"PlaybackStatus": "Playing", "CanSeek": can_seek},
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}

    state = await backend.read_state("vlc")
    assert state is not None
    assert state.can_seek is can_seek


@pytest.mark.asyncio
async def test_read_state_can_seek_none_when_unreported() -> None:
    """A player that omits ``CanSeek`` leaves it ``None`` (unknown), which
    the browser treats as live rather than greying the buttons out."""
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc", {"PlaybackStatus": "Playing"}
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}

    state = await backend.read_state("vlc")
    assert state is not None
    assert state.can_seek is None


@pytest.mark.asyncio
async def test_properties_changed_updates_can_seek() -> None:
    """A ``CanSeek`` flip (e.g. a live stream starts) reaches the cached
    state without another GetAll."""
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}
    backend._owners = {"vlc": ":1.42"}
    bus.set_owner("org.mpris.MediaPlayer2.vlc", ":1.42")
    bus.add_message_handler(backend._on_message)
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc", {"PlaybackStatus": "Playing", "CanSeek": True}
    )
    state = await backend.read_state("vlc")
    assert state is not None and state.can_seek is True
    calls_before = len(bus.calls)

    bus.emit_properties_changed(
        "org.mpris.MediaPlayer2.vlc", PLAYER_INTERFACE, {"CanSeek": False}
    )

    state = await backend.read_state("vlc")
    assert state is not None
    assert state.can_seek is False
    assert len(bus.calls) == calls_before


# ---------------------------------------------------------------------------
# Issue #232 — CanControl / CanPlay / CanPause
# ---------------------------------------------------------------------------

# (MPRIS property, MediaState field). ``CanControl = false`` makes the row
# view-only; ``CanPlay`` / ``CanPause`` gate play-pause in whichever
# direction it would act.
CONTROL_FLAGS = [
    ("CanControl", "can_control"),
    ("CanPlay", "can_play"),
    ("CanPause", "can_pause"),
]


@pytest.mark.parametrize("value", [True, False])
@pytest.mark.parametrize(("prop", "field"), CONTROL_FLAGS)
@pytest.mark.asyncio
async def test_read_state_reads_control_flags(prop: str, field: str, value: bool) -> None:
    """Each control flag rides on the state verbatim, like ``CanSeek``."""
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc", {"PlaybackStatus": "Playing", prop: value}
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}

    state = await backend.read_state("vlc")
    assert state is not None
    assert getattr(state, field) is value


@pytest.mark.parametrize(("prop", "field"), CONTROL_FLAGS)
@pytest.mark.asyncio
async def test_read_state_control_flags_none_when_unreported_or_malformed(
    prop: str, field: str
) -> None:
    """An omitted flag — or one with the wrong D-Bus type — is ``None``
    (unknown), which the browser keeps live rather than disabling."""
    for properties in ({"PlaybackStatus": "Playing"}, {"PlaybackStatus": "Playing", prop: "yes"}):
        bus = FakeDbusBus()
        bus.set_player_properties("org.mpris.MediaPlayer2.vlc", properties)
        backend = DbusMprisBackend()
        backend._bus = bus
        backend._owned_names = {"vlc"}

        state = await backend.read_state("vlc")
        assert state is not None
        assert getattr(state, field) is None


@pytest.mark.parametrize(("prop", "field"), CONTROL_FLAGS)
@pytest.mark.asyncio
async def test_properties_changed_updates_control_flags(prop: str, field: str) -> None:
    """A flag flip in ``PropertiesChanged`` reaches the cached state
    without another GetAll; a malformed value leaves it untouched."""
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}
    backend._owners = {"vlc": ":1.42"}
    bus.set_owner("org.mpris.MediaPlayer2.vlc", ":1.42")
    bus.add_message_handler(backend._on_message)
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc", {"PlaybackStatus": "Playing", prop: True}
    )
    state = await backend.read_state("vlc")
    assert state is not None and getattr(state, field) is True
    calls_before = len(bus.calls)

    bus.emit_properties_changed("org.mpris.MediaPlayer2.vlc", PLAYER_INTERFACE, {prop: False})
    state = await backend.read_state("vlc")
    assert state is not None
    assert getattr(state, field) is False

    bus.emit_properties_changed("org.mpris.MediaPlayer2.vlc", PLAYER_INTERFACE, {prop: 1})
    state = await backend.read_state("vlc")
    assert state is not None
    assert getattr(state, field) is False
    assert len(bus.calls) == calls_before


@pytest.mark.asyncio
async def test_read_state_populates_app_name_from_root_identity() -> None:
    """``read_state`` reads the root-interface ``Identity`` and exposes
    it as ``app_name`` — the human-readable player name (e.g. "VLC media
    player") the browser renders as a per-row header."""
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc", {"PlaybackStatus": "Playing"}
    )
    bus.set_root_properties(
        "org.mpris.MediaPlayer2.vlc", {"Identity": "VLC media player"}
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}

    state = await backend.read_state("vlc")
    assert state is not None
    assert state.app_name == "VLC media player"

    # Identity is stable, so it's fetched once and cached: a second read
    # issues no further root-interface GetAll.
    root_getalls = [
        c for c in bus.calls if c["member"] == "GetAll" and c["body"] == [ROOT_INTERFACE]
    ]
    assert len(root_getalls) == 1
    await backend.read_state("vlc")
    root_getalls = [
        c for c in bus.calls if c["member"] == "GetAll" and c["body"] == [ROOT_INTERFACE]
    ]
    assert len(root_getalls) == 1


@pytest.mark.asyncio
async def test_read_state_app_name_none_when_no_identity() -> None:
    """A player that publishes no ``Identity`` leaves ``app_name`` None
    (the browser then renders no header) rather than raising."""
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.mpv", {"PlaybackStatus": "Playing"}
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"mpv"}

    state = await backend.read_state("mpv")
    assert state is not None
    assert state.app_name is None


@pytest.mark.asyncio
async def test_properties_changed_unwraps_variant_values() -> None:
    """``PropertiesChanged`` delivers ``a{sv}`` values boxed in
    ``dbus_fast`` ``Variant`` objects (``Metadata`` is itself a Variant
    wrapping a nested ``a{sv}``). The signal handler must unwrap them —
    a raw ``Variant`` is unhashable and blows up the ``PlaybackStatus``
    membership check (regression: the browser showed nothing for a real
    playing VLC)."""
    from dbus_fast.signature import Variant

    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}
    backend._owners = {"vlc": ":1.42"}
    bus.set_owner("org.mpris.MediaPlayer2.vlc", ":1.42")
    bus.add_message_handler(backend._on_message)

    # Signal body shaped like the real bus: every value is a Variant.
    bus.emit_properties_changed(
        "org.mpris.MediaPlayer2.vlc",
        PLAYER_INTERFACE,
        {
            "PlaybackStatus": Variant("s", "Playing"),
            "Metadata": Variant(
                "a{sv}",
                {
                    "xesam:title": Variant("s", "Two In The Bush"),
                    "xesam:artist": Variant("as", ["Outback"]),
                },
            ),
            "CanGoNext": Variant("b", True),
        },
    )

    # The entry the signal built (``read_state`` would replace it with a
    # full ``GetAll`` — the row had never been read — so look at the cache).
    state = backend._states.get("vlc")
    assert state is not None
    assert state.playing is True
    assert state.title == "Two In The Bush"
    assert state.artist == "Outback"
    assert state.can_go_next is True


# ---------------------------------------------------------------------------
# Slice 6c — art_token + art_url cache (issue #57)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_read_state_sets_art_token_from_mpris_arturl_file() -> None:
    """A ``file://`` ``mpris:artUrl`` becomes a stable, hash-based
    ``art_token`` on the ``MediaState``. The client uses the token as
    a cache-buster on its ``<img>``; the URL itself never travels
    (issue #57)."""
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc",
        {
            "PlaybackStatus": "Playing",
            "Metadata": {
                "xesam:title": "Track",
                "mpris:artUrl": "file:///home/u/.cache/vlc/art/one.jpg",
            },
        },
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}

    state = await backend.read_state("vlc")
    assert state is not None
    assert state.art_token == _art_token(
        "file:///home/u/.cache/vlc/art/one.jpg"
    )
    # And the same token is what the proxy would advertise.
    assert backend.art_url("vlc") == "file:///home/u/.cache/vlc/art/one.jpg"


@pytest.mark.asyncio
async def test_read_state_handles_http_and_data_arturl_shapes() -> None:
    """``mpris:artUrl`` can be ``file://``, ``http(s)://``, or
    ``data:``; all three must produce a non-None ``art_token`` and be
    cached verbatim on the backend for the proxy to fetch. Unknown
    shapes / missing values leave the token null (issue #57)."""
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.spotify",
        {
            "PlaybackStatus": "Playing",
            "Metadata": {
                "xesam:title": "Remote",
                "mpris:artUrl": "https://example.com/cover.jpg",
            },
        },
    )
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.firefox",
        {
            "PlaybackStatus": "Playing",
            "Metadata": {
                "xesam:title": "Inline",
                "mpris:artUrl": "data:image/png;base64,AAAA",
            },
        },
    )
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.mpv",
        {
            "PlaybackStatus": "Playing",
            "Metadata": {
                "xesam:title": "Bogus",
                "mpris:artUrl": "smb://server/cover.jpg",
            },
        },
    )
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.legacy",
        {
            "PlaybackStatus": "Playing",
            "Metadata": {"xesam:title": "No art"},
        },
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"spotify", "firefox", "mpv", "legacy"}

    spotify = await backend.read_state("spotify")
    assert spotify is not None
    assert spotify.art_token == _art_token("https://example.com/cover.jpg")
    assert backend.art_url("spotify") == "https://example.com/cover.jpg"

    firefox = await backend.read_state("firefox")
    assert firefox is not None
    assert firefox.art_token == _art_token("data:image/png;base64,AAAA")
    assert backend.art_url("firefox") == "data:image/png;base64,AAAA"

    mpv = await backend.read_state("mpv")
    assert mpv is not None
    # ``smb://`` isn't a known shape — token stays null, no cache entry
    # written so the proxy 404s cleanly.
    assert mpv.art_token is None
    assert backend.art_url("mpv") is None

    legacy = await backend.read_state("legacy")
    assert legacy is not None
    assert legacy.art_token is None
    assert backend.art_url("legacy") is None


@pytest.mark.asyncio
async def test_properties_changed_updates_art_token_on_track_change() -> None:
    """A ``PropertiesChanged`` signal carrying a new ``Metadata``
    (with a different ``mpris:artUrl``) updates the cached
    ``art_token`` and the proxy's artUrl cache, so the client's
    next ``<img>`` request reflects the new cover (issue #57)."""
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}
    backend._owners = {"vlc": ":1.42"}
    bus.set_owner("org.mpris.MediaPlayer2.vlc", ":1.42")
    bus.add_message_handler(backend._on_message)

    # Initial track: artUrl = file:///cache/vlc/old.png.
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc",
        {
            "PlaybackStatus": "Playing",
            "Metadata": {
                "xesam:title": "Old Track",
                "mpris:artUrl": "file:///cache/vlc/old.png",
            },
        },
    )
    state = await backend.read_state("vlc")
    assert state is not None
    assert state.art_token == _art_token("file:///cache/vlc/old.png")
    assert backend.art_url("vlc") == "file:///cache/vlc/old.png"

    # Track skip: PropertiesChanged carries a new Metadata.
    bus.emit_properties_changed(
        "org.mpris.MediaPlayer2.vlc",
        PLAYER_INTERFACE,
        {
            "Metadata": {
                "xesam:title": "New Track",
                "mpris:artUrl": "file:///cache/vlc/new.png",
            },
        },
    )

    state = await backend.read_state("vlc")
    assert state is not None
    assert state.art_token == _art_token("file:///cache/vlc/new.png")
    assert state.title == "New Track"
    assert backend.art_url("vlc") == "file:///cache/vlc/new.png"


@pytest.mark.asyncio
async def test_properties_changed_clears_art_when_arturl_disappears() -> None:
    """If the new ``Metadata`` no longer carries an ``mpris:artUrl``
    (e.g. the player moved to a track with no cover), the cached token
    and URL both clear so the client falls back to the disc icon
    rather than requesting a stale URL."""
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = {"vlc"}
    backend._owners = {"vlc": ":1.42"}
    bus.set_owner("org.mpris.MediaPlayer2.vlc", ":1.42")
    bus.add_message_handler(backend._on_message)

    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc",
        {
            "PlaybackStatus": "Playing",
            "Metadata": {
                "xesam:title": "With art",
                "mpris:artUrl": "file:///cache/vlc/x.png",
            },
        },
    )
    state = await backend.read_state("vlc")
    assert state is not None
    assert state.art_token is not None
    assert backend.art_url("vlc") == "file:///cache/vlc/x.png"

    # Track change: new Metadata has no mpris:artUrl.
    bus.emit_properties_changed(
        "org.mpris.MediaPlayer2.vlc",
        PLAYER_INTERFACE,
        {"Metadata": {"xesam:title": "Without art"}},
    )

    state = await backend.read_state("vlc")
    assert state is not None
    assert state.art_token is None
    assert backend.art_url("vlc") is None


@pytest.mark.asyncio
async def test_name_owner_changed_drops_cached_art_url() -> None:
    """When a bus name is removed (or handed off), the cached
    ``art_url`` for that row goes with it — the next read repopulates
    it from the new owner's metadata."""
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    bus.add_message_handler(backend._on_message)

    backend.list_names = _static_list_names(["org.mpris.MediaPlayer2.vlc"])  # type: ignore[attr-defined]
    await backend.refresh_names()
    backend._owners["vlc"] = ":1.1"
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc",
        {
            "PlaybackStatus": "Playing",
            "Metadata": {"mpris:artUrl": "file:///cache/vlc/x.png"},
        },
    )
    state = await backend.read_state("vlc")
    assert state is not None
    assert backend.art_url("vlc") == "file:///cache/vlc/x.png"

    # vlc shuts down: cache is cleared.
    bus.emit_name_owner_changed("org.mpris.MediaPlayer2.vlc", ":1.1", None)
    assert backend.art_url("vlc") is None


def test_fake_backend_art_url_is_none_when_unset() -> None:
    """``FakeMprisBackend`` doesn't track art — the proxy in tests
    that don't care about art just gets None. ``MediaState.art_token``
    travels through the wire as-is, so a test fixture can populate
    it on the underlying state to exercise the client side."""
    backend = FakeMprisBackend({})
    assert backend.art_url("anything") is None


# ---------------------------------------------------------------------------
# Slice 6b — start() installs AddMatch rules so signals arrive in production
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_start_installs_match_rules() -> None:
    """``start()`` registers D-Bus ``AddMatch`` rules so the bus daemon
    pushes ``NameOwnerChanged`` and ``PropertiesChanged`` to this
    connection. Without them, ``add_message_handler`` doesn't see
    production signals — every test that exercises the handlers
    relies on this."""
    bus = FakeDbusBus()

    def factory(_bt: Any) -> FakeDbusBus:
        return bus

    backend = DbusMprisBackend(bus_factory=factory)
    await backend.start()

    try:
        # Two AddMatch calls: NameOwnerChanged + PropertiesChanged.
        add_match = [
            c for c in bus.calls if c["interface"] == "org.freedesktop.DBus"
            and c["member"] == "AddMatch"
        ]
        rules = [c["body"][0] for c in add_match]
        assert any("NameOwnerChanged" in rule for rule in rules)
        assert any(
            "PropertiesChanged" in rule and "org.mpris" in rule for rule in rules
        )
    finally:
        await backend.stop()


# ---------------------------------------------------------------------------
# Slice 6 — connect_mpris_backend factory
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_connect_mpris_backend_returns_none_when_no_deck_has_nowplaying() -> None:
    """The factory only opens the bus when at least one loaded deck
    declares a ``nowplaying`` widget (issue #52 acceptance criterion 1)."""

    captured: dict[str, Any] = {}

    def factory(_bt: Any) -> FakeDbusBus:
        bus = FakeDbusBus()
        captured["bus"] = bus
        return bus

    store = _store_with_decks(
        [
            ("default", [{"id": "btn", "kind": "button"}]),
            ("firefox", [{"id": "btn", "kind": "button"}]),
        ]
    )

    backend = connect_mpris_backend(store, factory)
    assert backend is None
    assert captured == {}


@pytest.mark.asyncio
async def test_connect_mpris_backend_returns_backend_when_a_deck_has_nowplaying() -> None:
    def factory(_bt: Any) -> FakeDbusBus:
        return FakeDbusBus()

    store = _store_with_decks(
        [
            (
                "mpris",
                [{"id": "browser", "kind": "nowplaying", "size": [4, 2]}],
            ),
        ]
    )
    backend = connect_mpris_backend(store, factory)
    assert backend is not None
    await backend.stop()


# ---------------------------------------------------------------------------
# Deck-store test helper (lightweight stand-in for DeckStore.values)
# ---------------------------------------------------------------------------


def _store_with_decks(spec: list[tuple[str, list[dict[str, Any]]]]) -> Any:
    """A duck-typed :class:`DeckStore` exposing ``.decks``.

    The factory only reads ``deck.widgets[*].kind``, so a namedtuple
    per fake deck is enough — no need for a three-class ladder.
    """

    def _deck(spec_id: str, widget_specs: list[dict[str, Any]]) -> Any:
        deck = type("L", (), {})()
        deck.id = spec_id
        widgets: list[Any] = []
        for w in widget_specs:
            widget = type("W", (), {})()
            widget.id = w.get("id")
            widget.kind = w.get("kind")
            widgets.append(widget)
        deck.widgets = widgets
        return deck

    class _Store:
        def __init__(self) -> None:
            self._decks: list[Any] = [_deck(_id, ws) for _id, ws in spec]

        @property
        def decks(self) -> list[Any]:
            return list(self._decks)

    return _Store()



# ---------------------------------------------------------------------------
# Bring to front (issue #233): root-interface hints + MPRIS Raise
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_read_state_takes_desktop_entry_from_the_root_interface() -> None:
    """``DesktopEntry`` lives on the root ``org.mpris.MediaPlayer2``
    interface, not on Player, so a Player ``GetAll`` never carries it. The
    root read that already fetches ``Identity`` supplies it."""
    bus = FakeDbusBus()
    bus.set_player_properties("org.mpris.MediaPlayer2.vlc", {"PlaybackStatus": "Playing"})
    bus.set_root_properties(
        "org.mpris.MediaPlayer2.vlc",
        {"Identity": "VLC media player", "DesktopEntry": "vlc", "CanRaise": False},
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]

    state = await backend.read_state("vlc")
    assert state is not None
    assert state.desktop_entry == "vlc"


@pytest.mark.asyncio
async def test_window_hints_carry_root_properties_and_the_owner_pid() -> None:
    bus = FakeDbusBus()
    bus.set_player_properties("org.mpris.MediaPlayer2.vlc.instance77", {})
    bus.set_root_properties(
        "org.mpris.MediaPlayer2.vlc.instance77",
        {"Identity": "VLC media player", "DesktopEntry": "vlc", "CanRaise": False},
    )
    bus.set_pid("org.mpris.MediaPlayer2.vlc.instance77", 77)
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc.instance77"]

    hints = await backend.window_hints("vlc.instance77")
    assert hints is not None
    assert hints.bus_suffix == "vlc.instance77"
    assert hints.desktop_entry == "vlc"
    assert hints.identity == "VLC media player"
    assert hints.can_raise is False
    assert hints.pid == 77

    # Root properties and the pid are stable for a bus name: cached.
    calls_before = len(bus.calls)
    await backend.window_hints("vlc.instance77")
    assert len(bus.calls) == calls_before


@pytest.mark.asyncio
async def test_window_hints_without_a_pid_or_for_an_unknown_row() -> None:
    bus = FakeDbusBus()
    bus.set_player_properties("org.mpris.MediaPlayer2.rhythmbox", {})
    bus.set_root_properties(
        "org.mpris.MediaPlayer2.rhythmbox",
        {"Identity": "Rhythmbox", "DesktopEntry": "org.gnome.Rhythmbox3", "CanRaise": True},
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["rhythmbox"]

    hints = await backend.window_hints("rhythmbox")
    assert hints is not None
    assert hints.pid is None  # the bus wouldn't say
    assert hints.can_raise is True
    assert await backend.window_hints("gone") is None


@pytest.mark.asyncio
async def test_send_command_raise_calls_root_interface_raise() -> None:
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["rhythmbox"]

    await backend.send_command("rhythmbox", "raise")

    call = bus.calls[-1]
    assert call["destination"] == "org.mpris.MediaPlayer2.rhythmbox"
    assert call["path"] == MPRIS_OBJECT_PATH
    assert call["interface"] == ROOT_INTERFACE
    assert call["member"] == "Raise"
    assert call["body"] == []
    # Raising a window doesn't move the playhead: no Position re-read.
    assert "rhythmbox" not in backend._position_dirty


@pytest.mark.asyncio
async def test_send_command_skip_queues_a_position_reread() -> None:
    """Player-interface commands can move the playhead without a
    ``Seeked`` signal, so they mark the row for a ``Position`` re-read."""
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["rhythmbox"]

    await backend.send_command("rhythmbox", "next")

    assert "rhythmbox" in backend._position_dirty


@pytest.mark.asyncio
async def test_send_command_raise_rejected_raises_command_error() -> None:
    bus = FakeDbusBus()
    bus.player_methods = lambda _dest, _member: False
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["rhythmbox"]

    with pytest.raises(MprisCommandError):
        await backend.send_command("rhythmbox", "raise")


@pytest.mark.asyncio
async def test_fake_backend_window_hints_come_from_the_seeded_state() -> None:
    from deckd.media import MediaState

    fake = FakeMprisBackend(
        {
            "vlc": MediaState(
                available=True, app_name="VLC media player", desktop_entry="vlc", can_raise=True
            )
        }
    )
    hints = await fake.window_hints("vlc")
    assert hints is not None
    assert (hints.bus_suffix, hints.desktop_entry, hints.identity, hints.can_raise) == (
        "vlc",
        "vlc",
        "VLC media player",
        True,
    )
    assert await fake.window_hints("gone") is None
