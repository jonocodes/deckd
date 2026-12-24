"""``DbusMprisBackend`` against a fake session bus."""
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

pytestmark = requires_dbus


class FakeDbusBus:
    """Stand-in for ``dbus_fast.aio.MessageBus``: records every call and
    pushes signals into the backend's handlers via ``emit_*``."""

    def __init__(self) -> None:
        self.bus_type: Any = None
        self.connected = False
        self.disconnected = False
        self.call_count = 0
        self.calls: list[dict[str, Any]] = []
        self.message_handlers: list[Callable[[Any], Any]] = []
        self._properties: dict[str, dict[str, Any]] = {}
        self._root_properties: dict[str, dict[str, Any]] = {}
        # Bus name -> unique name; ``set_player_properties`` assigns one so
        # signals can be routed without an explicit ``set_owner``.
        self._owners: dict[str, str] = {}
        self._owner_counter = 1
        # ``(destination, member) -> False`` makes the reply an ERROR.
        self.player_methods: Callable[[str, str], bool] | None = None
        # A name without a pid answers with an ERROR, as the bus does for a
        # peer whose credentials it can't read.
        self._pids: dict[str, int] = {}
        # ``None`` stores the written value like an honest player; a test
        # swaps in a no-op for a player that replies OK and ignores writes.
        self.set_handler: Callable[[str, str, Any], None] | None = None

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
            # ``Message.new_method_return`` needs a real serial, which only
            # the wire assigns.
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
            # An unpublished property answers with an ERROR, as Rhythmbox
            # does with nothing loaded.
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
        """Sent from the row's unique name, as on the real bus."""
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
        """``body`` is passed through as-is so a test can send a malformed
        payload."""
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


def _static_list_names(names: list[str]) -> Callable[[], list[str]]:
    def _impl() -> list[str]:
        return list(names)

    return _impl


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

    # Bus order, not alphabetical.
    assert backend.row_ids() == ["vlc", "spotify"]


def test_playerctld_is_excluded_constant() -> None:
    assert "playerctld" in EXCLUDED_PLAYER_SUFFIXES


def test_row_ids_constant_set() -> None:
    assert MPRIS_BUS_PREFIX == "org.mpris.MediaPlayer2"
    assert MPRIS_OBJECT_PATH == "/org/mpris/MediaPlayer2"
    assert PLAYER_INTERFACE == "org.mpris.MediaPlayer2.Player"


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
    backend._owned_names = ["vlc"]

    state = await backend.read_state("vlc")

    assert state is not None
    assert state.available is True
    assert state.playing is True
    assert state.title == "Walk Like an Egyptian"
    assert state.artist == "The Bangles"
    assert state.position is None
    assert state.duration is None
    assert state.volume is None
    assert state.rate is None
    assert state.art_token is not None
    assert state.art_token == _art_token("file:///tmp/art.png")

    # One root-interface GetAll (``Identity``), one Player GetAll.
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
    backend._owned_names = ["spotify"]

    state = await backend.read_state("spotify")
    assert state is not None
    assert state.playing is False


@pytest.mark.asyncio
async def test_read_state_unknown_row_returns_none() -> None:
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]

    assert await backend.read_state("nonexistent") is None
    assert bus.calls == []


@pytest.mark.asyncio
async def test_send_command_play_pause_calls_playpause() -> None:
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]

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
    """Per the spec, ``PlayPause`` with ``CanPause = false`` "should have no
    effect and raise an error"."""
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc",
        {"PlaybackStatus": status, "CanPlay": True, "CanPause": False},
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]
    await backend.read_state("vlc")
    bus.calls.clear()

    await backend.send_command("vlc", "play-pause")
    assert [c["member"] for c in bus.calls] == ["Play"]
    assert bus.calls[0]["interface"] == PLAYER_INTERFACE


@pytest.mark.parametrize(
    "properties",
    [
        {"PlaybackStatus": "Paused", "CanPlay": True, "CanPause": True},
        {"PlaybackStatus": "Paused"},
        # The client disables this button; a stray command surfaces the
        # player's own error.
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
    backend._owned_names = ["vlc"]
    await backend.read_state("vlc")
    bus.calls.clear()

    await backend.send_command("vlc", "play-pause")
    assert [c["member"] for c in bus.calls] == ["PlayPause"]


@pytest.mark.asyncio
async def test_send_command_next_calls_next() -> None:
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]

    await backend.send_command("vlc", "next")
    assert bus.calls[0]["member"] == "Next"


@pytest.mark.asyncio
async def test_send_command_previous_calls_previous() -> None:
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]

    await backend.send_command("vlc", "previous")
    assert bus.calls[0]["member"] == "Previous"


