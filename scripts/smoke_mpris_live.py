#!/usr/bin/env python3
"""Live-bus MPRIS smoke test (issue #52) — NOT run in CI.

Answers the question the hermetic e2e can't: does the *real*
``DbusMprisBackend`` pick up a *real* MPRIS player over a *real* session
bus? It publishes a minimal but conformant ``org.mpris.MediaPlayer2.*``
service (the same surface a media player like VLC or a browser exports),
then drives the production backend against the live bus and asserts the
player shows up as a playing row with the right metadata.

Why it lives here and not in ``tests/``: it needs a session bus
(``DBUS_SESSION_BUS_ADDRESS``), which GitHub's Linux runners don't
provide. The pytest suite mocks the bus (``tests/test_mpris_dbus.py``'s
``FakeDbusBus``) and the Playwright e2e seeds a ``FakeMprisBackend``
(``DECKD_FAKE_MPRIS``); this script is the third leg — real transport,
run by hand on a desktop:

    just smoke-mpris        # or: .venv/bin/python scripts/smoke_mpris_live.py

Exit codes: 0 = passed (or skipped, no session bus), 1 = the backend
failed to see / read the player. The skip path keeps the recipe green on
a headless box without a bus rather than failing spuriously.
"""
from __future__ import annotations

import asyncio
import os

# The synthetic player advertises this bus-name suffix; the backend
# surfaces MPRIS players keyed by the suffix after the well-known prefix.
ROW_SUFFIX = "deckdsmoke"
# A second synthetic player under a browser bus name, whose volume deckd
# must hide and never write (#229).
BROWSER_SUFFIX = "firefox.instance_deckdsmoke"
# A third synthetic player that appears *after* the backend started and
# signals before the first ``read_state`` — the order a real player that
# starts playing straight away produces. Its row must still carry Volume.
LATE_SUFFIX = "deckdsmokelate"
# A fourth synthetic player in "drop length after seek" mode (#243): it
# replays what Firefox + YouTube do after any seek — ``Seeked`` with the
# right µs, then ~30 ms later ``Metadata`` for the same track without
# ``mpris:length``, then ``Position`` reads 0 until a pause / play.
DROP_SUFFIX = "deckdsmokedrop"
TRACK_TITLE = "Live Smoke Track"
TRACK_ARTIST = "The Live Bus"
TRACK_ALBUM = "Smoke Signals"
# VLC's lower-case string key, the off-spec shape (#231): "3/12" -> 3.
TRACK_NUMBER_VLC = "3/12"
TRACK_ID = "/org/deckd/smoke/track/1"
TRACK_LENGTH_US = 200_000_000
START_POSITION_US = 30_000_000
SEEKED_TO_US = 95_250_000
# The synthetic player's rate range (#230): VLC's real one.
MIN_RATE = 0.032
MAX_RATE = 32.0
DESKTOP_ENTRY = "org.deckd.SmokePlayer"
START_VOLUME = 0.7


