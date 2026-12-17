"""Track position for MPRIS rows (issue #226).

Each now-playing row carries ``position`` / ``duration`` / ``rate`` so the
client can draw a progress line and extrapolate it between frames. The
rules under test come straight from the issue and from
``docs/research/mpris-capabilities.md``:

* ``Position`` and ``mpris:length`` are microseconds; the wire is seconds.
* ``mpris:length`` may be typed ``x`` or ``t`` (Spotify). A length that is
  missing (mpv), ``<= 0`` (VLC's -1, Rhythmbox's 0 for streams) or a
  live-stream sentinel (Chromium's int64 max) means "unknown".
* ``Rate`` is filled in, but a non-positive one (Firefox reports 0 while
  paused) never reaches the wire or drives extrapolation.
* ``Position`` never emits ``PropertiesChanged``, so the backend re-reads
  it on every playback / metadata / rate change, resyncs from ``Seeked``,
  and polls it every few seconds while a row is playing.
* Whatever the cache holds, a frame leaves the daemon with the position
  extrapolated to the moment it is sent.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from conftest import make_test_server, requires_dbus  # noqa: E402
from deckd.diagnostics import build_mpris_players_snapshot  # noqa: E402
from deckd.media import MediaState, position_at  # noqa: E402
from deckd.mpris import (  # noqa: E402
    POSITION_RESYNC_SECONDS,
    DbusMprisBackend,
    FakeMprisBackend,
    PLAYER_INTERFACE,
    _apply_properties_changed,
    _properties_to_state,
)
from test_mpris_dbus import FakeDbusBus  # noqa: E402

BUS = "org.mpris.MediaPlayer2.vlc"
INT64_MAX = 2**63 - 1


class FakeClock:
    """A hand-cranked monotonic clock for the backend's sampling stamps."""

    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


# ---------------------------------------------------------------------------
# Pure mapping: GetAll properties -> MediaState
# ---------------------------------------------------------------------------


def _variant(signature: str, value: Any) -> Any:
    from dbus_fast.signature import Variant

    return Variant(signature, value)


def test_position_and_length_map_from_microseconds_to_seconds() -> None:
    state, _ = _properties_to_state(
        {
            "PlaybackStatus": "Playing",
            "Position": 83_500_000,
            "Metadata": {"mpris:length": 245_000_000},
            "Rate": 1.0,
        },
        now=50.0,
    )
    assert state.position == 83.5
    assert state.duration == 245.0
    assert state.rate == 1.0
    # The sample is stamped so a later send can extrapolate from it.
    assert state.position_sampled_at == 50.0


@requires_dbus
@pytest.mark.parametrize("signature", ["x", "t"])
async def test_length_is_accepted_typed_x_or_t(signature: str) -> None:
    """Spotify may publish ``mpris:length`` as ``t`` (uint64) rather
    than the spec's ``x``; both reach the same duration once unwrapped
    off the real bus shape."""
    bus = FakeDbusBus()
    bus.set_player_properties(
        BUS,
        {
            "PlaybackStatus": _variant("s", "Paused"),
            "Position": _variant("x", 12_000_000),
            "Metadata": _variant(
                "a{sv}", {"mpris:length": _variant(signature, 200_000_000)}
            ),
        },
    )
    backend = DbusMprisBackend(clock=FakeClock())
    backend._bus = bus
    backend._owned_names = ["vlc"]

    state = await backend.read_state("vlc")
    assert state is not None
    assert state.duration == 200.0
    assert state.position == 12.0


@pytest.mark.parametrize(
    "metadata",
    [
        pytest.param({}, id="missing (mpv)"),
        pytest.param({"mpris:length": -1}, id="negative (VLC live)"),
        pytest.param({"mpris:length": 0}, id="zero (Rhythmbox stream)"),
        pytest.param({"mpris:length": INT64_MAX}, id="int64 max (Chromium live)"),
        pytest.param({"mpris:length": True}, id="bool is not a length"),
        pytest.param({"mpris:length": "245000000"}, id="string"),
    ],
)
def test_unknown_length_maps_to_no_duration(metadata: dict[str, Any]) -> None:
    state, _ = _properties_to_state({"Metadata": metadata, "Position": 0}, now=0.0)
    assert state.duration is None