def _seek_calls(bus: "FakeDbusBus") -> list[dict[str, Any]]:
    return [c for c in bus.calls if c["member"] in {"Seek", "SetPosition"}]


@pytest.mark.parametrize(
    ("command", "offset_us"),
    [("seek-back", -10_000_000), ("seek-forward", 10_000_000)],
)
@pytest.mark.asyncio
async def test_relative_seek_falls_back_to_seek_without_a_position(
    command: str, offset_us: int
) -> None:
    assert SEEK_STEP_SECONDS == 10
    bus = FakeDbusBus()
    bus.set_player_properties("org.mpris.MediaPlayer2.vlc", {"PlaybackStatus": "Playing"})
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]

    await backend.send_command("vlc", command)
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
        ("seek-back", 4_000_000, 0),
        ("seek-forward", 175_000_000, 180_000_000),
    ],
)
@pytest.mark.asyncio
async def test_relative_seek_uses_set_position_when_position_is_known(
    command: str, position: int, expected: int
) -> None:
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
    backend._owned_names = ["vlc"]

    await backend.send_command("vlc", command)
    [call] = _seek_calls(bus)
    assert call["member"] == "SetPosition"
    assert call["signature"] == "ox"
    assert call["body"] == ["/org/videolan/vlc/playlist/7", expected]


@pytest.mark.asyncio
async def test_relative_seek_falls_back_when_the_probe_is_rejected() -> None:
    """Rhythmbox errors on GetAll with nothing loaded."""
    bus = FakeDbusBus()
    real_call = bus.call

    async def call(message: Any) -> Any:
        if message.member == "GetAll":
            raise RuntimeError("Playback position not available")
        return await real_call(message)

    bus.call = call  # type: ignore[method-assign]
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]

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
        (None, "Seek"),
        ({**_KNOWN, "Position": None}, "Seek"),
        ({**_KNOWN, "Position": -1}, "Seek"),
        ({**_KNOWN, "Position": True}, "Seek"),
        ({**_KNOWN, "Metadata": {**_KNOWN["Metadata"], "mpris:length": 0}}, "Seek"),
        ({**_KNOWN, "Metadata": {**_KNOWN["Metadata"], "mpris:length": -1}}, "Seek"),
        ({**_KNOWN, "Metadata": {"mpris:length": 200_000_000}}, "Seek"),
        (
            {**_KNOWN, "Metadata": {**_KNOWN["Metadata"], "mpris:trackid": "/org/mpris/MediaPlayer2/TrackList/NoTrack"}},
            "Seek",
        ),
        ({**_KNOWN, "Metadata": {**_KNOWN["Metadata"], "mpris:trackid": "spotify:track:abc"}}, "Seek"),
        ({**_KNOWN, "Metadata": {**_KNOWN["Metadata"], "mpris:trackid": "/bad path"}}, "Seek"),
    ],
)
def test_plan_relative_seek(props: dict[str, Any] | None, expected_member: str) -> None:
    member, signature, body = _plan_relative_seek(props, 10_000_000)
    assert member == expected_member
    if member == "SetPosition":
        assert signature == "ox"
        assert body == ["/com/spotify/track/abc123", 40_000_000]
    else:
        assert (signature, body) == ("x", [10_000_000])


_TRACK = "/org/videolan/vlc/playlist/7"


def _scrub_props(**metadata: Any) -> dict[str, Any]:
    """A 180 s track, 60 s in."""
    return {
        "PlaybackStatus": "Playing",
        "Position": 60_000_000,
        "Metadata": {"mpris:trackid": _TRACK, "mpris:length": 180_000_000, **metadata},
    }


@pytest.mark.parametrize(
    ("seconds", "expected_us"),
    [
        (42.5, 42_500_000),
        (0.0, 0),
        (90.0000004, 90_000_000),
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
    """Rhythmbox and Spotify publish ``mpris:trackid`` typed ``s``."""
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
        # Old Spotify builds.
        _scrub_props(**{"mpris:trackid": "spotify:track:abc123"}),
        _scrub_props(**{"mpris:trackid": "/org/mpris/MediaPlayer2/TrackList/NoTrack"}),
        {**_scrub_props(), "Metadata": {"mpris:length": 180_000_000}},
    ],
)
def test_plan_absolute_seek_falls_back_to_a_relative_seek_without_a_trackid(
    props: dict[str, Any],
) -> None:
    assert _plan_absolute_seek(props, 75.0) == ("Seek", "x", [15_000_000])
    assert _plan_absolute_seek(props, -10.0) == ("Seek", "x", [-60_000_000])
    assert _plan_absolute_seek(props, 500.0) == ("Seek", "x", [120_000_000])