def _build_player_interfaces():
    """The two MPRIS interfaces the backend reads: the root's
    ``Identity`` / ``DesktopEntry`` / ``CanRaise`` and recording ``Raise``
    (#233), and the Player's ``PlaybackStatus`` / ``Metadata`` (incl.
    album and VLC's string ``xesam:tracknumber``, #231) /
    ``CanGoNext`` / ``CanGoPrevious`` / ``CanSeek`` / ``CanControl`` /
    ``CanPlay`` / ``CanPause`` (#232) / ``Position`` /
    ``Rate`` (writable, with ``MinimumRate`` / ``MaximumRate`` — #230),
    the ``Seeked`` signal (#226), plus
    ``Play`` / ``PlayPause`` / ``Seek`` / ``SetPosition`` methods that record
    what they receive so the ±10 s skips, the scrubber (#228), play-pause
    and the speed writes can be checked over the real wire. ``Volume`` is
    read-write (#229) and records every write; ``honour_volume`` off
    makes it reply OK and keep its old value, like Chrome.
    ``trackid_type`` publishes the trackid as ``o`` or ``s``. ``position_known``
    toggles whether Position / length / trackid are published, which
    decides between deckd's SetPosition and Seek paths. ``drop_length_after_seek``
    makes every ``Seek`` / ``SetPosition`` replay Firefox's post-seek
    sequence (#243): ``Seeked`` with the target, then ~30 ms later a
    ``Metadata`` change for the same track without ``mpris:length``, after
    which ``Position`` reads 0; :meth:`restore_position_state` is the
    pause / play that brings both back. dbus_fast serves the
    ``org.freedesktop.DBus.Properties.GetAll`` the backend calls for
    free once these are exported."""
    from dbus_fast import PropertyAccess, Variant
    from dbus_fast.service import ServiceInterface, dbus_property, method, signal

    class Root(ServiceInterface):
        def __init__(self) -> None:
            super().__init__("org.mpris.MediaPlayer2")

            self.raises = 0

        @dbus_property(access=PropertyAccess.READ)
        def Identity(self) -> "s":  # type: ignore[name-defined]
            return "deckd smoke player"

        @dbus_property(access=PropertyAccess.READ)
        def DesktopEntry(self) -> "s":  # type: ignore[name-defined]
            return DESKTOP_ENTRY

        @dbus_property(access=PropertyAccess.READ)
        def CanRaise(self) -> "b":  # type: ignore[name-defined]
            return True

        @method()
        def Raise(self) -> "":  # type: ignore[name-defined]
            self.raises += 1

    class Player(ServiceInterface):
        def __init__(self) -> None:
            super().__init__("org.mpris.MediaPlayer2.Player")
            self.seeks: list[int] = []
            self.set_positions: list[tuple[str, int]] = []
            self.position_known = True
            # The D-Bus type ``mpris:trackid`` is published as: ``o`` per
            # the spec, ``s`` like Rhythmbox and Spotify.
            self.trackid_type = "o"
            # Old Spotify builds (#228 review): a ``spotify:track:`` URI
            # instead of an object path, and a Position stuck at 0. ``None``
            # publishes the normal trackid / Position.
            self.trackid_override: str | None = None
            self.position_override: int | None = None
            # The payload the next ``Seeked`` emission carries.
            self.seeked_to_us = 0
            # #232: distinct values so a mix-up between the three flags
            # shows. ``can_control`` is flipped later and announced with
            # a real ``PropertiesChanged``.
            self.can_control = True
            # Flipped to "Paused" late in the run to drive the Play path.
            self.playback_status = "Playing"
            # Transport methods the play-pause button reached (#232).
            self.transport_calls: list[str] = []
            self.rate = 1.0
            self.rate_writes: list[float] = []
            self.volume = START_VOLUME
            self.volume_writes: list[float] = []
            self.honour_volume = True
            # #243: replay Firefox + YouTube's post-seek length loss.
            self.drop_length_after_seek = False
            self.length_dropped = False
            self.title = TRACK_TITLE
            # Where the (drop-mode) player really is after its last seek.
            self.true_position_us = START_POSITION_US

        def _metadata(self) -> dict:
            meta = {
                "xesam:title": Variant("s", self.title),
                "xesam:artist": Variant("as", [TRACK_ARTIST]),
                "xesam:album": Variant("s", TRACK_ALBUM),
                "xesam:tracknumber": Variant("s", TRACK_NUMBER_VLC),
            }
            if self.position_known:
                if self.trackid_override is not None:
                    meta["mpris:trackid"] = Variant("s", self.trackid_override)
                else:
                    meta["mpris:trackid"] = Variant(self.trackid_type, TRACK_ID)
                if not self.length_dropped:
                    meta["mpris:length"] = Variant("x", TRACK_LENGTH_US)
            return meta

        def _replay_seek(self, target_us: int) -> None:
            """Firefox after a seek (#243): ``Seeked`` with the correct
            position, then ~30 ms later the same track's ``Metadata``
            without ``mpris:length``; ``Position`` reads 0 from then on."""
            self.true_position_us = target_us
            self.seeked_to_us = target_us
            self.Seeked()

            def drop() -> None:
                self.length_dropped = True
                self.emit_properties_changed({"Metadata": self._metadata()})

            asyncio.get_running_loop().call_later(0.03, drop)

        def restore_position_state(self) -> None:
            """The pause / play that makes YouTube resend its position
            state: the length and a real ``Position`` come back."""
            self.length_dropped = False
            self.emit_properties_changed({"Metadata": self._metadata()})

        @method()
        def Play(self) -> "":  # type: ignore[name-defined]
            self.transport_calls.append("Play")

        @method()
        def PlayPause(self) -> "":  # type: ignore[name-defined]
            self.transport_calls.append("PlayPause")

        @dbus_property()
        def Volume(self) -> "d":  # type: ignore[name-defined]
            return self.volume

        @Volume.setter
        def Volume(self, value: "d") -> None:  # type: ignore[name-defined]
            self.volume_writes.append(value)
            if self.honour_volume:
                self.volume = value

        @method()
        def Seek(self, offset: "x") -> "":  # type: ignore[name-defined]
            self.seeks.append(offset)
            if self.drop_length_after_seek:
                self._replay_seek(max(0, self.true_position_us + offset))

        @method()
        def SetPosition(self, track_id: "o", position: "x") -> "":  # type: ignore[name-defined]
            self.set_positions.append((track_id, position))
            if self.drop_length_after_seek:
                self._replay_seek(position)

        @dbus_property(access=PropertyAccess.READ)
        def Position(self) -> "x":  # type: ignore[name-defined]
            if self.position_override is not None:
                return self.position_override
            if self.length_dropped:
                return 0
            if self.drop_length_after_seek:
                return self.true_position_us
            return START_POSITION_US if self.position_known else 0

        @dbus_property()
        def Rate(self) -> "d":  # type: ignore[name-defined]
            return self.rate

        @Rate.setter
        def Rate(self, value: "d") -> None:  # type: ignore[name-defined]
            # Like VLC / mpv-mpris: apply the write and signal it.
            self.rate_writes.append(value)
            self.rate = value
            self.emit_properties_changed({"Rate": value})

        @dbus_property(access=PropertyAccess.READ)
        def MinimumRate(self) -> "d":  # type: ignore[name-defined]
            return MIN_RATE

        @dbus_property(access=PropertyAccess.READ)
        def MaximumRate(self) -> "d":  # type: ignore[name-defined]
            return MAX_RATE

        @signal()
        def Seeked(self) -> "x":  # type: ignore[name-defined]
            return self.seeked_to_us

        @dbus_property(access=PropertyAccess.READ)
        def PlaybackStatus(self) -> "s":  # type: ignore[name-defined]
            return self.playback_status

        @dbus_property(access=PropertyAccess.READ)
        def Metadata(self) -> "a{sv}":  # type: ignore[name-defined]
            return self._metadata()

        @dbus_property(access=PropertyAccess.READ)
        def CanGoNext(self) -> "b":  # type: ignore[name-defined]
            return True

        @dbus_property(access=PropertyAccess.READ)
        def CanGoPrevious(self) -> "b":  # type: ignore[name-defined]
            return True

        @dbus_property(access=PropertyAccess.READ)
        def CanSeek(self) -> "b":  # type: ignore[name-defined]
            return True

        @dbus_property(access=PropertyAccess.READ)
        def CanControl(self) -> "b":  # type: ignore[name-defined]
            return self.can_control

        @dbus_property(access=PropertyAccess.READ)
        def CanPlay(self) -> "b":  # type: ignore[name-defined]
            return True

        @dbus_property(access=PropertyAccess.READ)
        def CanPause(self) -> "b":  # type: ignore[name-defined]
            return False

    return Root(), Player()