@pytest.mark.parametrize(
    "rate", [pytest.param(0, id="Firefox paused"), -1.0, "1.0", None]
)
def test_non_positive_or_bogus_rate_is_unknown(rate: Any) -> None:
    props: dict[str, Any] = {"PlaybackStatus": "Paused"}
    if rate is not None:
        props["Rate"] = rate
    state, _ = _properties_to_state(props, now=0.0)
    assert state.rate is None


@pytest.mark.parametrize("position", [-5_000_000, "12", True, None])
def test_bad_position_is_unknown(position: Any) -> None:
    props: dict[str, Any] = {"PlaybackStatus": "Playing"}
    if position is not None:
        props["Position"] = position
    state, _ = _properties_to_state(props, now=0.0)
    assert state.position is None
    assert state.position_sampled_at is None


# ---------------------------------------------------------------------------
# Pure mapping: PropertiesChanged merges
# ---------------------------------------------------------------------------


def _playing(**overrides: Any) -> MediaState:
    base = MediaState(
        available=True,
        playing=True,
        position=10.0,
        position_sampled_at=100.0,
        duration=200.0,
        rate=1.0,
    )
    return MediaState(**{**base.__dict__, **overrides})


def test_track_change_replaces_duration_including_with_unknown() -> None:
    previous = _playing()
    with_length = _apply_properties_changed(
        previous, {"Metadata": {"mpris:length": 90_000_000}}, now=101.0
    )
    assert with_length.duration == 90.0
    # The next track omits the key (a live stream on mpv): the old
    # track's length must not survive it.
    without = _apply_properties_changed(with_length, {"Metadata": {}}, now=102.0)
    assert without.duration is None


def test_rate_zero_keeps_the_previous_rate() -> None:
    """Firefox reports ``Rate = 0`` while paused, which the spec forbids.
    It must never land on the wire (the model requires ``rate > 0``) or
    stop the extrapolation on resume; ``PlaybackStatus`` is the paused
    signal."""
    previous = _playing(rate=1.25)
    paused = _apply_properties_changed(
        previous, {"PlaybackStatus": "Paused", "Rate": 0.0}, now=101.0
    )
    assert paused.playing is False
    assert paused.rate == 1.25
    faster = _apply_properties_changed(paused, {"Rate": 2.0}, now=102.0)
    assert faster.rate == 2.0


def test_playback_transition_reanchors_the_position() -> None:
    """Pausing freezes the line where it is *now*, not where the last
    sample was taken — so the cache stays honest even before the
    Position re-read lands."""
    previous = _playing(position=10.0, position_sampled_at=100.0, rate=2.0)
    paused = _apply_properties_changed(previous, {"PlaybackStatus": "Paused"}, now=103.0)
    assert paused.position == 16.0
    assert paused.position_sampled_at == 103.0
    # Resuming starts extrapolating from the frozen point, not from the
    # moment of the old sample.
    resumed = _apply_properties_changed(paused, {"PlaybackStatus": "Playing"}, now=110.0)
    assert resumed.position == 16.0
    assert resumed.position_sampled_at == 110.0


# ---------------------------------------------------------------------------
# position_at: the send-time extrapolation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("state", "now", "expected"),
    [
        pytest.param(_playing(), 103.0, 13.0, id="playing advances"),
        pytest.param(_playing(rate=1.5), 104.0, 16.0, id="scaled by rate"),
        pytest.param(_playing(rate=None), 102.0, 12.0, id="unknown rate is 1x"),
        pytest.param(_playing(playing=False), 150.0, 10.0, id="paused is frozen"),
        pytest.param(_playing(duration=12.0), 150.0, 12.0, id="clamped to duration"),
        pytest.param(_playing(duration=None), 110.0, 20.0, id="no duration, no clamp"),
        pytest.param(_playing(position=None), 110.0, None, id="unknown position"),
        pytest.param(
            _playing(position_sampled_at=None), 150.0, 10.0, id="unstamped (VLC widget)"
        ),
        pytest.param(_playing(), 99.0, 10.0, id="never runs backwards"),
    ],
)
def test_position_at(state: MediaState, now: float, expected: float | None) -> None:
    assert position_at(state, now) == expected