@pytest.mark.parametrize(
    ("props", "seconds"),
    [
        (None, 30.0),
        ({"PlaybackStatus": "Playing"}, 30.0),
        ({**_scrub_props(**{"mpris:trackid": "spotify:x"}), "Position": None}, 30.0),
        (_scrub_props(), float("nan")),
        (_scrub_props(), float("inf")),
        # Old Spotify builds report Position 0 wherever they are.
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
    """``Seek(0)`` trips a check in Chromium."""
    props = _scrub_props(**{"mpris:trackid": "spotify:x"})
    assert _plan_absolute_seek(props, seconds) == _ALREADY_THERE


def test_plan_absolute_seek_with_a_trackid_trusts_a_zero_position() -> None:
    props = {**_scrub_props(), "Position": 0}
    assert _plan_absolute_seek(props, 120.0) == ("SetPosition", "ox", [_TRACK, 120_000_000])


def test_plan_absolute_seek_without_a_length_never_sets_position() -> None:
    """VLC sends -1 for a live stream."""
    props = {**_scrub_props(), "Metadata": {"mpris:trackid": _TRACK, "mpris:length": -1}}
    assert _plan_absolute_seek(props, 75.0) == ("Seek", "x", [15_000_000])


@pytest.mark.asyncio
async def test_send_command_seek_passes_the_value_through_as_set_position() -> None:
    bus = FakeDbusBus()
    bus.set_player_properties("org.mpris.MediaPlayer2.vlc", _scrub_props())
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]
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
    assert "vlc" in backend._position_dirty


@pytest.mark.asyncio
async def test_send_command_seek_without_a_value_is_a_noop() -> None:
    bus = FakeDbusBus()
    bus.set_player_properties("org.mpris.MediaPlayer2.vlc", _scrub_props())
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]

    await backend.send_command("vlc", "seek")
    assert bus.calls == []


@pytest.mark.asyncio
async def test_send_command_seek_that_cannot_be_planned_reports_it() -> None:
    bus = FakeDbusBus()
    bus.set_player_properties("org.mpris.MediaPlayer2.vlc", {"PlaybackStatus": "Playing"})
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]

    with pytest.raises(MprisCommandError) as excinfo:
        await backend.send_command("vlc", "seek", 30.0)
    assert excinfo.value.retryable is False
    assert _seek_calls(bus) == []


@pytest.mark.asyncio
async def test_send_command_seek_to_where_the_player_already_is_is_quiet() -> None:
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.spotify", _scrub_props(**{"mpris:trackid": "spotify:x"})
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["spotify"]
    seen: list[tuple[str, str | None, dict[str, Any]]] = []
    backend.set_diagnostic_listener(lambda kind, row, data: seen.append((kind, row, data)))

    await backend.send_command("spotify", "seek", 60.0)
    assert _seek_calls(bus) == []
    assert seen == [
        ("command", "spotify", {"command": "seek", "value": 60.0, "skipped": "already there"})
    ]


@pytest.mark.asyncio
async def test_send_command_seek_from_a_stuck_zero_position_refuses() -> None:
    """Old Spotify: Position stuck at 0 while really at 1:30, so
    ``Seek(+120 s)`` would land at 3:30."""
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.spotify",
        {**_scrub_props(**{"mpris:trackid": "spotify:track:abc123"}), "Position": 0},
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["spotify"]

    with pytest.raises(MprisCommandError) as excinfo:
        await backend.send_command("spotify", "seek", 120.0)
    assert excinfo.value.retryable is False
    assert _seek_calls(bus) == []


@pytest.mark.asyncio
async def test_send_command_seek_probe_failure_is_retryable() -> None:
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
    backend._owned_names = ["vlc"]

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
    bus = FakeDbusBus()
    bus.player_methods = lambda _dest, _member: False  # ERROR reply
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]

    with pytest.raises(MprisCommandError) as excinfo:
        await backend.send_command("vlc", "seek-forward")
    assert excinfo.value.message == "player rejected the command"


@pytest.mark.asyncio
async def test_send_command_unknown_command_is_a_noop() -> None:
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]

    await backend.send_command("vlc", "stop")
    assert bus.calls == []