async def _wait_for_state(backend, row: str, done, tries: int = 50):
    """Poll ``read_state`` (as the media pump does) until ``done(state)``."""
    state = None
    for _ in range(tries):
        await asyncio.sleep(0.02)
        state = await backend.read_state(row)
        if state is not None and done(state):
            break
    return state


async def _check_drop_length_after_seek(backend, failures: list[str]) -> None:
    """#243 over the real bus: a player that drops ``mpris:length`` and
    reads ``Position`` 0 after a seek (Firefox + YouTube) keeps its length
    and its playhead follows ``Seeked``; ±10 s still aims ``SetPosition``;
    the length coming back resumes normal reads; a new track clears it."""
    import time

    from dbus_fast import BusType
    from dbus_fast.aio import MessageBus

    from deckd.media import position_at

    def where(state) -> float | None:
        return position_at(state, time.monotonic()) if state is not None else None

    bus = await MessageBus(bus_type=BusType.SESSION).connect()
    try:
        root, player = _build_player_interfaces()
        player.drop_length_after_seek = True
        bus.export("/org/mpris/MediaPlayer2", root)
        bus.export("/org/mpris/MediaPlayer2", player)
        await bus.request_name(f"org.mpris.MediaPlayer2.{DROP_SUFFIX}")
        for _ in range(40):
            if DROP_SUFFIX in backend.row_ids():
                break
            await asyncio.sleep(0.05)
        first = await backend.read_state(DROP_SUFFIX)
        if first is None or first.duration != TRACK_LENGTH_US / 1e6:
            failures.append(f"drop-length player: expected a length first, got {first}")
            return

        # The scrubber's seek -> Seeked(120 s) -> Metadata without length
        # -> Position 0. The Metadata change queues a Position re-read.
        await backend.send_command(DROP_SUFFIX, "seek", 120.0)
        dropped = await _wait_for_state(
            backend,
            DROP_SUFFIX,
            lambda _s: player.length_dropped and backend._carrying_length(DROP_SUFFIX),
        )
        # And once more, as the 5 s poll (or a play/pause re-read) would.
        backend._position_dirty.add(DROP_SUFFIX)
        dropped = await backend.read_state(DROP_SUFFIX)
        pos = where(dropped)
        print(
            f"drop-length after seek: length dropped={player.length_dropped}, "
            f"duration {getattr(dropped, 'duration', None)}, position {pos}"
        )
        if dropped is None or dropped.duration != TRACK_LENGTH_US / 1e6:
            failures.append(
                f"drop-length: expected the length kept after the seek, got "
                f"{getattr(dropped, 'duration', None)}"
            )
        if pos is None or not 120.0 <= pos < 121.0:
            failures.append(
                f"drop-length: expected the playhead to follow Seeked(120 s), got {pos}"
            )

        # ±10 s from the carried length and the extrapolated position.
        sets_before, seeks_before = len(player.set_positions), len(player.seeks)
        await backend.send_command(DROP_SUFFIX, "seek-forward")
        new_sets = player.set_positions[sets_before:]
        print(f"drop-length: seek-forward sent SetPosition {new_sets}, Seek {player.seeks[seeks_before:]}")
        if (
            len(new_sets) != 1
            or new_sets[0][0] != TRACK_ID
            or not 130_000_000 <= new_sets[0][1] < 131_000_000
            or player.seeks[seeks_before:]
        ):
            failures.append(
                f"drop-length: expected one SetPosition to ~130 s and no Seek, got "
                f"{new_sets} / Seek {player.seeks[seeks_before:]}"
            )

        # Pause / play: the length and a real Position come back. Let the
        # skip's own replay (its drop lands 30 ms after the Seeked) finish
        # first, or it would drop the length again after the restore.
        await asyncio.sleep(0.15)
        player.restore_position_state()
        restored = await _wait_for_state(
            backend,
            DROP_SUFFIX,
            lambda s: not backend._carrying_length(DROP_SUFFIX)
            and s.position == player.true_position_us / 1e6,
        )
        print(
            f"drop-length: after the length came back -> duration "
            f"{getattr(restored, 'duration', None)}, position {getattr(restored, 'position', None)}"
        )
        if (
            restored is None
            or backend._carrying_length(DROP_SUFFIX)
            or restored.duration != TRACK_LENGTH_US / 1e6
            or restored.position != player.true_position_us / 1e6
        ):
            failures.append(f"drop-length: expected a normal read once the length returned, got {restored}")

        # Drop it again, then change track: the old length must not stick.
        await backend.send_command(DROP_SUFFIX, "seek", 60.0)
        await _wait_for_state(
            backend, DROP_SUFFIX, lambda _s: backend._carrying_length(DROP_SUFFIX)
        )
        player.title = "Next Smoke Track"
        player.emit_properties_changed({"Metadata": player._metadata()})
        next_track = await _wait_for_state(
            backend, DROP_SUFFIX, lambda s: s.title == "Next Smoke Track"
        )
        print(f"drop-length: after a track change -> duration {getattr(next_track, 'duration', None)}")
        if next_track is None or next_track.duration is not None:
            failures.append(
                f"drop-length: expected a new track without a length to show none, got "
                f"{getattr(next_track, 'duration', None)}"
            )
    finally:
        bus.disconnect()