# ---------------------------------------------------------------------------
# Backend: when Position is re-read
# ---------------------------------------------------------------------------


def _position_gets(bus: FakeDbusBus) -> list[dict[str, Any]]:
    return [
        c
        for c in bus.calls
        if c["member"] == "Get" and c["body"] == [PLAYER_INTERFACE, "Position"]
    ]


async def _backend_with_row(
    props: dict[str, Any], clock: FakeClock
) -> tuple[DbusMprisBackend, FakeDbusBus]:
    bus = FakeDbusBus()
    bus.set_player_properties(BUS, props)
    bus.set_owner(BUS, ":1.42")
    backend = DbusMprisBackend(clock=clock)
    backend._bus = bus
    backend._owned_names = ["vlc"]
    backend._owners = {"vlc": ":1.42"}
    bus.add_message_handler(backend._on_message)
    # Populate the cache with the first GetAll.
    assert await backend.read_state("vlc") is not None
    return backend, bus


PLAYING = {
    "PlaybackStatus": "Playing",
    "Position": 30_000_000,
    "Metadata": {"mpris:length": 200_000_000},
    "Rate": 1.0,
}


@requires_dbus
async def test_seeked_resyncs_from_its_microsecond_payload_without_a_call() -> None:
    """``Seeked`` means "resync now" (browsers fire it on play/pause and
    rate changes too). Its payload is microsecond-accurate where Firefox
    and Rhythmbox truncate ``Position`` to whole seconds, so it is used
    as-is rather than replaced by a coarser re-read."""
    clock = FakeClock()
    backend, bus = await _backend_with_row(PLAYING, clock)
    calls_before = len(bus.calls)

    clock.advance(2.0)
    bus.emit_seeked(BUS, [95_250_000])
    state = await backend.read_state("vlc")

    assert state is not None
    assert state.position == 95.25
    assert state.position_sampled_at == clock.now
    assert len(bus.calls) == calls_before


@requires_dbus
async def test_seeked_without_a_usable_payload_triggers_a_position_reread() -> None:
    clock = FakeClock()
    backend, bus = await _backend_with_row(PLAYING, clock)
    bus.set_player_properties(BUS, {**PLAYING, "Position": 61_000_000})

    clock.advance(1.0)
    bus.emit_seeked(BUS, [])
    state = await backend.read_state("vlc")

    assert len(_position_gets(bus)) == 1
    assert state is not None
    assert state.position == 61.0
    assert state.position_sampled_at == clock.now


@requires_dbus
@pytest.mark.parametrize(
    "changed",
    [
        pytest.param({"PlaybackStatus": "Paused"}, id="playback"),
        pytest.param({"Metadata": {"mpris:length": 90_000_000}}, id="metadata"),
        pytest.param({"Rate": 1.5}, id="rate"),
    ],
)
async def test_playback_metadata_and_rate_changes_trigger_a_position_reread(
    changed: dict[str, Any],
) -> None:
    clock = FakeClock()
    backend, bus = await _backend_with_row(PLAYING, clock)
    bus.set_player_properties(BUS, {**PLAYING, "Position": 4_000_000})

    clock.advance(0.5)
    bus.emit_properties_changed(BUS, PLAYER_INTERFACE, changed)
    state = await backend.read_state("vlc")

    assert len(_position_gets(bus)) == 1
    assert state is not None
    assert state.position == 4.0
    # One re-read per change, not one per read.
    await backend.read_state("vlc")
    assert len(_position_gets(bus)) == 1


@requires_dbus
async def test_unrelated_property_change_does_not_reread() -> None:
    clock = FakeClock()
    backend, bus = await _backend_with_row(PLAYING, clock)
    bus.emit_properties_changed(BUS, PLAYER_INTERFACE, {"CanGoNext": False})
    await backend.read_state("vlc")
    assert _position_gets(bus) == []