@pytest.mark.asyncio
async def test_send_command_unknown_row_raises_for_feedback() -> None:
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]

    with pytest.raises(MprisCommandError) as excinfo:
        await backend.send_command("nonexistent", "next")
    assert excinfo.value.row_id == "nonexistent"
    assert excinfo.value.retryable is True
    assert bus.calls == []


@pytest.mark.asyncio
async def test_send_command_bus_error_raises_and_still_reports_diagnostic() -> None:
    bus = FakeDbusBus()
    bus.player_methods = lambda _dest, _member: False  # ERROR reply
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]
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


@pytest.mark.asyncio
async def test_start_subscribes_to_name_owner_changed() -> None:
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
    assert backend.row_ids() == ["vlc", "spotify"]

    bus.emit_name_owner_changed("org.mpris.MediaPlayer2.vlc", ":1.42", None)
    assert backend.row_ids() == ["spotify"]


@pytest.mark.asyncio
async def test_name_owner_changed_rename_is_remove_then_add() -> None:
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    bus.add_message_handler(backend._on_message)

    backend.list_names = _static_list_names(["org.mpris.MediaPlayer2.vlc"])  # type: ignore[attr-defined]
    await backend.refresh_names()
    backend._owners["vlc"] = ":1.1"
    assert backend.row_ids() == ["vlc"]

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


@pytest.mark.asyncio
async def test_properties_changed_updates_cached_state() -> None:
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]
    # ``start()`` would fill this via GetNameOwner.
    backend._owners = {"vlc": ":1.42"}
    bus.set_owner("org.mpris.MediaPlayer2.vlc", ":1.42")
    bus.add_message_handler(backend._on_message)

    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc", {"PlaybackStatus": "Paused"}
    )
    state = await backend.read_state("vlc")
    assert state is not None
    assert state.playing is False
    assert len(bus.calls) == 2

    bus.emit_properties_changed(
        "org.mpris.MediaPlayer2.vlc",
        PLAYER_INTERFACE,
        {"PlaybackStatus": "Playing"},
    )

    state = await backend.read_state("vlc")
    assert state is not None
    assert state.playing is True
    # Only the ``Position`` re-read: Position never signals.
    new_calls = bus.calls[2:]
    assert [c["member"] for c in new_calls] == ["Get"]
    assert new_calls[0]["body"] == [PLAYER_INTERFACE, "Position"]


@pytest.mark.asyncio
async def test_read_state_extracts_documented_field_subset() -> None:
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc",
        {
            "PlaybackStatus": "Playing",
            "Metadata": {"xesam:title": "Now Playing", "xesam:artist": ["Bangles"]},
            "DesktopEntry": "vlc.desktop",
            "CanGoNext": True,
            "CanGoPrevious": False,
            "LoopStatus": "Track",
            "Rate": 1.5,
            "Volume": 0.42,
        },
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]

    state = await backend.read_state("vlc")
    assert state is not None
    assert state.desktop_entry == "vlc.desktop"
    assert state.can_go_next is True
    assert state.can_go_previous is False
    assert state.rate == 1.5
    assert state.volume == 42


@pytest.mark.parametrize("can_seek", [True, False])
@pytest.mark.asyncio
async def test_read_state_reads_can_seek(can_seek: bool) -> None:
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc",
        {"PlaybackStatus": "Playing", "CanSeek": can_seek},
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]

    state = await backend.read_state("vlc")
    assert state is not None
    assert state.can_seek is can_seek


@pytest.mark.asyncio
async def test_read_state_can_seek_none_when_unreported() -> None:
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc", {"PlaybackStatus": "Playing"}
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]

    state = await backend.read_state("vlc")
    assert state is not None
    assert state.can_seek is None


@pytest.mark.asyncio
async def test_properties_changed_updates_can_seek() -> None:
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]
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


CONTROL_FLAGS = [
    ("CanControl", "can_control"),
    ("CanPlay", "can_play"),
    ("CanPause", "can_pause"),
]


@pytest.mark.parametrize("value", [True, False])
@pytest.mark.parametrize(("prop", "field"), CONTROL_FLAGS)
@pytest.mark.asyncio
async def test_read_state_reads_control_flags(prop: str, field: str, value: bool) -> None:
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc", {"PlaybackStatus": "Playing", prop: value}
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]

    state = await backend.read_state("vlc")
    assert state is not None
    assert getattr(state, field) is value