async def _run() -> int:
    from dbus_fast import BusType
    from dbus_fast.aio import MessageBus

    # 1. Publish the synthetic player on the real session bus.
    try:
        player_bus = await MessageBus(bus_type=BusType.SESSION).connect()
    except Exception as exc:  # no session bus (headless / CI) -> skip, not fail
        print(f"SKIP: no usable session bus ({exc}). Run on a desktop session.")
        return 0

    root_iface, player_iface = _build_player_interfaces()
    player_bus.export("/org/mpris/MediaPlayer2", root_iface)
    player_bus.export("/org/mpris/MediaPlayer2", player_iface)
    await player_bus.request_name(f"org.mpris.MediaPlayer2.{ROW_SUFFIX}")
    browser_bus = await MessageBus(bus_type=BusType.SESSION).connect()
    browser_root, browser_iface = _build_player_interfaces()
    browser_bus.export("/org/mpris/MediaPlayer2", browser_root)
    browser_bus.export("/org/mpris/MediaPlayer2", browser_iface)
    await browser_bus.request_name(f"org.mpris.MediaPlayer2.{BROWSER_SUFFIX}")
    print(f"published synthetic player org.mpris.MediaPlayer2.{ROW_SUFFIX}")

    # 2. Drive the *production* backend against the live bus.
    from deckd.mpris import DbusMprisBackend, MprisCommandError

    backend = DbusMprisBackend(bus_factory=lambda bt: MessageBus(bus_type=bt))
    failures: list[str] = []
    try:
        await backend.start()
        rows = backend.row_ids()
        print(f"backend enumerated rows: {rows}")
        if ROW_SUFFIX not in rows:
            failures.append(
                f"backend did not enumerate {ROW_SUFFIX!r} (saw {rows})"
            )
        else:
            state = await backend.read_state(ROW_SUFFIX)
            print(f"read_state({ROW_SUFFIX!r}) -> {state}")
            if state is None:
                failures.append("read_state returned None for a live player")
            else:
                if state.playing is not True:
                    failures.append(f"expected playing=True, got {state.playing!r}")
                if state.title != TRACK_TITLE:
                    failures.append(
                        f"expected title {TRACK_TITLE!r}, got {state.title!r}"
                    )
                if state.artist != TRACK_ARTIST:
                    failures.append(
                        f"expected artist {TRACK_ARTIST!r}, got {state.artist!r}"
                    )
                # Album / track number (#231): VLC's string key over the
                # real wire still lands as an int.
                album_track = (state.album, state.track_number)
                if album_track != (TRACK_ALBUM, 3):
                    failures.append(
                        f"expected album/track_number {(TRACK_ALBUM, 3)}, got {album_track}"
                    )
                if state.can_seek is not True:
                    failures.append(f"expected can_seek=True, got {state.can_seek!r}")
                # Control flags (#232), published as True / True / False.
                flags = (state.can_control, state.can_play, state.can_pause)
                if flags != (True, True, False):
                    failures.append(
                        f"expected can_control/can_play/can_pause (True, True, False), got {flags}"
                    )
                # ``DesktopEntry`` is a root-interface property (#233).
                if state.desktop_entry != DESKTOP_ENTRY:
                    failures.append(
                        f"expected desktop_entry {DESKTOP_ENTRY!r}, got {state.desktop_entry!r}"
                    )
                # Playhead (#226): Position / mpris:length (µs) arrive as
                # seconds, Rate as-is.
                expected_playhead = (
                    START_POSITION_US / 1e6,
                    TRACK_LENGTH_US / 1e6,
                    1.0,
                )
                playhead = (state.position, state.duration, state.rate)
                if playhead != expected_playhead:
                    failures.append(
                        f"expected position/duration/rate {expected_playhead}, got {playhead}"
                    )
                rate_range = (state.minimum_rate, state.maximum_rate)
                if rate_range != (MIN_RATE, MAX_RATE):
                    failures.append(
                        f"expected minimum/maximum rate {(MIN_RATE, MAX_RATE)}, got {rate_range}"
                    )
            # Bring to front (#233): the window-matching hints come from the
            # root interface plus the bus owner's pid — this very process.
            hints = await backend.window_hints(ROW_SUFFIX)
            print(f"window_hints({ROW_SUFFIX!r}) -> {hints}")
            expected_hints = (DESKTOP_ENTRY, "deckd smoke player", True, os.getpid())
            got_hints = (
                (hints.desktop_entry, hints.identity, hints.can_raise, hints.pid)
                if hints is not None
                else None
            )
            if got_hints != expected_hints:
                failures.append(f"expected window hints {expected_hints}, got {got_hints}")
            # The MPRIS fallback: ``raise`` calls the root ``Raise``.
            await backend.send_command(ROW_SUFFIX, "raise")
            print(f"player received Raise x{root_iface.raises}")
            if root_iface.raises != 1:
                failures.append(f"expected one Raise call, got {root_iface.raises}")
            # ``Seeked`` is Position's only change signal: emit one over the
            # real bus and check the backend resyncs from its payload.
            # ``Position`` deliberately still reads 30 s, so landing on the
            # payload proves the signal (and its AddMatch rule) got through
            # rather than a re-read.
            player_iface.seeked_to_us = SEEKED_TO_US
            player_iface.Seeked()
            seeked_state = None
            for _ in range(50):
                await asyncio.sleep(0.02)
                seeked_state = await backend.read_state(ROW_SUFFIX)
                if seeked_state is not None and seeked_state.position == SEEKED_TO_US / 1e6:
                    break
            print(f"after Seeked({SEEKED_TO_US}) -> position {getattr(seeked_state, 'position', None)}")
            if seeked_state is None or seeked_state.position != SEEKED_TO_US / 1e6:
                failures.append(
                    f"expected position {SEEKED_TO_US / 1e6} after Seeked, got "
                    f"{getattr(seeked_state, 'position', None)}"
                )
            # A ``CanControl`` flip announced by a real PropertiesChanged
            # reaches the cache (#232): the row goes view-only.
            player_iface.can_control = False
            player_iface.emit_properties_changed({"CanControl": False})
            control_state = None
            for _ in range(50):
                await asyncio.sleep(0.02)
                control_state = await backend.read_state(ROW_SUFFIX)
                if control_state is not None and control_state.can_control is False:
                    break
            print(
                "after PropertiesChanged(CanControl=false) -> can_control "
                f"{getattr(control_state, 'can_control', None)}"
            )
            if control_state is None or control_state.can_control is not False:
                failures.append(
                    "expected can_control=False after PropertiesChanged, got "
                    f"{getattr(control_state, 'can_control', None)!r}"
                )
            # Known position: the ±10 s skips become absolute SetPosition
            # calls deckd computes from a fresh Position read.
            await backend.send_command(ROW_SUFFIX, "seek-back")
            await backend.send_command(ROW_SUFFIX, "seek-forward")
            print(f"player received SetPosition: {player_iface.set_positions}")
            expected_sets = [
                (TRACK_ID, START_POSITION_US - 10_000_000),
                (TRACK_ID, START_POSITION_US + 10_000_000),
            ]
            if player_iface.set_positions != expected_sets or player_iface.seeks:
                failures.append(
                    f"expected SetPosition {expected_sets} and no Seek, got "
                    f"{player_iface.set_positions} / Seek {player_iface.seeks}"
                )
            # A seek command queues a ``Properties.Get(Position)`` re-read
            # (bounded by a timeout, so a frozen player can't stall the
            # pump). The synthetic player still reports 30 s, so the cache
            # moving off the Seeked payload proves the Get went over the wire.
            reread = await backend.read_state(ROW_SUFFIX)
            print(f"after seek -> Get(Position) re-read -> position {getattr(reread, 'position', None)}")
            if reread is None or reread.position != START_POSITION_US / 1e6:
                failures.append(
                    f"expected re-read position {START_POSITION_US / 1e6}, got "
                    f"{getattr(reread, 'position', None)}"
                )
            # Speed (#230): ``rate`` writes the Rate property over a real
            # Properties.Set, clamped into MinimumRate..MaximumRate — so a
            # 0 becomes the minimum, never a pause — and the player's
            # PropertiesChanged carries the new rate back into the cache.
            await backend.send_command(ROW_SUFFIX, "rate", 1.5)
            await backend.send_command(ROW_SUFFIX, "rate", 0.0)
            await backend.send_command(ROW_SUFFIX, "rate", 1000.0)
            print(f"player received Rate writes: {player_iface.rate_writes}")
            if player_iface.rate_writes != [1.5, MIN_RATE, MAX_RATE]:
                failures.append(
                    f"expected Rate writes [1.5, {MIN_RATE}, {MAX_RATE}], got "
                    f"{player_iface.rate_writes}"
                )
            await backend.send_command(ROW_SUFFIX, "rate", 1.25)
            rate_state = None
            for _ in range(50):
                await asyncio.sleep(0.02)
                rate_state = await backend.read_state(ROW_SUFFIX)
                if rate_state is not None and rate_state.rate == 1.25:
                    break
            print(f"after Rate write -> cached rate {getattr(rate_state, 'rate', None)}")
            if rate_state is None or rate_state.rate != 1.25:
                failures.append(
                    f"expected cached rate 1.25 after the write, got "
                    f"{getattr(rate_state, 'rate', None)}"
                )
            # The scrubber (#228): ``seek`` with absolute seconds is one
            # SetPosition, clamped to [0, length]. Then the same with the
            # trackid published typed ``s`` (Rhythmbox, Spotify): the
            # player's SetPosition only accepts ``ox``, so a call that lands
            # proves deckd re-typed it as an object path.
            before = len(player_iface.set_positions)
            await backend.send_command(ROW_SUFFIX, "seek", 123.4)
            await backend.send_command(ROW_SUFFIX, "seek", -3.0)
            await backend.send_command(ROW_SUFFIX, "seek", 999.0)
            player_iface.trackid_type = "s"
            await backend.send_command(ROW_SUFFIX, "seek", 50.0)
            player_iface.trackid_type = "o"
            scrubs = player_iface.set_positions[before:]
            print(f"player received scrub SetPosition: {scrubs}")
            expected_scrubs = [
                (TRACK_ID, 123_400_000),
                (TRACK_ID, 0),
                (TRACK_ID, TRACK_LENGTH_US),
                (TRACK_ID, 50_000_000),
            ]
            if scrubs != expected_scrubs or player_iface.seeks:
                failures.append(
                    f"expected scrub SetPosition {expected_scrubs} and no Seek, got "
                    f"{scrubs} / Seek {player_iface.seeks}"
                )
            # No usable trackid (an old Spotify URI) but a Position: the
            # scrub becomes Seek by the difference. Landing on the Position
            # sends nothing; a Position stuck at 0 refuses rather than jump
            # by the whole target.
            player_iface.trackid_override = "spotify:track:smoke"
            await backend.send_command(ROW_SUFFIX, "seek", 75.0)
            await backend.send_command(ROW_SUFFIX, "seek", START_POSITION_US / 1e6)
            player_iface.position_override = 0
            refused = None
            try:
                await backend.send_command(ROW_SUFFIX, "seek", 120.0)
            except MprisCommandError as exc:
                refused = exc
            player_iface.trackid_override = None
            player_iface.position_override = None
            print(f"player received no-trackid scrub Seek: {player_iface.seeks}")
            expected_seeks = [75_000_000 - START_POSITION_US]
            if player_iface.seeks != expected_seeks:
                failures.append(
                    f"expected no-trackid scrub Seek {expected_seeks}, got {player_iface.seeks}"
                )
            if refused is None or refused.retryable:
                failures.append(
                    f"expected a non-retryable refusal from a zero Position, got {refused!r}"
                )
            player_iface.seeks.clear()
            # Unknown position (no length / trackid): fall back to a
            # relative Seek(x) with a signed microsecond offset.
            player_iface.position_known = False
            await backend.send_command(ROW_SUFFIX, "seek-back")
            await backend.send_command(ROW_SUFFIX, "seek-forward")
            print(f"player received Seek offsets: {player_iface.seeks}")
            if player_iface.seeks != [-10_000_000, 10_000_000]:
                failures.append(
                    f"expected Seek offsets [-10000000, 10000000], got {player_iface.seeks}"
                )
            # Paused + CanPause=false (#232): PlayPause would be refused
            # per the spec, so the play-pause button must reach Play.
            player_iface.playback_status = "Paused"
            player_iface.emit_properties_changed({"PlaybackStatus": "Paused"})
            paused_state = None
            for _ in range(50):
                await asyncio.sleep(0.02)
                paused_state = await backend.read_state(ROW_SUFFIX)
                if paused_state is not None and paused_state.playing is False:
                    break
            if paused_state is None or paused_state.playing is not False:
                failures.append(
                    "expected playing=False after PropertiesChanged(Paused), got "
                    f"{getattr(paused_state, 'playing', None)!r}"
                )
            await backend.send_command(ROW_SUFFIX, "play-pause")
            print(f"paused, can't pause: play-pause reached {player_iface.transport_calls}")
            if player_iface.transport_calls != ["Play"]:
                failures.append(
                    f"expected play-pause to call Play, got {player_iface.transport_calls}"
                )
            # Volume (#229): read as 0..100, written as a clamped 0..1
            # ``Properties.Set``, and re-read rather than trusted.
            volume_state = await backend.read_state(ROW_SUFFIX)
            print(f"volume read -> {getattr(volume_state, 'volume', None)}")
            if volume_state is None or volume_state.volume != round(START_VOLUME * 100):
                failures.append(
                    f"expected volume {round(START_VOLUME * 100)}, got "
                    f"{getattr(volume_state, 'volume', None)}"
                )
            await backend.send_command(ROW_SUFFIX, "volume", 35)
            await backend.send_command(ROW_SUFFIX, "volume", 150)
            print(f"player received Volume writes: {player_iface.volume_writes}")
            if player_iface.volume_writes != [0.35, 1.0]:
                failures.append(
                    f"expected Volume writes [0.35, 1.0], got {player_iface.volume_writes}"
                )
            written = await backend.read_state(ROW_SUFFIX)
            if written is None or written.volume != 100:
                failures.append(
                    f"expected read-back volume 100, got {getattr(written, 'volume', None)}"
                )
            # A player that replies OK and ignores the write keeps showing
            # its real volume.
            player_iface.honour_volume = False
            await backend.send_command(ROW_SUFFIX, "volume", 10)
            ignored = await backend.read_state(ROW_SUFFIX)
            print(f"after an ignored write -> volume {getattr(ignored, 'volume', None)}")
            if ignored is None or ignored.volume != 100:
                failures.append(
                    f"expected volume to stay 100 after an ignored write, got "
                    f"{getattr(ignored, 'volume', None)}"
                )
            # A change made in the app arrives as PropertiesChanged.
            player_iface.volume = 0.2
            player_iface.emit_properties_changed({"Volume": 0.2})
            followed = None
            for _ in range(50):
                await asyncio.sleep(0.02)
                followed = await backend.read_state(ROW_SUFFIX)
                if followed is not None and followed.volume == 20:
                    break
            print(f"after the app changed its volume -> {getattr(followed, 'volume', None)}")
            if followed is None or followed.volume != 20:
                failures.append(
                    f"expected volume 20 after PropertiesChanged, got "
                    f"{getattr(followed, 'volume', None)}"
                )
            # A browser-named player: Volume is published but hidden, and a
            # volume command never reaches it (a Firefox write un-mutes
            # the tab).
            browser_state = await backend.read_state(BROWSER_SUFFIX)
            await backend.send_command(BROWSER_SUFFIX, "volume", 30)
            print(
                f"browser row volume -> {getattr(browser_state, 'volume', 'missing')}, "
                f"writes received: {browser_iface.volume_writes}"
            )
            if browser_state is None or browser_state.volume is not None:
                failures.append(
                    f"expected the browser row's volume hidden, got "
                    f"{getattr(browser_state, 'volume', 'no row')}"
                )
            if browser_iface.volume_writes:
                failures.append(
                    f"browser row received Volume writes {browser_iface.volume_writes}"
                )
            # Signal-first: a player appears (live NameOwnerChanged) and
            # sends PropertiesChanged{PlaybackStatus} before deckd ever
            # read it. That partial cache entry must not stand in for a
            # full read: the row still reports Volume / CanSeek.
            late_bus = await MessageBus(bus_type=BusType.SESSION).connect()
            try:
                late_root, late_iface = _build_player_interfaces()
                late_bus.export("/org/mpris/MediaPlayer2", late_root)
                late_bus.export("/org/mpris/MediaPlayer2", late_iface)
                await late_bus.request_name(f"org.mpris.MediaPlayer2.{LATE_SUFFIX}")
                for _ in range(40):
                    if LATE_SUFFIX in backend.row_ids():
                        break
                    await asyncio.sleep(0.05)
                late_iface.emit_properties_changed({"PlaybackStatus": "Playing"})
                # Wait until the signal (not a read) has built the entry,
                # so the ordering under test is guaranteed.
                for _ in range(40):
                    if LATE_SUFFIX in backend._states:
                        break
                    await asyncio.sleep(0.05)
                signalled_first = LATE_SUFFIX in backend._states
                late_state = await backend.read_state(LATE_SUFFIX)
                print(
                    f"signal-first player (signal seen before read: {signalled_first}) -> "
                    f"volume {getattr(late_state, 'volume', None)}, "
                    f"can_seek {getattr(late_state, 'can_seek', None)}"
                )
                if not signalled_first:
                    failures.append(
                        f"{LATE_SUFFIX!r}: the PropertiesChanged never reached the backend"
                    )
                if (
                    late_state is None
                    or late_state.volume != round(START_VOLUME * 100)
                    or late_state.can_seek is not True
                ):
                    failures.append(
                        f"expected a signal-first player to report volume "
                        f"{round(START_VOLUME * 100)} and can_seek=True, got {late_state}"
                    )
            finally:
                late_bus.disconnect()
            await _check_drop_length_after_seek(backend, failures)
            # The player quits: releasing the name must drop the row via a
            # live NameOwnerChanged, which is what the server's removal
            # frame (``available: false``) keys off (#227).
            await player_bus.release_name(f"org.mpris.MediaPlayer2.{ROW_SUFFIX}")
            for _ in range(40):
                if ROW_SUFFIX not in backend.row_ids():
                    break
                await asyncio.sleep(0.05)
            print(f"rows after releasing the name: {backend.row_ids()}")
            if ROW_SUFFIX in backend.row_ids():
                failures.append(
                    f"{ROW_SUFFIX!r} still listed 2 s after its bus name was released"
                )
    finally:
        await backend.stop()
        player_bus.disconnect()
        browser_bus.disconnect()

    if failures:
        for f in failures:
            print(f"FAIL: {f}")
        return 1
    print("PASS: live DbusMprisBackend picked up the player with correct metadata, control flags, playhead, seeks, scrubs, play-pause, speed writes, volume and raise hints, kept a length dropped after a seek (#243), and dropped it on quit")
    return 0


def main() -> None:
    raise SystemExit(asyncio.run(_run()))


if __name__ == "__main__":
    main()