@requires_dbus
async def test_playing_row_resyncs_on_a_slow_poll() -> None:
    """Spotify's ``Seeked`` is unconfirmed, so a playing row's position
    is re-read every ``POSITION_RESYNC_SECONDS`` — piggy-backing on the
    media pump's 1 Hz ``read_state`` — and not more often."""
    clock = FakeClock()
    backend, bus = await _backend_with_row(PLAYING, clock)

    clock.advance(POSITION_RESYNC_SECONDS - 0.5)
    await backend.read_state("vlc")
    assert _position_gets(bus) == []

    bus.set_player_properties(BUS, {**PLAYING, "Position": 36_000_000})
    clock.advance(0.5)
    state = await backend.read_state("vlc")
    assert len(_position_gets(bus)) == 1
    assert state is not None and state.position == 36.0

    clock.advance(1.0)
    await backend.read_state("vlc")
    assert len(_position_gets(bus)) == 1


@requires_dbus
async def test_paused_row_is_never_polled() -> None:
    clock = FakeClock()
    backend, bus = await _backend_with_row({**PLAYING, "PlaybackStatus": "Paused"}, clock)
    for _ in range(5):
        clock.advance(POSITION_RESYNC_SECONDS * 4)
        await backend.read_state("vlc")
    assert _position_gets(bus) == []


@requires_dbus
async def test_failed_reread_clears_the_position_and_backs_off() -> None:
    """A player that errors on ``Get(Position)`` (Rhythmbox with nothing
    loaded) leaves the position unknown rather than stale, and isn't
    hammered every pump tick."""
    clock = FakeClock()
    backend, bus = await _backend_with_row(PLAYING, clock)
    bus.set_player_properties(
        BUS, {k: v for k, v in PLAYING.items() if k != "Position"}
    )

    clock.advance(POSITION_RESYNC_SECONDS)
    state = await backend.read_state("vlc")
    assert len(_position_gets(bus)) == 1
    assert state is not None
    assert state.position is None
    assert state.position_sampled_at is None

    clock.advance(1.0)
    await backend.read_state("vlc")
    assert len(_position_gets(bus)) == 1


@requires_dbus
async def test_a_seek_command_marks_the_position_for_reread() -> None:
    """Not every player signals ``Seeked`` after a ±10 s jump, so the
    command itself queues a resync for the next read."""
    clock = FakeClock()
    backend, bus = await _backend_with_row(PLAYING, clock)
    await backend.send_command("vlc", "seek-forward")
    bus.set_player_properties(BUS, {**PLAYING, "Position": 40_000_000})
    state = await backend.read_state("vlc")
    assert len(_position_gets(bus)) == 1
    assert state is not None and state.position == 40.0


@requires_dbus
async def test_stop_forgets_resync_bookkeeping() -> None:
    clock = FakeClock()
    backend, bus = await _backend_with_row(PLAYING, clock)
    bus.emit_seeked(BUS, [])
    await backend.stop()
    assert backend._position_dirty == set()
    assert backend._position_checked_at == {}


@requires_dbus
async def test_start_subscribes_to_seeked() -> None:
    bus = FakeDbusBus()
    backend = DbusMprisBackend(bus_factory=lambda _bt: bus)
    await backend.start()
    try:
        rules = [
            c["body"][0]
            for c in bus.calls
            if c["member"] == "AddMatch"
        ]
        assert any(
            "member='Seeked'" in rule and PLAYER_INTERFACE in rule for rule in rules
        )
    finally:
        await backend.stop()


# ---------------------------------------------------------------------------
# Backend: the Position re-read is a round trip, and the bus keeps moving
# ---------------------------------------------------------------------------


class _InterleavingBus(FakeDbusBus):
    """A bus whose ``Get(Position)`` reply lands after ``before_reply``
    has run — the signals a single-loop player (Firefox, Chromium) sends
    while it handles a track change ahead of answering the Get. With
    ``hang`` set, the reply never comes at all (a frozen player that still
    owns its bus name)."""

    def __init__(self) -> None:
        super().__init__()
        self.before_reply: Any = None
        self.hang = False

    async def call(self, message: Any) -> Any:
        is_position_get = message.member == "Get" and list(message.body or []) == [
            PLAYER_INTERFACE,
            "Position",
        ]
        if is_position_get and self.hang:
            self.calls.append({"member": "Get", "body": list(message.body)})
            await asyncio.Event().wait()
        if is_position_get and self.before_reply is not None:
            hook, self.before_reply = self.before_reply, None
            hook()
        return await super().call(message)