@pytest.mark.parametrize(("prop", "field"), CONTROL_FLAGS)
@pytest.mark.asyncio
async def test_read_state_control_flags_none_when_unreported_or_malformed(
    prop: str, field: str
) -> None:
    for properties in ({"PlaybackStatus": "Playing"}, {"PlaybackStatus": "Playing", prop: "yes"}):
        bus = FakeDbusBus()
        bus.set_player_properties("org.mpris.MediaPlayer2.vlc", properties)
        backend = DbusMprisBackend()
        backend._bus = bus
        backend._owned_names = ["vlc"]

        state = await backend.read_state("vlc")
        assert state is not None
        assert getattr(state, field) is None


@pytest.mark.parametrize(("prop", "field"), CONTROL_FLAGS)
@pytest.mark.asyncio
async def test_properties_changed_updates_control_flags(prop: str, field: str) -> None:
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]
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
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.vlc", {"PlaybackStatus": "Playing"}
    )
    bus.set_root_properties(
        "org.mpris.MediaPlayer2.vlc", {"Identity": "VLC media player"}
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]

    state = await backend.read_state("vlc")
    assert state is not None
    assert state.app_name == "VLC media player"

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
    bus = FakeDbusBus()
    bus.set_player_properties(
        "org.mpris.MediaPlayer2.mpv", {"PlaybackStatus": "Playing"}
    )
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["mpv"]

    state = await backend.read_state("mpv")
    assert state is not None
    assert state.app_name is None


@pytest.mark.asyncio
async def test_properties_changed_unwraps_variant_values() -> None:
    """``Metadata`` is itself a Variant wrapping a nested ``a{sv}``, and a raw
    ``Variant`` is unhashable."""
    from dbus_fast.signature import Variant

    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]
    backend._owners = {"vlc": ":1.42"}
    bus.set_owner("org.mpris.MediaPlayer2.vlc", ":1.42")
    bus.add_message_handler(backend._on_message)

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

    # ``read_state`` would replace this never-read entry with a full GetAll.
    state = backend._states.get("vlc")
    assert state is not None
    assert state.playing is True
    assert state.title == "Two In The Bush"
    assert state.artist == "Outback"
    assert state.can_go_next is True


@pytest.mark.asyncio
async def test_read_state_sets_art_token_from_mpris_arturl_file() -> None:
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
    backend._owned_names = ["vlc"]

    state = await backend.read_state("vlc")
    assert state is not None
    assert state.art_token == _art_token(
        "file:///home/u/.cache/vlc/art/one.jpg"
    )
    assert backend.art_url("vlc") == "file:///home/u/.cache/vlc/art/one.jpg"


@pytest.mark.asyncio
async def test_read_state_handles_http_and_data_arturl_shapes() -> None:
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
    backend._owned_names = ["spotify", "firefox", "mpv", "legacy"]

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
    assert mpv.art_token is None
    assert backend.art_url("mpv") is None

    legacy = await backend.read_state("legacy")
    assert legacy is not None
    assert legacy.art_token is None
    assert backend.art_url("legacy") is None


@pytest.mark.asyncio
async def test_properties_changed_updates_art_token_on_track_change() -> None:
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]
    backend._owners = {"vlc": ":1.42"}
    bus.set_owner("org.mpris.MediaPlayer2.vlc", ":1.42")
    bus.add_message_handler(backend._on_message)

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
    bus = FakeDbusBus()
    backend = DbusMprisBackend()
    backend._bus = bus
    backend._owned_names = ["vlc"]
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

    bus.emit_name_owner_changed("org.mpris.MediaPlayer2.vlc", ":1.1", None)
    assert backend.art_url("vlc") is None


def test_fake_backend_art_url_is_none_when_unset() -> None:
    backend = FakeMprisBackend({})
    assert backend.art_url("anything") is None


@pytest.mark.asyncio
async def test_start_installs_match_rules() -> None:
    """The bus daemon only delivers signals that match a rule."""
    bus = FakeDbusBus()

    def factory(_bt: Any) -> FakeDbusBus:
        return bus

    backend = DbusMprisBackend(bus_factory=factory)
    await backend.start()

    try:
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


@pytest.mark.asyncio
async def test_connect_mpris_backend_returns_none_when_no_deck_has_nowplaying() -> None:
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


def _store_with_decks(spec: list[tuple[str, list[dict[str, Any]]]]) -> Any:
    """A duck-typed :class:`DeckStore`: the factory only reads
    ``deck.widgets[*].kind``."""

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


@pytest.mark.asyncio
async def test_read_state_takes_desktop_entry_from_the_root_interface() -> None:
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
    assert "rhythmbox" not in backend._position_dirty


@pytest.mark.asyncio
async def test_send_command_skip_queues_a_position_reread() -> None:
    """Not every player sends ``Seeked`` after a skip."""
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
