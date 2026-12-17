"""A track's length survives a seek that makes the player forget it (#243).

Reproduced on the live session bus, Firefox + YouTube (2026-12-16). After
any seek (``SetPosition``, ``Seek``, or YouTube's own progress bar):

1. Firefox emits ``Seeked(x)`` with the *correct* µs position;
2. ~30 ms later it emits ``PropertiesChanged`` ``Metadata`` for the *same*
   track (same ``mpris:trackid``, ``xesam:title`` and ``xesam:url``) with
   ``mpris:length`` removed;
3. from then on ``Get(Position)`` answers 0, while ``PlaybackStatus`` stays
   ``Playing`` and ``Rate`` stays 1;
4. a pause / play brings the length and the position back.

Firefox's ``mpris:trackid`` is the constant ``/org/mpris/MediaPlayer2/firefox``
for every track, so "same track" means trackid *and* title *and* url.

The rule under test is generic (no Firefox special case): for the same
track, a ``Metadata`` update without a usable length keeps the last known
one, and while it is carried a ``Position`` of 0 is "unknown" — the last
good anchor keeps extrapolating. A different track, or a real length, ends
it. A live stream (never had a length) stays live.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from conftest import requires_dbus  # noqa: E402
from deckd.media import position_at  # noqa: E402
from deckd.mpris import (  # noqa: E402
    POSITION_RESYNC_SECONDS,
    PLAYER_INTERFACE,
    DbusMprisBackend,
    _TrackLength,
)
from test_mpris_dbus import FakeDbusBus  # noqa: E402
from test_mpris_position import FakeClock  # noqa: E402

ROW = "firefox.instance_1_23"
BUS = f"org.mpris.MediaPlayer2.{ROW}"
FIREFOX_TRACKID = "/org/mpris/MediaPlayer2/firefox"

TRACK = {
    "mpris:trackid": FIREFOX_TRACKID,
    "xesam:title": "A long video",
    "xesam:url": "https://www.youtube.com/watch?v=abc123",
    "mpris:length": 3_600_000_000,
}
TRACK_WITHOUT_LENGTH = {k: v for k, v in TRACK.items() if k != "mpris:length"}

PLAYING = {
    "PlaybackStatus": "Playing",
    "Position": 2_600_000_000,
    "Metadata": TRACK,
    "Rate": 1.0,
    "CanSeek": True,
}

# The ``Seeked`` payload Firefox sent in the live reproduction.
SEEKED_US = 2_639_000_115
SEEKED_S = SEEKED_US / 1_000_000


def _position_gets(bus: FakeDbusBus) -> list[dict[str, Any]]:
    return [
        c
        for c in bus.calls
        if c["member"] == "Get" and c["body"] == [PLAYER_INTERFACE, "Position"]
    ]


def _seek_calls(bus: FakeDbusBus) -> list[dict[str, Any]]:
    return [c for c in bus.calls if c["member"] in {"Seek", "SetPosition"}]


async def _backend(
    props: dict[str, Any], clock: FakeClock
) -> tuple[DbusMprisBackend, FakeDbusBus]:
    bus = FakeDbusBus()
    bus.set_player_properties(BUS, props)
    bus.set_owner(BUS, ":1.42")
    backend = DbusMprisBackend(clock=clock)
    backend._bus = bus
    backend._owned_names = [ROW]
    backend._owners = {ROW: ":1.42"}
    bus.add_message_handler(backend._on_message)
    assert await backend.read_state(ROW) is not None
    return backend, bus


async def _replay_firefox_seek(
    backend: DbusMprisBackend, bus: FakeDbusBus, clock: FakeClock
) -> None:
    """Steps 1-3 of the live reproduction: ``Seeked`` with the right µs,
    then ``Metadata`` for the same track without ``mpris:length``, after
    which ``Position`` reads 0."""
    clock.advance(1.0)
    bus.emit_seeked(BUS, [SEEKED_US])
    clock.advance(0.03)
    bus.set_player_properties(
        BUS, {**PLAYING, "Position": 0, "Metadata": TRACK_WITHOUT_LENGTH}
    )
    bus.emit_properties_changed(
        BUS, PLAYER_INTERFACE, {"Metadata": TRACK_WITHOUT_LENGTH}
    )


@requires_dbus
async def test_firefox_seek_sequence_keeps_the_length_and_follows_seeked() -> None:
    clock = FakeClock()
    backend, bus = await _backend(PLAYING, clock)
    await _replay_firefox_seek(backend, bus, clock)
    seeked_at = clock.now - 0.03

    # The Metadata change queues a Position re-read, which answers 0.
    state = await backend.read_state(ROW)
    assert len(_position_gets(bus)) == 1
    assert state is not None
    assert state.duration == 3600.0
    assert position_at(state, clock.now) == pytest.approx(SEEKED_S + 0.03)

    # The ~5 s resync reads 0 again: still unknown, not a jump to 0.
    clock.advance(POSITION_RESYNC_SECONDS)
    state = await backend.read_state(ROW)
    assert len(_position_gets(bus)) == 2
    assert state is not None
    assert state.duration == 3600.0
    assert position_at(state, clock.now) == pytest.approx(
        SEEKED_S + (clock.now - seeked_at)
    )


@requires_dbus
async def test_a_play_pause_reread_of_zero_keeps_the_anchor_frozen() -> None:
    """Pausing while the length is carried freezes the playhead where it
    is; the re-read the pause queues answers 0 and is ignored."""
    clock = FakeClock()
    backend, bus = await _backend(PLAYING, clock)
    await _replay_firefox_seek(backend, bus, clock)
    await backend.read_state(ROW)

    clock.advance(2.0)
    bus.set_player_properties(
        BUS,
        {**PLAYING, "PlaybackStatus": "Paused", "Position": 0, "Metadata": TRACK_WITHOUT_LENGTH},
    )
    bus.emit_properties_changed(BUS, PLAYER_INTERFACE, {"PlaybackStatus": "Paused"})
    state = await backend.read_state(ROW)
    assert state is not None and state.playing is False
    assert state.duration == 3600.0
    frozen = position_at(state, clock.now)
    assert frozen == pytest.approx(SEEKED_S + 2.03)
    clock.advance(10.0)
    assert position_at(state, clock.now) == pytest.approx(frozen)


@requires_dbus
@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"xesam:title": "The next video"}, id="title"),
        pytest.param({"xesam:url": "https://www.youtube.com/watch?v=xyz789"}, id="url"),
        pytest.param({"mpris:trackid": "/org/mpris/MediaPlayer2/other"}, id="trackid"),
    ],
)
async def test_a_different_track_clears_the_carried_length(change: dict[str, Any]) -> None:
    clock = FakeClock()
    backend, bus = await _backend(PLAYING, clock)
    await _replay_firefox_seek(backend, bus, clock)
    await backend.read_state(ROW)

    next_track = {**TRACK_WITHOUT_LENGTH, **change}
    clock.advance(1.0)
    bus.set_player_properties(BUS, {**PLAYING, "Position": 0, "Metadata": next_track})
    bus.emit_properties_changed(BUS, PLAYER_INTERFACE, {"Metadata": next_track})
    state = await backend.read_state(ROW)
    assert state is not None
    assert state.duration is None
    # A fresh track: its Position 0 is the real start, not "unknown".
    assert state.position == 0.0
    assert state.position_sampled_at == clock.now


@requires_dbus
async def test_a_live_stream_that_never_had_a_length_stays_live() -> None:
    clock = FakeClock()
    live = {**PLAYING, "Position": 0, "Metadata": TRACK_WITHOUT_LENGTH}
    backend, bus = await _backend(live, clock)

    clock.advance(1.0)
    bus.emit_properties_changed(BUS, PLAYER_INTERFACE, {"Metadata": TRACK_WITHOUT_LENGTH})
    state = await backend.read_state(ROW)
    assert state is not None
    assert state.duration is None
    assert state.position == 0.0
    assert state.position_sampled_at == clock.now


@requires_dbus
@pytest.mark.parametrize(
    ("command", "offset_s"), [("seek-forward", 10.0), ("seek-back", -10.0)]
)
async def test_skip_after_the_length_is_lost_plans_set_position(
    command: str, offset_s: float
) -> None:
    """±10 s plans an absolute ``SetPosition`` from the carried length and
    the extrapolated position — not ``Seek(offset)``, which YouTube steps
    5 s × speed (#224) — even though the probe reads no length and 0."""
    clock = FakeClock()
    backend, bus = await _backend(PLAYING, clock)
    await _replay_firefox_seek(backend, bus, clock)
    await backend.read_state(ROW)
    clock.advance(4.0)

    await backend.send_command(ROW, command)
    [call] = _seek_calls(bus)
    assert call["member"] == "SetPosition"
    assert call["signature"] == "ox"
    trackid, target_us = call["body"]
    assert trackid == FIREFOX_TRACKID
    expected = (SEEKED_S + 4.03 + offset_s) * 1_000_000
    assert target_us == pytest.approx(expected, abs=1)


@requires_dbus
async def test_scrub_after_the_length_is_lost_plans_set_position() -> None:
    clock = FakeClock()
    backend, bus = await _backend(PLAYING, clock)
    await _replay_firefox_seek(backend, bus, clock)
    await backend.read_state(ROW)

    await backend.send_command(ROW, "seek", 1200.0)
    [call] = _seek_calls(bus)
    assert call["member"] == "SetPosition"
    assert call["body"] == [FIREFOX_TRACKID, 1_200_000_000]
    # Clamped to the carried length.
    await backend.send_command(ROW, "seek", 99_999.0)
    assert _seek_calls(bus)[-1]["body"] == [FIREFOX_TRACKID, 3_600_000_000]


@requires_dbus
async def test_a_skip_probe_that_shows_a_new_track_does_not_use_the_old_length() -> None:
    clock = FakeClock()
    backend, bus = await _backend(PLAYING, clock)
    await _replay_firefox_seek(backend, bus, clock)
    await backend.read_state(ROW)

    # The track changed, but its signal hasn't been seen yet.
    bus.set_player_properties(
        BUS,
        {**PLAYING, "Position": 0, "Metadata": {**TRACK_WITHOUT_LENGTH, "xesam:title": "Live now"}},
    )
    await backend.send_command(ROW, "seek-forward")
    [call] = _seek_calls(bus)
    assert call["member"] == "Seek"
    assert call["body"] == [10_000_000]


@requires_dbus
async def test_the_player_sending_a_length_again_resumes_normal_behaviour() -> None:
    """Step 4: a pause / play makes YouTube resend its position state; the
    length comes back and Position reads true again, including 0."""
    clock = FakeClock()
    backend, bus = await _backend(PLAYING, clock)
    await _replay_firefox_seek(backend, bus, clock)
    await backend.read_state(ROW)

    clock.advance(1.0)
    bus.set_player_properties(BUS, {**PLAYING, "Position": 2_641_000_000})
    bus.emit_properties_changed(BUS, PLAYER_INTERFACE, {"Metadata": TRACK})
    state = await backend.read_state(ROW)
    assert state is not None
    assert state.duration == 3600.0
    assert state.position == 2641.0

    # Not carrying any more: a real 0 (the user went back to the start)
    # is taken as 0.
    clock.advance(1.0)
    bus.set_player_properties(BUS, {**PLAYING, "Position": 0})
    bus.emit_properties_changed(BUS, PLAYER_INTERFACE, {"Rate": 1.0})
    state = await backend.read_state(ROW)
    assert state is not None and state.position == 0.0


@requires_dbus
async def test_a_non_zero_position_while_carried_is_a_real_sample() -> None:
    clock = FakeClock()
    backend, bus = await _backend(PLAYING, clock)
    await _replay_firefox_seek(backend, bus, clock)
    await backend.read_state(ROW)

    clock.advance(POSITION_RESYNC_SECONDS)
    bus.set_player_properties(
        BUS, {**PLAYING, "Position": 2_700_000_000, "Metadata": TRACK_WITHOUT_LENGTH}
    )
    state = await backend.read_state(ROW)
    assert state is not None
    assert state.duration == 3600.0
    assert state.position == 2700.0
    assert state.position_sampled_at == clock.now


@requires_dbus
async def test_a_player_that_leaves_forgets_the_carried_length() -> None:
    clock = FakeClock()
    backend, bus = await _backend(PLAYING, clock)
    await _replay_firefox_seek(backend, bus, clock)
    await backend.read_state(ROW)
    assert ROW in backend._track_lengths
    backend._forget_row(ROW)
    assert ROW not in backend._track_lengths


# ---------------------------------------------------------------------------
# The pure rule
# ---------------------------------------------------------------------------


def test_track_length_rule() -> None:
    first = _TrackLength.observe(None, TRACK)
    assert (first.length_us, first.carried) == (3_600_000_000, False)

    # A drop with no ``Seeked`` just before it is believed.
    believed = _TrackLength.observe(first, TRACK_WITHOUT_LENGTH)
    assert (believed.length_us, believed.carried) == (None, False)

    dropped = _TrackLength.observe(first, TRACK_WITHOUT_LENGTH, after_seek=True)
    assert (dropped.length_us, dropped.carried) == (3_600_000_000, True)
    # Still dropped on the next update: still carried, seek or not.
    again = _TrackLength.observe(dropped, TRACK_WITHOUT_LENGTH)
    assert (again.length_us, again.carried) == (3_600_000_000, True)

    back = _TrackLength.observe(again, {**TRACK, "mpris:length": 3_601_000_000})
    assert (back.length_us, back.carried) == (3_601_000_000, False)

    other = _TrackLength.observe(again, {**TRACK_WITHOUT_LENGTH, "xesam:title": "x"})
    assert (other.length_us, other.carried) == (None, False)

    live = _TrackLength.observe(None, TRACK_WITHOUT_LENGTH)
    assert (live.length_us, live.carried) == (None, False)


@pytest.mark.parametrize(
    "metadata",
    [
        pytest.param({}, id="nothing to identify"),
        pytest.param(
            {"mpris:trackid": "/org/mpris/MediaPlayer2/TrackList/NoTrack"}, id="NoTrack"
        ),
    ],
)
def test_an_unidentifiable_track_never_carries(metadata: dict[str, Any]) -> None:
    """With no trackid, title or url there's no telling it's the same
    track, so a dropped length is believed."""
    first = _TrackLength.observe(None, {**metadata, "mpris:length": 90_000_000})
    dropped = _TrackLength.observe(first, metadata, after_seek=True)
    assert (dropped.length_us, dropped.carried) == (None, False)


# ---------------------------------------------------------------------------
# Review follow-ups (PR #246)
# ---------------------------------------------------------------------------


async def _carrying(clock: FakeClock) -> tuple[DbusMprisBackend, FakeDbusBus]:
    """A row whose length is carried, its anchor on the ``Seeked`` value."""
    backend, bus = await _backend(PLAYING, clock)
    await _replay_firefox_seek(backend, bus, clock)
    await backend.read_state(ROW)
    assert backend._carrying_length(ROW)
    return backend, bus


@requires_dbus
@pytest.mark.parametrize(
    "seeked_before_s",
    [pytest.param(None, id="no Seeked"), pytest.param(30.0, id="Seeked long before")],
)
async def test_a_drop_without_a_seek_just_before_it_is_believed(
    seeked_before_s: float | None,
) -> None:
    """A preroll ad giving way to a live stream on the same page: same
    trackid, title and url, the length goes, and no ``Seeked`` comes just
    before it. That's a real live stream, not the Firefox post-seek loss."""
    clock = FakeClock()
    # A 60 s ad, so the end-of-track backstop can't be what saves it.
    ad = {**PLAYING, "Position": 10_000_000, "Metadata": {**TRACK, "mpris:length": 60_000_000}}
    backend, bus = await _backend(ad, clock)
    if seeked_before_s is not None:
        bus.emit_seeked(BUS, [10_000_000])
        clock.advance(seeked_before_s)

    clock.advance(1.0)
    live = {**PLAYING, "Position": 0, "Metadata": TRACK_WITHOUT_LENGTH}
    bus.set_player_properties(BUS, live)
    bus.emit_properties_changed(BUS, PLAYER_INTERFACE, {"Metadata": TRACK_WITHOUT_LENGTH})
    state = await backend.read_state(ROW)
    assert state is not None
    assert state.duration is None
    assert not backend._carrying_length(ROW)

    clock.advance(120.0)
    state = await backend.read_state(ROW)
    assert state is not None and state.duration is None

    # ±10 s doesn't aim a SetPosition at the ad's length.
    await backend.send_command(ROW, "seek-forward")
    [call] = _seek_calls(bus)
    assert call["member"] == "Seek"


@requires_dbus
async def test_a_carry_ends_when_the_playhead_reaches_the_carried_length() -> None:
    """Backstop: a track can't play past its end, so a carry that outlives
    the carried length was wrong and the drop is believed."""
    clock = FakeClock()
    backend, bus = await _carrying(clock)

    clock.advance(3600.0 - SEEKED_S - 0.5)
    state = await backend.read_state(ROW)
    assert state is not None and state.duration == 3600.0
    assert backend._carrying_length(ROW)

    clock.advance(1.0)
    state = await backend.read_state(ROW)
    assert state is not None
    assert state.duration is None
    assert not backend._carrying_length(ROW)
    # The re-read it queued is taken at face value now.
    assert state.position == 0.0
    assert state.position_sampled_at == clock.now


@requires_dbus
async def test_a_failed_position_read_while_carried_keeps_the_anchor() -> None:
    clock = FakeClock()
    backend, bus = await _carrying(clock)
    seeked_at = clock.now - 0.03

    # Get(Position) fails (a busy Firefox timing out, an error reply).
    clock.advance(POSITION_RESYNC_SECONDS)
    bus.set_player_properties(
        BUS, {k: v for k, v in PLAYING.items() if k not in {"Position", "Metadata"}}
        | {"Metadata": TRACK_WITHOUT_LENGTH}
    )
    gets = len(_position_gets(bus))
    state = await backend.read_state(ROW)
    assert len(_position_gets(bus)) == gets + 1
    assert state is not None
    assert position_at(state, clock.now) == pytest.approx(SEEKED_S + (clock.now - seeked_at))

    # The next resync reads 0: still the Seeked anchor, not lost.
    clock.advance(POSITION_RESYNC_SECONDS)
    bus.set_player_properties(BUS, {**PLAYING, "Position": 0, "Metadata": TRACK_WITHOUT_LENGTH})
    state = await backend.read_state(ROW)
    assert len(_position_gets(bus)) == gets + 2
    assert state is not None
    assert state.duration == 3600.0
    assert position_at(state, clock.now) == pytest.approx(SEEKED_S + (clock.now - seeked_at))


@requires_dbus
async def test_a_signalled_position_of_zero_while_carried_keeps_the_anchor() -> None:
    clock = FakeClock()
    backend, bus = await _carrying(clock)
    seeked_at = clock.now - 0.03

    clock.advance(2.0)
    bus.emit_properties_changed(BUS, PLAYER_INTERFACE, {"Position": 0})
    state = backend._states[ROW]
    assert state.duration == 3600.0
    assert position_at(state, clock.now) == pytest.approx(SEEKED_S + (clock.now - seeked_at))


@requires_dbus
async def test_a_full_read_of_zero_while_carried_keeps_the_anchor_and_length() -> None:
    clock = FakeClock()
    backend, bus = await _carrying(clock)
    seeked_at = clock.now - 0.03

    clock.advance(2.0)
    backend._needs_full_read.add(ROW)
    getalls = sum(1 for c in bus.calls if c["member"] == "GetAll")
    state = await backend.read_state(ROW)
    assert sum(1 for c in bus.calls if c["member"] == "GetAll") == getalls + 1
    assert state is not None
    assert state.duration == 3600.0
    assert backend._carrying_length(ROW)
    assert position_at(state, clock.now) == pytest.approx(SEEKED_S + (clock.now - seeked_at))


@requires_dbus
async def test_a_seeked_to_zero_while_carried_is_believed() -> None:
    """A seek to the start really reports ``Seeked(0)``; only
    ``Get(Position)`` 0 is unknown while carried."""
    clock = FakeClock()
    backend, bus = await _carrying(clock)

    clock.advance(1.0)
    bus.emit_seeked(BUS, [0])
    seeked_at = clock.now
    clock.advance(2.0)
    state = await backend.read_state(ROW)
    assert state is not None
    assert position_at(state, clock.now) == pytest.approx(clock.now - seeked_at)

    # The resync reads 0 and doesn't undo it.
    clock.advance(POSITION_RESYNC_SECONDS)
    state = await backend.read_state(ROW)
    assert state is not None
    assert state.duration == 3600.0
    assert position_at(state, clock.now) == pytest.approx(clock.now - seeked_at)