async def _interleaving_backend(
    clock: FakeClock,
) -> tuple[DbusMprisBackend, _InterleavingBus]:
    bus = _InterleavingBus()
    bus.set_player_properties(
        BUS, {**PLAYING, "Metadata": {"xesam:title": "Old", "mpris:length": 200_000_000}}
    )
    bus.set_owner(BUS, ":1.42")
    backend = DbusMprisBackend(clock=clock)
    backend._bus = bus
    backend._owned_names = ["vlc"]
    backend._owners = {"vlc": ":1.42"}
    bus.add_message_handler(backend._on_message)
    assert await backend.read_state("vlc") is not None
    return backend, bus


@requires_dbus
async def test_a_track_change_during_the_position_read_survives() -> None:
    """The cache is re-read after the ``Get(Position)`` round trip: a
    ``PropertiesChanged(Metadata)`` that arrives while the read is in
    flight keeps its new title and length; only the position is merged
    in."""
    clock = FakeClock()
    backend, bus = await _interleaving_backend(clock)
    bus.set_player_properties(BUS, {**PLAYING, "Position": 2_000_000})
    bus.before_reply = lambda: bus.emit_properties_changed(
        BUS,
        PLAYER_INTERFACE,
        {"Metadata": {"xesam:title": "New", "mpris:length": 90_000_000}},
    )

    clock.advance(POSITION_RESYNC_SECONDS)
    state = await backend.read_state("vlc")

    assert state is not None
    assert state.title == "New"
    assert state.duration == 90.0
    assert state.position == 2.0
    assert backend._states["vlc"] == state


@requires_dbus
async def test_a_player_that_leaves_during_the_position_read_stays_gone() -> None:
    """A ``NameOwnerChanged`` removal that lands mid-read must not be
    undone by the read's write-back — otherwise a player restarting under
    the same well-known name would hit a stale cache instead of a fresh
    ``GetAll``."""
    clock = FakeClock()
    backend, bus = await _interleaving_backend(clock)
    bus.before_reply = lambda: bus.emit_name_owner_changed(BUS, ":1.42", None)

    clock.advance(POSITION_RESYNC_SECONDS)
    state = await backend.read_state("vlc")

    assert state is None
    assert "vlc" not in backend._states
    assert "vlc" not in backend._position_checked_at


@requires_dbus
async def test_a_player_handed_off_during_the_position_read_keeps_a_clean_cache() -> None:
    """A handoff (same name, new owner) mid-read drops the old owner's
    cache; the old owner's position must not be written back over it."""
    clock = FakeClock()
    backend, bus = await _interleaving_backend(clock)
    bus.before_reply = lambda: bus.emit_name_owner_changed(BUS, ":1.42", ":1.77")

    clock.advance(POSITION_RESYNC_SECONDS)
    assert await backend.read_state("vlc") is None
    assert "vlc" not in backend._states
    assert backend._owners["vlc"] == ":1.77"


@requires_dbus
async def test_a_frozen_player_does_not_stall_read_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``MessageBus.call`` has no timeout and dbus-broker enforces none,
    so a player that owns its name but never answers would block the media
    pump — and every other row with it. The read is bounded; a timeout is
    a failed read (position unknown, back off until the next poll)."""
    import deckd.mpris as mpris

    monkeypatch.setattr(mpris, "POSITION_READ_TIMEOUT_SECONDS", 0.05)
    clock = FakeClock()
    backend, bus = await _interleaving_backend(clock)
    bus.hang = True

    clock.advance(POSITION_RESYNC_SECONDS)
    state = await asyncio.wait_for(backend.read_state("vlc"), timeout=2.0)

    assert state is not None
    assert state.title == "Old"
    assert state.position is None
    assert state.position_sampled_at is None
    clock.advance(1.0)
    await asyncio.wait_for(backend.read_state("vlc"), timeout=2.0)
    assert len(_position_gets(bus)) == 1


# ---------------------------------------------------------------------------
# Server: the wire frame
# ---------------------------------------------------------------------------


def test_media_message_extrapolates_position_and_hides_the_stamp(
    tmp_path: Path,
) -> None:
    import time

    (tmp_path / "default.yaml").write_text("match: [default]\nwidgets: []\n")
    server, *_ = make_test_server(decks_dir=tmp_path)
    state = MediaState(
        available=True,
        playing=True,
        position=30.0,
        position_sampled_at=time.monotonic() - 4.0,
        duration=200.0,
        rate=1.0,
    )
    msg = server._media_message("mpris.vlc", state, [])
    dumped = msg.model_dump()
    assert "position_sampled_at" not in dumped
    assert dumped["position"] == pytest.approx(34.0, abs=0.5)
    assert dumped["duration"] == 200.0
    assert dumped["rate"] == 1.0


async def test_players_diagnostic_reports_position_fields() -> None:
    backend = FakeMprisBackend(
        {
            "vlc": MediaState(
                available=True, playing=False, position=12.0, duration=60.0, rate=1.0
            )
        }
    )
    body = await build_mpris_players_snapshot(backend)
    (player,) = body["players"]
    assert player["position"] == 12.0
    assert player["duration"] == 60.0
    assert player["rate"] == 1.0


@requires_dbus
async def test_seek_preserves_progress_when_same_track_temporarily_omits_length():
    clock = FakeClock()
    identity = {
        "mpris:trackid": "/track/one",
        "xesam:title": "Sample",
        "xesam:url": "https://example.invalid/sample",
    }
    full = {**PLAYING, "Metadata": {**identity, "mpris:length": 200_000_000}}
    backend, bus = await _backend_with_row(full, clock)

    clock.advance(1)
    bus.emit_seeked(BUS, [80_000_000])
    incomplete = {**PLAYING, "Metadata": identity, "Position": 0}
    bus.set_player_properties(BUS, incomplete)
    bus.emit_properties_changed(BUS, PLAYER_INTERFACE, {"Metadata": identity})

    state = await backend.read_state("vlc")
    assert state is not None
    assert state.duration == 200
    assert state.position == 80
    clock.advance(POSITION_RESYNC_SECONDS)
    state = await backend.read_state("vlc")
    assert state is not None and state.position == 80
    assert position_at(state, clock.now) == 85

    await backend.send_command("vlc", "seek-forward")
    assert bus.calls[-1]["member"] == "SetPosition"
    assert bus.calls[-1]["body"] == ["/track/one", 95_000_000]

    other = {**identity, "xesam:url": "https://example.invalid/different"}
    bus.set_player_properties(BUS, {**incomplete, "Metadata": other})
    bus.emit_properties_changed(BUS, PLAYER_INTERFACE, {"Metadata": other})
    state = await backend.read_state("vlc")
    assert state is not None and state.duration is None and state.position == 0


@requires_dbus
async def test_track_without_initial_length_is_not_given_a_duration():
    clock = FakeClock()
    metadata = {
        "mpris:trackid": "/track/live",
        "xesam:title": "Live sample",
        "xesam:url": "https://example.invalid/live",
    }
    props = {**PLAYING, "Metadata": metadata, "Position": 0}
    backend, bus = await _backend_with_row(props, clock)
    bus.emit_properties_changed(BUS, PLAYER_INTERFACE, {"Metadata": metadata})
    state = await backend.read_state("vlc")
    assert state is not None and state.duration is None and state.position == 0


@requires_dbus
async def test_reported_length_restores_normal_zero_position_reads():
    clock = FakeClock()
    metadata = {
        "mpris:trackid": "/track/one",
        "xesam:title": "Sample",
        "xesam:url": "https://example.invalid/sample",
    }
    full_metadata = {**metadata, "mpris:length": 200_000_000}
    props = {**PLAYING, "Metadata": full_metadata}
    backend, bus = await _backend_with_row(props, clock)
    bus.emit_seeked(BUS, [80_000_000])
    bus.set_player_properties(BUS, {**props, "Metadata": metadata, "Position": 0})
    bus.emit_properties_changed(BUS, PLAYER_INTERFACE, {"Metadata": metadata})
    carried = await backend.read_state("vlc")
    assert carried is not None and carried.position == 80

    bus.set_player_properties(BUS, {**props, "Position": 0})
    bus.emit_properties_changed(BUS, PLAYER_INTERFACE, {"Metadata": full_metadata})
    state = await backend.read_state("vlc")
    assert state is not None and state.duration == 200 and state.position == 0
