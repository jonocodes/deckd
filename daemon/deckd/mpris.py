from __future__ import annotations

import asyncio
import dataclasses
import logging
import math
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Callable, Literal, Protocol, TypeGuard

from pydantic import BaseModel, ConfigDict

from .decks import NowPlayingEmptyState
from .media import MediaState, _art_token, position_at
from .mpris_art import is_supported_art_url
from .player_raise import PlayerWindowHints

if TYPE_CHECKING:
    from dbus_fast import BusType
    from dbus_fast.aio import MessageBus

    from .decks import DeckStore

log = logging.getLogger("deckd.mpris")


# Browser-facing command -> MPRIS D-Bus method name. The set is the
# controls the browser ships (issue #52 acceptance criterion for the
# dispatch mapping); any other command is a no-op so a future
# browser-side button can't accidentally invoke a destructive MPRIS
# method.
_COMMANDS: dict[str, str] = {
    "play-pause": "PlayPause",
    "next": "Next",
    "previous": "Previous",
}

# How far the now-playing row's skip-back / skip-forward buttons jump.
# Fixed rather than per-deck: 10 s is the near-universal "replay /
# skip" step (GNOME, Android, iOS, YouTube), and a fixed step keeps the
# wire commands value-less like the rest of the transport.
SEEK_STEP_SECONDS = 10

# Relative-seek commands -> signed offset in microseconds. Kept out of
# ``_COMMANDS`` because the call takes an argument; the table is still a
# closed set. The only client number that reaches a D-Bus body is the
# scrubber's ``seek`` value (#228), and only after it is checked finite and
# clamped to the track (:func:`_plan_absolute_seek`).
_SEEK_OFFSETS_US: dict[str, int] = {
    "seek-back": -SEEK_STEP_SECONDS * 1_000_000,
    "seek-forward": SEEK_STEP_SECONDS * 1_000_000,
}

# The ``media_error`` message for a ``rate`` command on a player with no
# usable rate range (issue #230). Not retryable: the range won't change.
_NO_SPEED_CONTROL = "player can't change speed"

# ``raise`` -> the root interface's ``Raise`` (issue #233). The server only
# sends it when deckd's own window raise can't find the player's window
# and the player reports ``CanRaise``; see :mod:`deckd.player_raise`.
_ROOT_COMMANDS: dict[str, str] = {"raise": "Raise"}

# The MPRIS spec's "no track" sentinel; never a valid SetPosition target.
_NO_TRACK = "/org/mpris/MediaPlayer2/TrackList/NoTrack"

# How often a *playing* row's ``Position`` is re-read when nothing else
# prompted it (issue #226). ``Position`` never emits ``PropertiesChanged``,
# and Spotify's ``Seeked`` is unconfirmed, so without a poll a drifting
# player would never be corrected. Paused rows are never polled. The
# client extrapolates between frames, so this only bounds drift.
POSITION_RESYNC_SECONDS = 5.0

# Upper bound on one ``Get(Position)`` (or post-write ``Get(Volume)``)
# round trip. dbus_fast's
# ``MessageBus.call`` has no timeout and dbus-broker enforces no reply
# timeout, so a player that still owns its name but never answers (a hung
# browser main thread, a SIGSTOPped app) would otherwise stall the media
# pump — and every other row with it. A timeout is a failed read.
POSITION_READ_TIMEOUT_SECONDS = 1.0

# How soon after a ``Seeked`` a same-track ``Metadata`` that drops
# ``mpris:length`` still counts as the Firefox post-seek loss (#243, see
# :class:`_TrackLength`). Firefox sends the drop ~30 ms after the
# ``Seeked``; a drop with no ``Seeked`` just before it (a preroll ad giving
# way to a live stream on the same page) is believed.
CARRY_AFTER_SEEK_SECONDS = 1.0

# Upper bound on one command's D-Bus call (a transport verb, a seek or the
# volume ``Set``). Same reason as above, but the stall would be worse: the
# server dispatches ``media_command`` inline in the session's receive loop,
# so a player that never answers would freeze every later press from that
# phone. A timeout raises a retryable ``player did not answer``.
COMMAND_TIMEOUT_SECONDS = 2.0

# A track longer than this is a live-stream sentinel, not a length:
# Chromium publishes ``TimeDelta::Max()`` (int64 max µs) for live media.
# A week clears any real recording, so the row gets no progress line.
_MAX_LENGTH_US = 7 * 24 * 3600 * 1_000_000

# Player properties whose change moves or re-times the playhead, so a
# ``PropertiesChanged`` carrying any of them queues a ``Position`` re-read.
_POSITION_RESYNC_TRIGGERS = frozenset({"PlaybackStatus", "Metadata", "Rate"})


def _is_number(value: object) -> TypeGuard[int | float]:
    """True for a finite int / float (``bool`` is an ``int`` subclass, and
    never a valid time or rate)."""
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and math.isfinite(value)


def _position_seconds(value: object) -> float | None:
    """A ``Position`` / ``Seeked`` payload (µs) in seconds, or ``None``
    when it isn't a non-negative number."""
    if not _is_number(value) or value < 0:
        return None
    return float(value) / 1_000_000


def _length_seconds(metadata: dict[str, Any]) -> float | None:
    """``mpris:length`` (µs, typed ``x`` or ``t``) in seconds.

    ``None`` means "unknown", which hides the progress line: the key is
    missing (mpv), ``<= 0`` (VLC sends -1, Rhythmbox 0 for streams) or a
    live-stream sentinel (Chromium's int64 max)."""
    value = metadata.get("mpris:length")
    if not _is_number(value) or not 0 < value <= _MAX_LENGTH_US:
        return None
    return float(value) / 1_000_000


@dataclass(frozen=True)
class _TrackLength:
    """A row's last known track length, kept across a ``Metadata`` update
    that drops it for the *same* track (issue #243).

    Why: Firefox + YouTube, reproduced on the live session bus
    (2026-12-16). After any seek (``SetPosition``, ``Seek`` or the page's
    own progress bar) Firefox

    1. emits ``Seeked(x)`` with the **correct** µs position
       (e.g. ``2639000115``);
    2. ~30 ms later emits ``PropertiesChanged`` ``Metadata`` for the same
       track (same ``mpris:trackid``, ``xesam:title``, ``xesam:url``) with
       ``mpris:length`` **removed**;
    3. from then on answers ``Get(Position)`` with **0**, while
       ``PlaybackStatus`` stays ``Playing`` and ``Rate`` 1;
    4. after a pause / play, YouTube resends its Media Session position
       state and the length and ``Position`` come back.

    (Most likely YouTube clears its position state on a seek and Firefox
    mirrors that.) Taken at face value, steps 2-3 hide the progress line
    and the scrubber (no length reads as a live stream), snap the
    playhead to 0 on the next re-read, and make ±10 s fall back to
    ``Seek(offset)``, which YouTube mangles (#224).

    So, generically (no ``firefox`` special case — any player that drops
    a length mid-track right after a seek is treated the same): for the
    same track, a ``Metadata`` update without a usable length that comes
    within ``CARRY_AFTER_SEEK_SECONDS`` of a ``Seeked`` keeps the last
    positive one, and the length is **carried**. A drop with no
    ``Seeked`` just before it is believed: a preroll ad followed by a live
    stream on the same page keeps the trackid, title and url, and must
    not keep the ad's length. While it is carried the player's
    position state is lost: a ``Position`` of 0 is *unknown*, not 0, and
    the backend keeps the last good anchor (the ``Seeked`` value or the
    last non-zero read) and goes on extrapolating it. A real length ends
    the carry, and so does the playhead reaching the carried length (a
    track can't play past its end); a non-zero ``Position`` is always a
    real sample. A
    different track (any of trackid / title / url changes) starts over,
    and a track that never had a length (a real live stream) has nothing
    to carry, so it still shows LIVE.

    Identity is trackid **and** title **and** url because Firefox's
    trackid is the constant ``/org/mpris/MediaPlayer2/firefox`` for every
    track. With none of the three (or only ``NoTrack``) there's no telling
    it's the same track, so a dropped length is believed.

    The memory is only in RAM: a length deckd never saw (it started, or
    the bus reconnected, while the tab was already in the post-seek state)
    can't be carried, so that row looks live until a pause / play.
    """

    identity: tuple[object, object, object]
    # The last usable ``mpris:length`` for this track, in µs; ``None``
    # when it never had one.
    length_us: int | None
    # True while ``length_us`` is carried over a ``Metadata`` that
    # dropped it.
    carried: bool = False

    @staticmethod
    def observe(
        previous: "_TrackLength | None",
        metadata: dict[str, Any],
        *,
        after_seek: bool = False,
    ) -> "_TrackLength":
        """The row's length memory after seeing ``metadata``.

        ``after_seek``: a ``Seeked`` came just before this ``Metadata``,
        so a dropped length may *start* a carry. An existing carry goes on
        without one (every later ``Metadata`` for the track lacks it too).
        """
        identity = (
            metadata.get("mpris:trackid"),
            metadata.get("xesam:title"),
            metadata.get("xesam:url"),
        )
        seconds = _length_seconds(metadata)
        length_us = round(seconds * 1_000_000) if seconds is not None else None
        if length_us is not None:
            return _TrackLength(identity, length_us)
        trackid, title, url = identity
        identifiable = bool(title or url or (trackid and trackid != _NO_TRACK))
        if (
            previous is not None
            and identifiable
            and previous.identity == identity
            and previous.length_us is not None
            and (previous.carried or after_seek)
        ):
            return _TrackLength(identity, previous.length_us, carried=True)
        return _TrackLength(identity, None)

    @property
    def duration(self) -> float | None:
        return self.length_us / 1_000_000 if self.length_us is not None else None


def _rate_value(value: object) -> float | None:
    """A usable ``Rate``, or ``None``. A non-positive rate is invalid per
    the spec (Firefox reports 0 while paused); ``PlaybackStatus`` is the
    paused signal, never the rate."""
    if not _is_number(value) or value <= 0:
        return None
    return float(value)


def _album(metadata: dict[str, Any]) -> str | None:
    """``xesam:album``, or ``None`` when it's missing or blank. Firefox and
    VLC send ``""`` for anything without an album (issue #231)."""
    value = metadata.get("xesam:album")
    if not isinstance(value, str) or not value.strip():
        return None
    return value


def _positive_track_number(value: object) -> int | None:
    """A track number as a positive int, from an int (the spec's ``i``) or a
    string ``"3"`` / ``"3/12"`` (VLC). Zero (Rhythmbox's "unknown"),
    negatives, bools, floats and anything unparsable are ``None``."""
    if isinstance(value, str):
        head = value.split("/", 1)[0].strip()
        if not (head.isascii() and head.isdigit()):
            return None
        value = int(head)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _track_number(metadata: dict[str, Any]) -> int | None:
    """The track's number on its album (issue #231).

    The spec key is ``xesam:trackNumber`` (an int). VLC publishes a
    lower-case string ``xesam:tracknumber`` instead (``"3"`` or ``"3/12"``),
    so it's the fallback when the spec key is missing or unusable. Browsers
    and mpv-mpris never send one."""
    return _positive_track_number(
        metadata.get("xesam:trackNumber")
    ) or _positive_track_number(metadata.get("xesam:tracknumber"))


def _plan_rate_write(
    minimum: float | None, maximum: float | None, requested: float
) -> float | None:
    """The ``Rate`` to write for a requested speed, or ``None`` to refuse
    (issue #230).

    Writes only when the player publishes a real range — both bounds
    positive and ``minimum < maximum``. Firefox publishes no range and
    errors on a write; Chrome reports a fake 1/1 and ignores writes;
    Rhythmbox is fixed at 1/1 (docs/research/mpris-capabilities.md). The
    request is clamped into ``[minimum, maximum]``, so it is **never 0**:
    the spec treats ``Rate = 0`` as Pause and mpv ignores it, and a
    positive minimum floors a 0 / negative request. A non-finite request
    is refused rather than clamped.
    """
    if minimum is None or maximum is None or not minimum < maximum:
        return None
    if not math.isfinite(requested):
        return None
    return max(minimum, min(maximum, float(requested)))


# Browser bus-name families whose ``Volume`` deckd neither shows nor
# writes (#225, #229). Chrome publishes a constant 1.0 and ignores writes;
# Firefox keeps a write-only shadow value that never reflects the page, and
# a write un-mutes the tab. Chrome, Chromium and the other Chromium-based
# browsers all register ``chromium.instance<pid>``; Firefox registers
# ``firefox.instance_<id>`` (docs/research/mpris-capabilities.md).
_VOLUMELESS_PLAYERS = frozenset({"firefox", "chromium"})


def _hides_volume(row_id: str) -> bool:
    """True when the row is a browser player whose volume deckd hides:
    the bus-name suffix's first segment is ``firefox`` or ``chromium``."""
    return row_id.split(".", 1)[0] in _VOLUMELESS_PLAYERS


def _volume_percent(value: object) -> int | None:
    """MPRIS ``Volume`` (a double, 1.0 = full) as the wire's 0..100 int,
    or ``None`` when it isn't a number.

    Capped to ``[0, 100]``: VLC reports its stream volume, which can exceed
    1.0, and the wire (shared with the VLC widget) tops out at 100."""
    if not _is_number(value):
        return None
    return max(0, min(100, round(float(value) * 100)))


def _volume_target(percent: object) -> float | None:
    """A wire volume (0..100) as the MPRIS ``Volume`` to write, clamped to
    ``[0, 1]`` — mpv silently ignores an out-of-range write, and the spec
    caps it anyway. ``None`` for a missing or non-finite value, which is
    never written."""
    if not _is_number(percent):
        return None
    return max(0.0, min(1.0, float(percent) / 100))


def _is_object_path(value: object) -> bool:
    """True for a syntactically valid D-Bus object path (``/`` or
    ``/seg/seg`` with ``[A-Za-z0-9_]`` segments)."""
    if not isinstance(value, str) or not value.startswith("/"):
        return False
    if value == "/":
        return True
    return all(
        seg and all(c.isascii() and (c.isalnum() or c == "_") for c in seg)
        for seg in value[1:].split("/")
    )


# ``(member, signature, body)`` for one Player-interface seek call.
SeekPlan = tuple[str, str, list[Any]]


def _whole_us(value: object) -> int | None:
    """A non-negative integer microsecond count (``Position``,
    ``mpris:length``), or ``None``. D-Bus ``x`` / ``t`` both arrive as
    ``int``; ``bool`` is never a time."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


class _SeekTarget:
    """What a fresh ``GetAll`` says about where a player can be aimed: its
    ``Position``, its ``mpris:length`` (only when positive) and a trackid
    ``SetPosition`` will accept (an object path that isn't ``NoTrack``).
    Each is ``None`` when the player doesn't publish a usable one."""

    def __init__(self, player_props: dict[str, Any] | None) -> None:
        props = player_props or {}
        metadata = props.get("Metadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        self.position = _whole_us(props.get("Position"))
        length = _whole_us(metadata.get("mpris:length"))
        self.length = length if length else None
        trackid = metadata.get("mpris:trackid")
        self.trackid = (
            trackid if _is_object_path(trackid) and trackid != _NO_TRACK else None
        )

    def clamp(self, target_us: int) -> int:
        """``target_us`` clamped to ``[0, length]`` (just ``>= 0`` with no
        length). Rhythmbox wraps a negative position into a huge seek, and
        the spec ignores one past the end."""
        target = max(0, target_us)
        return min(self.length, target) if self.length is not None else target

    def set_position(self, target_us: int) -> SeekPlan | None:
        """``SetPosition(trackid, target)``, clamped, when the player
        publishes a positive length and a usable trackid; else ``None``.
        The trackid is sent typed ``o`` even when the player published it
        as ``s`` (Rhythmbox, Spotify): the unwrapped value is the same
        string either way."""
        if self.length is None or self.trackid is None:
            return None
        return "SetPosition", "ox", [self.trackid, self.clamp(target_us)]


def _plan_relative_seek(
    player_props: dict[str, Any] | None, offset_us: int
) -> SeekPlan:
    """Choose how to move a player by ``offset_us`` (the ±10 s skips).

    MPRIS ``Seek(offset)`` looks like the obvious call, but the browsers
    don't deliver the offset faithfully (docs/research/mpris-capabilities.md):
    Firefox caps it at 10 s and hands it to the page's ``seekforward`` /
    ``seekbackward`` handler, Chromium drops it entirely, and YouTube's
    handler ignores it and steps 5 s x playback rate. So a "10 s" button
    built on ``Seek`` moves 5 s on YouTube.

    When the player tells us where it is — a ``Position``, a positive
    ``mpris:length`` and a usable ``mpris:trackid`` — compute the target
    ourselves and send an absolute, clamped ``SetPosition``
    (:meth:`_SeekTarget.set_position`). Otherwise fall back to ``Seek``,
    the only option for live streams / unknown positions.
    """
    target = _SeekTarget(player_props)
    if target.position is not None:
        plan = target.set_position(target.position + offset_us)
        if plan is not None:
            return plan
    return "Seek", "x", [offset_us]


# :func:`_plan_absolute_seek`'s answer when the ``Seek`` fallback's target
# is where the player already is: nothing to send, and not a failure.
_ALREADY_THERE: Literal["already-there"] = "already-there"


def _plan_absolute_seek(
    player_props: dict[str, Any] | None, seconds: float
) -> SeekPlan | Literal["already-there"] | None:
    """Choose how to move a player to ``seconds`` (the scrubber, #228).

    One ``SetPosition`` to the target, clamped to ``[0, length]`` — the
    same rule and trackid handling as the ±10 s skips. A player with a
    known ``Position`` but no usable trackid (old Spotify builds publish a
    ``spotify:track:`` URI) gets ``Seek`` by the difference instead, still
    clamped.

    The difference is only as good as the ``Position`` it is taken from,
    and those same old Spotify builds report ``Position`` 0 wherever they
    are. ``Seek`` from a bogus 0 lands at the wrong place (1:30, drag to
    2:00, ``Seek(+2:00)``, 3:30), so a zero ``Position`` isn't aimed from:
    a refusal beats a wrong jump. ``SetPosition`` is absolute, so it
    doesn't care.

    Returns :data:`_ALREADY_THERE` when the ``Seek`` would be zero
    (nothing to send — and Chromium trips an internal check on
    ``Seek(0)``), and ``None`` when the player can't be aimed: a
    non-finite target, or neither a trackid + length nor a non-zero
    ``Position``.
    """
    if not _is_number(seconds):
        return None
    target = _SeekTarget(player_props)
    target_us = round(seconds * 1_000_000)
    plan = target.set_position(target_us)
    if plan is not None:
        return plan
    if not target.position:
        return None
    offset = target.clamp(target_us) - target.position
    if offset == 0:
        return _ALREADY_THERE
    return "Seek", "x", [offset]


# MPRIS protocol constants. Documented in the upstream MPRIS spec
# (https://specifications.freedesktop.org/mpris-spec/latest/) and
# stated explicitly here so the deck / protocol / client surface
# and the backend can't drift apart on a typo.
MPRIS_BUS_PREFIX = "org.mpris.MediaPlayer2"
MPRIS_OBJECT_PATH = "/org/mpris/MediaPlayer2"
ROOT_INTERFACE = "org.mpris.MediaPlayer2"
PLAYER_INTERFACE = "org.mpris.MediaPlayer2.Player"
PROPERTIES_INTERFACE = "org.freedesktop.DBus.Properties"
DBUS_INTERFACE = "org.freedesktop.DBus"
NAME_OWNER_CHANGED = "NameOwnerChanged"
PROPERTIES_CHANGED = "PropertiesChanged"
SEEKED = "Seeked"

# The MPRIS multiplexer (`playerctld`) accepts every other player's
# commands and re-dispatches them. Listing it next to the real players
# creates a duplicate row the user has no way to remove; we skip it.
# The filter is a constant set so decks / docs / tests can reference
# the same list rather than hard-coding the strings.
EXCLUDED_PLAYER_SUFFIXES = frozenset({"playerctld"})

# The state the server broadcasts once for an ``mpris.<suffix>`` row whose
# player has left the bus: ``available: false`` with every other field
# empty. A live MPRIS row is always ``available: true``, so the client reads
# this as "drop the row" (and closes its expanded player, #227). It reuses
# the existing ``media_state`` frame rather than adding a removal message.
ROW_GONE = MediaState(available=False)


def _is_mpris_bus_name(name: str) -> bool:
    """True for ``org.mpris.MediaPlayer2.<suffix>`` where ``suffix`` is a
    non-empty, ASCII-safe segment."""
    return _mpris_suffix(name) is not None


def _mpris_suffix(name: str) -> str | None:
    """Extract the row suffix (``"vlc"``, ``"spotify"``) from a bus
    name like ``org.mpris.MediaPlayer2.vlc``, or ``None`` if the
    name isn't a well-formed MPRIS row.

    A well-formed suffix is non-empty, only ASCII alphanumerics or
    ``-`` / ``_`` / ``.`` (legal in a D-Bus name), and not in
    :data:`EXCLUDED_PLAYER_SUFFIXES`. Centralising the rule here
    means :func:`_is_mpris_bus_name`, :meth:`refresh_names`, and
    the ``NameOwnerChanged`` handler agree on the same filter."""
    if not isinstance(name, str) or not name.startswith(MPRIS_BUS_PREFIX + "."):
        return None
    suffix = name[len(MPRIS_BUS_PREFIX) + 1 :]
    if not suffix:
        return None
    if not all(c.isalnum() or c in "_-." for c in suffix):
        return None
    if suffix in EXCLUDED_PLAYER_SUFFIXES:
        return None
    return suffix


def _first_body_value(message: Any) -> Any:
    """Return ``message.body[0]`` when the body is a non-empty list,
    else ``None``. Centralises the defensive shape check that the
    GetAll / ListNames / GetNameOwner replies need — dbus_fast may
    surface a None body or a missing first slot on some failure
    paths, and four call sites all need the same handling.
    """
    body = getattr(message, "body", None)
    if not body:
        return None
    return body[0]


def _unwrap(value: Any) -> Any:
    """Recursively strip ``dbus_fast`` ``Variant`` wrappers.

    ``a{sv}`` bodies (``GetAll`` replies and ``PropertiesChanged``
    ``changed`` dicts) arrive with every value boxed in a ``Variant``,
    and ``Metadata`` is a ``Variant`` wrapping a nested ``a{sv}``. The
    property mappers want plain ``str`` / ``bool`` / ``list``, so unwrap
    before they run — otherwise ``isinstance`` checks silently drop
    every field and ``status in {...}`` blows up on the unhashable
    ``Variant``. Detected by duck-typing (``.value`` + ``.signature``)
    to avoid a hard ``dbus_fast`` import on the test path.
    """
    if hasattr(value, "value") and hasattr(value, "signature"):
        return _unwrap(value.value)
    if isinstance(value, dict):
        return {k: _unwrap(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_unwrap(v) for v in value]
    return value


def _is_awaitable(value: Any) -> bool:
    """True when ``value`` can be awaited (a coroutine, task, or Future).

    Used to bridge a sync callable (the test seam) and an async one
    (the real bus path) inside ``DbusMprisBackend.refresh_names`` —
    the test passes a plain list; production rebinds the same slot to
    a coroutine that fetches via ``org.freedesktop.DBus.ListNames``."""
    return hasattr(value, "__await__")


# The set of artUrl shapes the ``/mpris/<row>/art`` proxy knows how to
# fetch (issue #57). The allowed-scheme predicate lives in
# :mod:`deckd.mpris_art` so the backend's gate and the resolver's
# dispatch can never drift apart: any URL the backend writes to its
# cache is one the resolver will fetch.
def _parse_mpris_art_url(metadata: Any) -> str | None:
    """Pull the row's ``mpris:artUrl`` out of a Metadata dict, validating
    the URL shape the proxy can serve.

    Returns the raw URL string for known shapes (``file://``,
    ``http://``, ``https://``, ``data:``) so the proxy can stream it,
    or ``None`` for missing / unknown / non-string values. The token
    is derived by :func:`deckd.media._art_token` from whatever this
    returns — ``None`` there means "no art, fall back".
    """
    if not isinstance(metadata, dict):
        return None
    value = metadata.get("mpris:artUrl")
    if not is_supported_art_url(value):
        return None
    return value


class NowPlaying(BaseModel):
    """The ``nowplaying`` widget kind (issue #50).

    Lists the MPRIS rows the daemon's :class:`MprisBackend` reports, with
    each row showing its player identity and prev / -10 s / play-pause /
    +10 s / next controls. Lives here (not in :mod:`decks`) because it's the MPRIS
    feature's own schema, not a VLC-media cousin — keeping the new model
    next to its backend seam avoids re-coupling the deck module to a
    second media source.

    Fields:

    - ``id``: the widget id (used as the deck-internal id and surfaced
      to the client so it can correlate per-row updates).
    - ``size``: the standard reflow extent, identical to every other widget
      kind (ADR-0010) — a ``[w, h]`` span or ``"full"``. Optional; a
      nowplaying widget is typically a full-surface view rendered outside
      the flow.
    - ``empty_state``: whether the cell still renders a placeholder row
      when no MPRIS player is discovered. ``show`` (default) keeps the
      chrome's icon reachable; ``hide`` collapses the cell so a deck
      that relies on the surface can drop the cell entirely.

    Row order is whatever :meth:`MprisBackend.row_ids` returns — by
    convention the order the session bus's ``ListNames`` reply reports
    them, matching GNOME Shell's quick-settings media widget. No
    per-deck knob (issue #58).
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    size: list[int] | Literal["full"] | None = None
    empty_state: NowPlayingEmptyState = "show"


class MprisCommandError(Exception):
    """A media command couldn't be delivered (issue #64).

    Raised by :meth:`DbusMprisBackend.send_command` when the target row
    vanished (the player quit between the last snapshot and the tap) or
    the player's D-Bus method rejected the call. The server turns it into
    a ``media_error`` frame for the requesting session. Unknown *commands*
    stay silent no-ops — a client never legitimately sends one, and there
    is nothing useful to retry.
    """

    def __init__(self, row_id: str, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.row_id = row_id
        self.message = message
        self.retryable = retryable


class MprisBackend(Protocol):
    """Backend seam for enumerating MPRIS rows and controlling them."""

    def row_ids(self) -> list[str]:
        ...

    def identity(self, row_id: str) -> str | None:
        """The row's cached human-readable player name (MPRIS
        ``Identity``), or ``None`` when unknown. Used to name the player
        in a ``media_error`` frame (issue #64)."""
        ...

    async def read_state(self, row_id: str) -> MediaState | None:
        ...

    async def send_command(
        self, row_id: str, command: str, value: float | None = None
    ) -> None:
        """Run a ``media_command`` on the row's player. ``value`` is the
        wire's optional number and rides only with the value-bearing
        commands: 0..100 for ``volume`` (#229), absolute seconds for
        ``seek`` (#228), the speed for ``rate`` (#230); the transport verbs
        leave it ``None``."""
        ...

    async def window_hints(self, row_id: str) -> PlayerWindowHints | None:
        """What identifies the row's desktop window — ``DesktopEntry``,
        ``Identity``, the bus owner's pid — plus MPRIS ``CanRaise``
        (issue #233). ``None`` for an unknown row."""
        ...

    def art_url(self, row_id: str) -> str | None:
        """The row's current ``mpris:artUrl`` (one of the proxy-servable
        shapes — ``file://`` / ``http(s)://`` / ``data:``), or ``None``
        when there is no art or the row is unknown (issue #57)."""
        ...

    def set_chrome_media_listener(
        self, listener: "Callable[[ChromeMediaState], None] | None"
    ) -> None:
        """Register a callback fired on the chrome-media indicator's
        boundary events (issue #47).

        The listener receives the new :class:`ChromeMediaState` snapshot
        after every ``NameOwnerChanged`` registration transition and
        after every ``PlaybackStatus`` change that crosses the
        Playing ↔ non-Playing boundary. Position / Metadata updates
        that don't flip ``playing`` do not fire the listener (debounce
        by event-type, no time window).

        ``None`` unregisters the listener. The default is no listener —
        a backend constructed without one stays quiet, so a test that
        doesn't care about chrome-media can ignore the path entirely.
        """
        ...

    def chrome_media_snapshot(self) -> ChromeMediaState:
        """Compute the current chrome-media state from the backend's
        owned-rows set and per-row cached ``playing`` flag (issue #47).

        Used for the just-connected session snapshot path: the
        broadcast loop only fires on event-type transitions, so a
        session that joins mid-lifetime would otherwise never see the
        current ``playing`` / ``available`` until the next event. The
        snapshot fills that gap with a one-shot frame based on the
        backend's current view of the bus.
        """
        ...

    def set_diagnostic_listener(
        self, listener: "Callable[[str, str | None, dict[str, Any]], None] | None"
    ) -> None:
        """Register a callback fired on every backend-internal event
        (issue #72).

        ``listener`` is invoked synchronously from the same task that
        processes the originating signal (a NameOwnerChanged /
        PropertiesChanged handler, or a method called from the
        ``send_command`` path). The arguments are
        ``(kind, row_id, data)``; ``kind`` is one of ``"player_added"``,
        ``"player_removed"``, ``"playback_changed"``,
        ``"metadata_changed"``, ``"command"``, ``"dbus_error"``,
        ``"art_error"``. ``data`` is event-specific, redacted, and
        must not contain the shared password or arbitrary URLs.

        ``None`` unregisters the listener. Default is no listener so a
        backend that doesn't care about diagnostics stays quiet.
        """
        ...


@dataclass(frozen=True)
class ChromeMediaState:
    """Chrome-icon passive-playback snapshot (issue #47).

    Wire shape: ``{available, playing, playing_count, supported}``.
    ``available`` means at least one ``org.mpris.MediaPlayer2.*`` player
    is registered on the session bus; ``playing`` is true when at least
    one is in ``PlaybackStatus == Playing``; ``playing_count`` is the
    number of players in Playing (so a future 'now playing' indicator
    has the raw count to work with — today the icon only tints on the
    boolean ``playing``).

    ``supported`` is the *structural* bit and it is not the same as
    ``available``: "no players registered right now" is a transient
    state the user can change by hitting play, while "this host has no
    session bus" (macOS — [#56](https://github.com/jonocodes/deckd/issues/56))
    never changes no matter what they do. The client needs both so it
    can say "no media players detected" in the first case and
    "unsupported on this platform" in the second, instead of telling a
    Mac user to go play something.

    Frozen so two values computed from the same inputs compare equal
    by value — the server's broadcast loop debounces against equality,
    so a frozen dataclass gives that for free.
    """

    available: bool
    playing: bool
    playing_count: int
    supported: bool = True


def compute_chrome_media(
    owned_names: list[str], states: dict[str, MediaState]
) -> ChromeMediaState:
    """Pure mapping from the backend's row set + cached states to a
    :class:`ChromeMediaState` snapshot (issue #47).

    Available reflects the owned-names set (the session bus's
    ``ListNames`` reply). Playing tally reads each owned row's cached
    ``playing`` flag — ``True`` only on a confirmed Playing. ``None``
    or missing cached states count as not-playing: the chrome icon
    must not tint on unconfirmed state.

    Centralising the rule here keeps the
    ``_emit_chrome_media`` callback on :class:`DbusMprisBackend`
    trivially testable (this function is its only logic) and gives the
    server's media pump a single function to call when it wants a
    snapshot for any reason (e.g. a late session catching up).
    """
    playing_count = 0
    for suffix in owned_names:
        state = states.get(suffix)
        if state is not None and state.playing is True:
            playing_count += 1
    return ChromeMediaState(
        available=bool(owned_names),
        playing=playing_count > 0,
        playing_count=playing_count,
    )


@dataclass
class FakeMprisBackend(MprisBackend):
    states: dict[str, MediaState]

    def __init__(self, states: dict[str, MediaState] | None = None) -> None:
        self.states = dict(states or {})
        # ``(row, command)``, or ``(row, command, value)`` when the
        # command carried a value (the scrubber's ``seek`` — #228, the
        # speed chips' ``rate`` — #230, the volume slider's ``volume`` —
        # #229).
        self.commands: list[tuple[str, str] | tuple[str, str, float]] = []
        # Synthetic artUrl table; tests that exercise the proxy inject
        # entries here. Keys are row suffixes, values are the raw URL
        # the proxy would serve (``file://…``, ``https://…``, ``data:…``).
        self.art_urls: dict[str, str] = {}
        # Diagnostic listener (issue #72). The default no-op keeps
        # tests that don't care about the diagnostic ring buffer out
        # of the wiring.
        self._diagnostic_listener: Callable[[str, str | None, dict[str, Any]], None] | None = None
        # Chrome-media listener. The real backend fires this on
        # Playing↔non-Playing boundary transitions; the fake has no
        # live bus to transition, so it never fires — but it must
        # accept the registration so ``Server`` (which wires
        # ``set_chrome_media_listener`` on whatever backend it holds,
        # server.py) doesn't ``AttributeError`` on a fake. The
        # just-connected snapshot path (``chrome_media_snapshot``) is
        # what actually lights the chrome dot for a seeded fake.
        self._chrome_media_listener: Callable[[ChromeMediaState], None] | None = None

    def row_ids(self) -> list[str]:
        return list(self.states)

    def identity(self, row_id: str) -> str | None:
        """No live bus, so fall back to a seeded state's ``app_name``
        (issue #64)."""
        state = self.states.get(row_id)
        return getattr(state, "app_name", None) if state is not None else None

    async def read_state(self, row_id: str) -> MediaState | None:
        state = self.states.get(row_id)
        if state is None:
            return None
        # Mirror the real backend: art_url rides on the same
        # MediaState so the snapshot helper sees the art flag
        # without a second lookup. ``dataclasses.replace`` keeps the
        # state frozen while letting tests inject art URLs without
        # rebuilding the whole state.
        art_url = self.art_urls.get(row_id)
        if art_url is not None and state.art_url != art_url:
            return replace(state, art_url=art_url)
        return state

    async def send_command(
        self, row_id: str, command: str, value: float | None = None
    ) -> None:
        """Record the command — ``(row, command)``, or ``(row, command,
        value)`` for a value-bearing one like the scrubber's ``seek`` or the
        speed chips' ``rate`` — and publish the same ``command`` diagnostic
        the real backend does, so the e2e can read what a tap sent from
        ``/mpris/events/recent``. A ``seek`` never moves the seeded state
        (it is shared by every e2e test); a ``rate`` write does, mirroring
        the real backend's rule (#230) so the highlighted chip follows, and
        a ``volume`` write moves a row that reports a volume (#229)."""
        data: dict[str, Any] = {"command": command}
        if value is None:
            self.commands.append((row_id, command))
        else:
            self.commands.append((row_id, command, value))
            data["value"] = value
        # Behave like a player that honours a volume write, so the seeded
        # e2e daemon round-trips a slider drag. A row that reports no
        # volume has no slider, and stays that way.
        if command == "volume":
            state = self.states.get(row_id)
            target = _volume_target(value)
            if state is not None and state.volume is not None and target is not None:
                self.states[row_id] = replace(state, volume=_volume_percent(target))
        if command == "rate" and value is not None:
            state = self.states.get(row_id)
            if state is None:
                # Like the real backend: an unknown row is a player that
                # quit (retryable, 404 over REST), not a missing range.
                raise MprisCommandError(row_id, "player disappeared")
            rate = _plan_rate_write(state.minimum_rate, state.maximum_rate, value)
            if rate is None:
                raise MprisCommandError(row_id, _NO_SPEED_CONTROL, retryable=False)
            self.states[row_id] = replace(state, rate=rate)
        self._emit_diagnostic("command", row_id, data)

    async def window_hints(self, row_id: str) -> PlayerWindowHints | None:
        """No live bus: a seeded state's ``desktop_entry`` / ``app_name``
        stand in for the root properties and its ``can_raise`` for MPRIS
        ``CanRaise`` (issue #233). No pid."""
        state = self.states.get(row_id)
        if state is None:
            return None
        return PlayerWindowHints(
            bus_suffix=row_id,
            desktop_entry=getattr(state, "desktop_entry", None),
            identity=getattr(state, "app_name", None),
            can_raise=getattr(state, "can_raise", None),
        )

    def art_url(self, row_id: str) -> str | None:
        """The row's current ``mpris:artUrl`` (one of the proxy-servable
        shapes — ``file://`` / ``http(s)://`` / ``data:``), or ``None``
        when there is no art or the row is unknown.

        Tests inject entries into :attr:`art_urls`; production uses
        :class:`DbusMprisBackend`'s implementation, which reads the
        URL the bus's most recent ``Metadata`` carried.
        """
        return self.art_urls.get(row_id)

    def chrome_media_snapshot(self) -> ChromeMediaState:
        """Snapshot the current chrome-media state (issue #47).

        Mirrors the production implementation: read every cached
        row's ``playing`` flag from the states map. ``row_ids()`` is
        the source of truth for which rows are currently on the bus,
        so a state entry for a row no longer in ``row_ids`` is
        correctly ignored by the reducer.
        """
        return compute_chrome_media(self.row_ids(), self.states)

    def set_chrome_media_listener(
        self, listener: "Callable[[ChromeMediaState], None] | None"
    ) -> None:
        self._chrome_media_listener = listener

    def set_diagnostic_listener(
        self, listener: Callable[[str, str | None, dict[str, Any]], None] | None
    ) -> None:
        self._diagnostic_listener = listener

    def _emit_diagnostic(
        self, kind: str, row_id: str | None, data: dict[str, Any]
    ) -> None:
        listener = self._diagnostic_listener
        if listener is not None:
            listener(kind, row_id, data)


# MediaState fields the seed loader accepts. Derived from the dataclass
# (rather than hand-listed) so it can't silently drift when MediaState
# gains a field, minus the internal fields a seed has no business
# setting: ``stale`` (a freshness flag the daemon owns), ``art_url``
# (resolved server-side; the client only ever sees ``art_token``) and
# ``position_sampled_at`` (a monotonic-clock stamp; a seeded position is
# sent as-is and the client extrapolates it). A key outside this set is
# a typo and fails loudly in ``build_fake_mpris`` rather than being
# silently dropped.
_SEED_FIELDS = frozenset(
    f.name for f in dataclasses.fields(MediaState)
) - {"stale", "art_url", "position_sampled_at"}


def build_fake_mpris(seed: dict[str, dict[str, Any]]) -> FakeMprisBackend:
    """Build a :class:`FakeMprisBackend` from a plain ``{row_id: {field:
    value}}`` mapping (e.g. parsed from JSON).

    The seam behind the ``DECKD_FAKE_MPRIS`` env hook (see
    ``deckd.__main__``) and a convenience for tests that want a
    pre-populated backend without hand-building :class:`MediaState`
    objects. Each inner dict is validated against :data:`_SEED_FIELDS`
    and defaulted to ``available=True`` so the common "a player is
    present and playing" seed is a two-key dict. Unknown keys raise
    ``ValueError`` so a typo fails loudly instead of vanishing.
    """
    states: dict[str, MediaState] = {}
    for row_id, fields in seed.items():
        unknown = set(fields) - _SEED_FIELDS
        if unknown:
            raise ValueError(
                f"fake-mpris seed row {row_id!r} has unknown field(s) "
                f"{sorted(unknown)}; allowed: {sorted(_SEED_FIELDS)}"
            )
        states[row_id] = MediaState(available=fields.get("available", True), **{
            k: v for k, v in fields.items() if k != "available"
        })
    return FakeMprisBackend(states)


class DbusMprisBackend(MprisBackend):
    """Real-session-bus MPRIS backend (issue #52).

    Connects to the session bus via ``dbus_fast.aio.MessageBus``,
    enumerates ``org.mpris.MediaPlayer2.*`` players, subscribes to
    ``NameOwnerChanged`` / ``PropertiesChanged`` so rows appear /
    disappear as players start and stop, and translates browser
    commands (``play-pause`` / ``next`` / ``previous``, and
    ``seek-back`` / ``seek-forward`` as ``Seek``) into D-Bus
    method calls on the right player.

    The class is constructed empty; :meth:`start` does the connect /
    enumerate / subscribe work, and :meth:`stop` tears it down. A
    no-decks-use-it factory :func:`connect_mpris_backend` returns
    ``None`` so a daemon whose decks don't include ``nowplaying``
    doesn't even open the bus.

    The bus surface is plugged through ``bus_factory`` so tests can
    swap in a fake without standing up a real session bus. The fake
    used in :mod:`tests.test_mpris_dbus` records every method call
    and lets the test push synthetic NameOwnerChanged /
    PropertiesChanged signals into the backend's handlers.
    """

    def __init__(
        self,
        bus_factory: "Callable[[BusType], MessageBus] | None" = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._bus_factory = bus_factory
        self._bus: MessageBus | None = None
        # Monotonic clock for ``MediaState.position_sampled_at`` and the
        # resync poll (issue #226); injectable so tests can wind it.
        self._clock = clock
        # Rows whose ``Position`` must be re-read on the next
        # ``read_state``: a playback / metadata / rate change, a
        # ``Seeked`` without a usable payload, or a command we sent.
        self._position_dirty: set[str] = set()
        # Row -> when its ``Position`` was last read (or the read
        # failed). Drives the ``POSITION_RESYNC_SECONDS`` poll for
        # playing rows; a failed read waits out the same interval rather
        # than retrying every pump tick.
        self._position_checked_at: dict[str, float] = {}
        # Rows whose cache entry was started by a ``PropertiesChanged``
        # before any ``GetAll``: it holds only what the signal carried (no
        # ``Volume``, ``CanSeek``, ``Rate``...), so the next ``read_state``
        # does the full read instead of answering from it.
        self._needs_full_read: set[str] = set()
        # Row -> its track's last known length, carried across a
        # ``Metadata`` that drops it for the same track (#243, see
        # :class:`_TrackLength`). While carried, a ``Position`` of 0 is
        # unknown and the cached anchor keeps extrapolating.
        self._track_lengths: dict[str, _TrackLength] = {}
        # Row -> when its last ``Seeked`` arrived (clock time). A dropped
        # length only starts a carry right after one (#243).
        self._seeked_at: dict[str, float] = {}
        # Owned MPRIS row suffixes in bus-discovery order — i.e. the
        # order :meth:`refresh_names` last saw on the session bus's
        # ``ListNames`` reply (matching GNOME Shell, issue #58). The
        # set is bounded by the number of MPRIS players on the bus
        # (a handful), so list ops are fine; ``list`` is the right
        # shape because we need stable iteration order, not O(1)
        # membership.
        self._owned_names: list[str] = []
        # Maps a row suffix (``vlc``) to the unique-name
        # (``":1.42"``) it last saw on the bus. Used to translate
        # ``PropertiesChanged.sender`` (a unique name) back into a
        # row id; updated on every ``NameOwnerChanged`` so a handoff
        # routes future signals to the right row.
        self._owners: dict[str, str] = {}
        self._states: dict[str, MediaState] = {}
        # Row suffix -> the player's root-interface ``Identity`` string
        # (or ``None`` when it has none / the read failed). Identity is
        # stable for a bus name, so it's fetched once on first read and
        # reused — a key absent from the dict means "not fetched yet".
        self._identities: dict[str, str | None] = {}
        # Row suffix -> the rest of the root interface we use (#233):
        # ``DesktopEntry`` and ``CanRaise``. Filled by the same one-off
        # root ``GetAll`` as ``_identities`` and dropped with it.
        self._root_props: dict[str, _RootProps] = {}
        # Row suffix -> the bus name owner's pid, from
        # ``GetConnectionUnixProcessID`` (``None`` when the bus wouldn't
        # say). Read lazily, the first time a raise needs it.
        self._pids: dict[str, int | None] = {}
        # ``list_names`` rebinds once ``start()`` has a live bus to a
        # coroutine that fetches via ``org.freedesktop.DBus.ListNames``;
        # tests override it to return a synchronous fixture list so
        # they don't need an event loop or a real daemon bus. Both
        # shapes (awaitable or plain list) are awaited by
        # :meth:`refresh_names` via ``_is_awaitable``.
        self.list_names: Callable[[], Any] = lambda: []
        # Chrome-media passive indicator listener (issue #47). The
        # server wires its broadcast loop in here so the chrome icon
        # tints on ``NameOwnerChanged`` registration transitions and
        # on ``PlaybackStatus`` boundary crossings. ``None`` keeps the
        # backend quiet — a backend constructed without a listener
        # still works, so tests that don't exercise chrome-media can
        # leave the slot empty.
        self._chrome_media_listener: Callable[[ChromeMediaState], None] | None = None

    def set_chrome_media_listener(
        self, listener: Callable[[ChromeMediaState], None] | None
    ) -> None:
        self._chrome_media_listener = listener

    def set_diagnostic_listener(
        self, listener: Callable[[str, str | None, dict[str, Any]], None] | None
    ) -> None:
        # Issue #72: the daemon's diagnostics module listens for
        # player-add/remove/playback/metadata transitions and writes
        # them to a bounded ring buffer the ``/mpris/events/recent``
        # endpoint exposes. ``None`` unregisters (tests that don't
        # exercise the path stay quiet).
        self._diagnostic_listener = listener

    def _emit_diagnostic(
        self, kind: str, row_id: str | None, data: dict[str, Any]
    ) -> None:
        listener = getattr(self, "_diagnostic_listener", None)
        if listener is not None:
            listener(kind, row_id, data)

    def _emit_chrome_media(self) -> None:
        """Snapshot the chrome-media state and fire the listener.

        Called from the two event sites the issue names:
        ``NameOwnerChanged`` registration transitions (every one —
        registration and unregistration both count, since ``available``
        changes either way) and ``PlaybackStatus`` boundary crossings.
        Position / Metadata updates that don't flip ``playing`` skip
        this path entirely; the listener isn't called, so no frame is
        produced.
        """
        listener = self._chrome_media_listener
        if listener is None:
            return
        listener(compute_chrome_media(self._owned_names, self._states))

    def row_ids(self) -> list[str]:
        # The single source of truth for the row order the browser
        # surfaces. Reflects whatever ``refresh_names`` last observed
        # on the session bus (typically == ``ListNames`` reply order,
        # matching GNOME Shell — issue #58). Returns a copy so callers
        # can iterate without worrying about concurrent mutation from
        # ``NameOwnerChanged`` handlers.
        return list(self._owned_names)

    async def start(self) -> None:
        """Connect to the session bus, enumerate, and subscribe.

        Idempotent: a second call without an intervening :meth:`stop`
        is a no-op so the server's :meth:`start_media_pump` path can
        call it freely without tracking first-start state.
        """
        if self._bus is not None:
            return
        factory = self._bus_factory
        if factory is None:  # pragma: no cover -- guarded by factory caller
            raise RuntimeError("DbusMprisBackend requires a bus_factory")
        from dbus_fast import BusType

        self._bus = factory(BusType.SESSION)
        await self._bus.connect()
        # Install match rules BEFORE we subscribe so the bus daemon
        # actually delivers the signals we care about. ``AddMatch``
        # is the standard D-Bus mechanism; without it, the registry
        # never pushes ``NameOwnerChanged`` or
        # ``PropertiesChanged`` to this connection, and the add_message_handler
        # we register below would never see them in production.
        await self._add_match(
            "type='signal',sender='org.freedesktop.DBus',"
            "interface='org.freedesktop.DBus',member='NameOwnerChanged'"
        )
        await self._add_match(
            "type='signal',interface='org.freedesktop.DBus.Properties',"
            "member='PropertiesChanged',arg0namespace='org.mpris'"
        )
        # ``Seeked`` is the only change signal ``Position`` has (#226).
        await self._add_match(
            f"type='signal',interface='{PLAYER_INTERFACE}',"
            f"member='{SEEKED}',path='{MPRIS_OBJECT_PATH}'"
        )
        self._override_list_names_from_bus()
        await self.refresh_names()
        self._bus.add_message_handler(self._on_message)
        # Discover the unique-name owner of every row so subsequent
        # ``PropertiesChanged`` signals can be routed to the right
        # row. ``GetNameOwner`` is cheap (it's a registry lookup); a
        # second pass on the same list would be redundant.
        await self._populate_owners()

    async def stop(self) -> None:
        """Disconnect from the session bus.

        Safe to call without a prior :meth:`start` (test cleanup
        paths fire this unconditionally).
        """
        if self._bus is not None:
            self._bus.disconnect()
            self._bus = None
        self._owned_names = []
        self._owners = {}
        self._states = {}
        self._identities = {}
        self._root_props = {}
        self._pids = {}
        self._position_dirty = set()
        self._position_checked_at = {}
        self._needs_full_read = set()
        self._track_lengths = {}
        self._seeked_at = {}

    def _forget_row(self, row_id: str) -> None:
        """Drop every per-row cache entry for a player that left the bus
        (or handed its name to a new owner)."""
        self._owners.pop(row_id, None)
        self._states.pop(row_id, None)
        self._identities.pop(row_id, None)
        self._root_props.pop(row_id, None)
        self._pids.pop(row_id, None)
        self._position_dirty.discard(row_id)
        self._position_checked_at.pop(row_id, None)
        self._needs_full_read.discard(row_id)
        self._track_lengths.pop(row_id, None)
        self._seeked_at.pop(row_id, None)

    def _override_list_names_from_bus(self) -> None:
        """Bind ``list_names`` to the bus-backed ``ListNames`` caller.

        The real path uses ``org.freedesktop.DBus.ListNames`` to fetch
        every owned bus name on every refresh. Tests leave the
        default ``list_names`` in place and inject values directly;
        both shapes (sync list-returning and async coroutine-returning) are
        awaited by :meth:`refresh_names`.
        """

        async def _impl() -> list[str]:
            assert self._bus is not None
            from dbus_fast.message import Message

            reply = await self._bus.call(
                Message(
                    destination=DBUS_INTERFACE,
                    path="/org/freedesktop/DBus",
                    interface=DBUS_INTERFACE,
                    member="ListNames",
                )
            )
            inner = _first_body_value(reply)
            if not isinstance(inner, list):
                return []
            return [n for n in inner if isinstance(n, str)]

        self.list_names = _impl  # type: ignore[assignment]  # bridge sync/async at runtime; see _is_awaitable in refresh_names

    async def refresh_names(self) -> None:
        """Re-read the bus-name registry and reconcile ``_owned_names``.

        Called on startup and after every ``NameOwnerChanged`` signal —
        the bus's list of owned ``org.mpris.MediaPlayer2.*`` names
        changes whenever a player comes or goes. Filtering happens
        here; the fake and the real bus both go through this single
        path so the row set is identical in both shapes.

        The list preserves the ``ListNames`` reply order: ``row_ids``
        then returns the same order GNOME Shell's quick-settings
        media widget surfaces, so the two read identically end-to-end
        on the same session bus. Duplicates the bus might publish are
        collapsed to first occurrence — issue #58.
        """
        result = self.list_names()
        if _is_awaitable(result):
            result = await result  # type: ignore[misc]
        new_names: list[str] = []
        seen: set[str] = set()
        for n in result:
            suffix = _mpris_suffix(n)
            if suffix is None or suffix in seen:
                continue
            seen.add(suffix)
            new_names.append(suffix)
        self._owned_names = new_names
        # Drop cached state and stale owner mappings for players
        # that disappeared so the next ``read_state`` repopulates
        # them cleanly.
        self._states = {k: v for k, v in self._states.items() if k in self._owned_names}
        self._owners = {k: v for k, v in self._owners.items() if k in self._owned_names}
        self._identities = {
            k: v for k, v in self._identities.items() if k in self._owned_names
        }
        self._root_props = {
            k: v for k, v in self._root_props.items() if k in self._owned_names
        }
        self._pids = {k: v for k, v in self._pids.items() if k in self._owned_names}
        self._position_dirty &= set(self._owned_names)
        self._needs_full_read &= set(self._owned_names)
        self._position_checked_at = {
            k: v for k, v in self._position_checked_at.items() if k in self._owned_names
        }

    async def _populate_owners(self) -> None:
        """Populate ``_owners`` for every owned row via ``GetNameOwner``.

        ``PropertiesChanged`` signals arrive from the player's unique
        name (``:1.N``), not the bus name, so we have to learn the
        mapping once on startup.
        """
        if not self._bus:
            return
        from dbus_fast.message import Message

        suffixes = list(self._owned_names)
        for suffix in suffixes:
            try:
                reply = await self._bus.call(
                    Message(
                        destination=DBUS_INTERFACE,
                        path="/org/freedesktop/DBus",
                        interface=DBUS_INTERFACE,
                        member="GetNameOwner",
                        signature="s",
                        body=[f"{MPRIS_BUS_PREFIX}.{suffix}"],
                    )
                )
            except Exception as exc:
                log.debug("GetNameOwner for %s failed: %s", suffix, exc)
                continue
            if reply is None or reply.body is None:
                continue
            owner = _first_body_value(reply)
            if isinstance(owner, str) and owner:
                self._owners[suffix] = owner

    async def _add_match(self, rule: str) -> None:
        """Install a D-Bus ``AddMatch`` rule on the bus connection.

        ``dbus_fast`` registers ``NameOwnerChanged`` automatically
        when its high-level proxy is constructed (the
        ``_name_owner_match_rule`` member), but it does not by default
        install our ``PropertiesChanged`` rule, and the bus daemon
        only delivers signals to clients whose match rules match the
        signal — so without these calls, the production backend
        receives nothing.
        """
        if not self._bus:
            return
        from dbus_fast import MessageType
        from dbus_fast.message import Message

        try:
            reply = await self._bus.call(
                Message(
                    destination=DBUS_INTERFACE,
                    path="/org/freedesktop/DBus",
                    interface=DBUS_INTERFACE,
                    member="AddMatch",
                    signature="s",
                    body=[rule],
                )
            )
        except Exception as exc:
            log.warning("AddMatch %r failed: %s", rule, exc)
            self._emit_diagnostic(
                "dbus_error", None, {"op": "AddMatch", "error": repr(exc)}
            )
            return
        if reply is not None and reply.message_type == MessageType.ERROR:
            log.warning(
                "AddMatch %r returned error: %s", rule, getattr(reply, "body", None)
            )
            self._emit_diagnostic(
                "dbus_error",
                None,
                {"op": "AddMatch", "error": getattr(reply, "body", None)},
            )

    def _on_message(self, message: Any) -> None:
        """Bus-side message handler.

        dbus_fast delivers every inbound D-Bus message to every
        registered handler — including ``METHOD_RETURN`` replies we
        made (which are routed back to the originating ``call`` via
        serial matching and are best ignored here). For signals
        (``message_type == SIGNAL``), we react to the two subscriptions
        the issue's acceptance criteria require: ``NameOwnerChanged``
        and ``PropertiesChanged``.
        """
        from dbus_fast import MessageType

        if getattr(message, "message_type", None) != MessageType.SIGNAL:
            return
        if (
            message.member == NAME_OWNER_CHANGED
            and message.interface == DBUS_INTERFACE
        ):
            self._handle_name_owner_changed(message)
        elif (
            message.member == PROPERTIES_CHANGED
            and message.interface == PROPERTIES_INTERFACE
        ):
            self._handle_properties_changed(message)
        elif message.member == SEEKED and message.interface == PLAYER_INTERFACE:
            self._handle_seeked(message)

    def _row_for_sender(self, sender: object) -> str | None:
        """Map a signal's unique-name sender (``:1.42``) back to its row.

        Reverses the owner map per signal rather than keeping a reverse
        index — it's bounded by the number of MPRIS players (a handful)."""
        if not isinstance(sender, str):
            return None
        for row_id, owner in self._owners.items():
            if owner == sender:
                return row_id
        return None

    def _observe_track(self, row_id: str, metadata: object) -> _TrackLength:
        """Feed a ``Metadata`` dict (from a ``GetAll``, a signal or a seek
        probe) through the row's length memory (#243) and return it."""
        previous = self._track_lengths.get(row_id)
        seeked_at = self._seeked_at.get(row_id)
        after_seek = (
            seeked_at is not None
            and self._clock() - seeked_at <= CARRY_AFTER_SEEK_SECONDS
        )
        memory = _TrackLength.observe(
            previous,
            metadata if isinstance(metadata, dict) else {},
            after_seek=after_seek,
        )
        if memory.carried and not (previous is not None and previous.carried):
            log.debug(
                "MPRIS %s dropped mpris:length for the same track; carrying %ss",
                row_id,
                memory.duration,
            )
        self._track_lengths[row_id] = memory
        return memory

    def _carrying_length(self, row_id: str) -> bool:
        """True while the row's length is carried (#243), i.e. its
        ``Position`` of 0 means "unknown"."""
        memory = self._track_lengths.get(row_id)
        return memory is not None and memory.carried

    def _end_carry_at_track_end(self, row_id: str, state: MediaState) -> MediaState:
        """Backstop for a wrong carry (#243): a track can't play past its
        end, so once the extrapolated playhead reaches the carried length
        the drop is believed after all. The length goes, and a
        ``Position`` re-read is queued, taken at face value from now on."""
        memory = self._track_lengths.get(row_id)
        if memory is None or not memory.carried or memory.duration is None:
            return state
        position = position_at(state, self._clock())
        if position is None or position < memory.duration:
            return state
        log.debug(
            "MPRIS %s played to the end of a carried %ss; believing the drop",
            row_id,
            memory.duration,
        )
        self._track_lengths[row_id] = _TrackLength(memory.identity, None)
        state = dataclasses.replace(state, duration=None)
        self._states[row_id] = state
        self._position_dirty.add(row_id)
        return state

    def _with_carried_length(
        self, row_id: str, props: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        """A seek probe's ``GetAll`` with the carried length put back (#243).

        While the row's length is carried, the probe reads no
        ``mpris:length`` and ``Position`` 0, so the ±10 s skips would fall
        back to ``Seek(offset)`` (YouTube steps 5 s × speed, #224) and the
        scrubber would refuse. Instead the probe gets the carried length,
        and a ``Position`` of 0 is replaced by the cached anchor
        extrapolated to now (dropped when there's no anchor, so a skip
        falls back rather than aiming from 0). A non-zero ``Position`` is a
        real sample and is kept. The probe's ``Metadata`` also feeds the
        memory, so a track change it reveals ends the carry.
        """
        if props is None:
            return None
        metadata = props.get("Metadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        memory = self._observe_track(row_id, metadata)
        if not memory.carried:
            return props
        aimed = {**props, "Metadata": {**metadata, "mpris:length": memory.length_us}}
        if _whole_us(props.get("Position")) == 0:
            cached = self._states.get(row_id)
            position = position_at(cached, self._clock()) if cached is not None else None
            if position is None:
                aimed.pop("Position", None)
            else:
                aimed["Position"] = round(position * 1_000_000)
        return aimed

    def _handle_seeked(self, message: Any) -> None:
        """``Seeked(x position)``: resync the row's playhead (issue #226).

        Treated as "resync now", not "the user seeked" — browsers fire it
        on play / pause and rate changes too. The payload is microsecond-
        accurate where Firefox and Rhythmbox truncate ``Position`` to whole
        seconds, so a usable one is taken as a fresh sample on the spot;
        anything else queues a ``Position`` re-read instead.

        It is trusted even while a dropped length is being carried (#243,
        :class:`_TrackLength`), 0 included: in Firefox's post-seek sequence
        ``Seeked`` is the one signal with the right position (it's
        ``Get(Position)`` that reads 0), and a seek to the start really
        does report ``Seeked(0)``.
        """
        row_id = self._row_for_sender(getattr(message, "sender", None))
        if row_id is None:
            return
        now = self._clock()
        # The fingerprint of Firefox's post-seek length drop (#243).
        self._seeked_at[row_id] = now
        body = message.body or []
        position = _position_seconds(_unwrap(body[0])) if body else None
        cached = self._states.get(row_id)
        if position is None or cached is None:
            self._position_dirty.add(row_id)
            return
        self._states[row_id] = dataclasses.replace(
            cached, position=position, position_sampled_at=now
        )
        self._position_dirty.discard(row_id)
        self._position_checked_at[row_id] = now

    def _handle_name_owner_changed(self, message: Any) -> None:
        # ``NameOwnerChanged`` body is ``(name, old_owner, new_owner)``.
        # ``old_owner`` empty + ``new_owner`` non-empty -> a name
        # appeared; the reverse -> disappeared; both set -> a name was
        # handed off (old owner left, new owner took it). Issue #52
        # spec calls for treat-rename-as-remove-then-add: clear the
        # row's owner and cache, then re-add it for the new owner. A
        # brief row-blip between the two is the spec's intent — the
        # the browser reflects what the bus is publishing, and the
        # next ``read_state`` poll fills the new owner's cache.
        body = message.body or []
        if len(body) < 3:
            return
        name = body[0]
        old_owner = body[1]
        new_owner = body[2]
        suffix = _mpris_suffix(name)
        if suffix is None:
            return
        log.debug(
            "NameOwnerChanged %s: %s -> %s",
            name,
            old_owner or "<none>",
            new_owner or "<none>",
        )
        # Phase 1: drop the old owner (always — issue #52 says even a
        # pure-add goes through a remove-and-add so the row's metadata
        # is rebuilt cleanly under the new owner).
        if old_owner:
            if suffix in self._owned_names:
                self._owned_names.remove(suffix)
            self._forget_row(suffix)
        # Phase 2: re-add the new owner (no-op on a pure removal
        # where ``new_owner`` is the empty string). Append to the tail
        # so the row's position in ``row_ids`` reflects when it last
        # appeared on the bus — matching GNOME Shell's quick-settings
        # widget (issue #58).
        if new_owner and suffix not in self._owned_names:
            self._owned_names.append(suffix)
            self._owners[suffix] = new_owner
            self._emit_diagnostic("player_added", suffix, {"owner": new_owner})
        elif old_owner and suffix in self._owned_names:
            # Pure remove (no re-add); the else branch above only
            # covers the re-add case, so a true removal still needs
            # its event.
            self._emit_diagnostic(
                "player_removed", suffix, {"old_owner": old_owner}
            )
        elif new_owner and suffix in self._owned_names:
            # Handoff: same suffix, new owner. Counts as a player
            # change for the diagnostic timeline even though the
            # chrome-media debounce is intentionally quiet on it.
            self._emit_diagnostic(
                "player_added",
                suffix,
                {"owner": new_owner, "handoff": True},
            )
        # Issue #47: every ``NameOwnerChanged`` registration transition
        # (registration, unregistration, handoff) flips the chrome icon's
        # ``available`` bit, so emit regardless of direction.
        self._emit_chrome_media()

    def _handle_properties_changed(self, message: Any) -> None:
        # ``PropertiesChanged`` body is ``(interface, changed,
        # invalidated)``. Only the Player interface matters — the
        # root ``org.mpris.MediaPlayer2`` interface doesn't carry
        # playback state.
        body = message.body or []
        if len(body) < 2 or body[0] != PLAYER_INTERFACE:
            return
        changed = _unwrap(body[1] or {})
        row_id = self._row_for_sender(getattr(message, "sender", None))
        if row_id is None or not isinstance(changed, dict):
            return
        if _POSITION_RESYNC_TRIGGERS & changed.keys():
            # ``Position`` itself never signals (#226): a new track, a
            # play / pause or a speed change re-reads it on the next read.
            self._position_dirty.add(row_id)
        previous = self._states.get(row_id)
        if previous is None:
            # First word from a player the pump hasn't read yet (it can
            # signal on play before the first 1 Hz tick). Keep what the
            # signal says, but the entry is partial: have the next
            # ``read_state`` fill it with a ``GetAll``.
            previous = MediaState(available=True, stale=False)
            self._needs_full_read.add(row_id)
        # Capture the prior ``playing`` flag before merging
        # the new ``changed`` dict — the chrome-media
        # debounce rule fires only on the boundary crossing,
        # so a Position-only or Metadata-only update (which
        # never touches ``playing``) must not emit (issue #47).
        previous_playing = previous.playing is True
        # ``_apply_properties_changed`` updates ``art_token`` and
        # ``art_url`` together from the signal's ``Metadata`` (or
        # preserves the previous values if Metadata is absent) —
        # so the proxy's URL always tracks the state cache, no
        # second cache to keep in sync (issue #57).
        now = self._clock()
        merged = _apply_properties_changed(
            previous, changed, now=now, hide_volume=_hides_volume(row_id)
        )
        if "Metadata" in changed:
            memory = self._observe_track(row_id, changed["Metadata"])
            if memory.carried:
                # Same track, length dropped: keep it (#243).
                merged = dataclasses.replace(merged, duration=memory.duration)
        if (
            _position_seconds(changed.get("Position")) == 0
            and self._carrying_length(row_id)
        ):
            # An (off-spec) signalled ``Position`` of 0 while the length
            # is carried is unknown, not 0: keep the previous anchor.
            anchor = position_at(previous, now)
            merged = dataclasses.replace(
                merged,
                position=anchor,
                position_sampled_at=now if anchor is not None else None,
            )
        self._states[row_id] = merged
        next_playing = self._states[row_id].playing is True
        # Issue #47 chrome-media debounce: emit on every flip of
        # the boolean ``playing`` flag the icon's tint depends
        # on. The spec's literal wording covers Paused → Stopped
        # transitions too, but a Stopped state still maps to
        # ``playing=False`` — the icon's tint doesn't change,
        # so firing a frame for the indicator would be a no-op
        # on the client. We emit only on the Playing ↔
        # non-Playing boundary, which matches the icon's
        # observable behaviour and keeps the wire quiet.
        if previous_playing != next_playing:
            self._emit_chrome_media()
            self._emit_diagnostic(
                "playback_changed",
                row_id,
                {"playing": self._states[row_id].playing},
            )
        elif "Metadata" in changed:
            # Track metadata transitions separately so the
            # diagnostic timeline reflects track skips without
            # duplicating chrome-media frames.
            self._emit_diagnostic(
                "metadata_changed",
                row_id,
                {
                    "title": self._states[row_id].title,
                    "artist": self._states[row_id].artist,
                },
            )

    async def read_state(self, row_id: str) -> MediaState | None:
        """Pull the row's :class:`MediaState`.

        A fresh :class:`MediaState` is fetched via ``Properties.GetAll``
        on every call; the v1 browser polls at 1Hz and the Properties
        round-trip is cheap. The cache fills in opportunistically from
        :class:`PropertiesChanged` signals and is consulted first so the
        cache-hit path is observable in tests (issue #52's signaling
        layer requires that ``read_state`` return the cached state
        without re-issuing GetAll when a signal arrived after the
        cache was populated).

        ``Position`` is the exception (issue #226): it never signals, so
        a cache hit re-reads it first when a change queued a resync or,
        for a playing row, every ``POSITION_RESYNC_SECONDS``. The media
        pump's 1 Hz ``read_state`` is the poll — there is no separate
        task to start or cancel.

        Unknown rows return ``None`` so the pump loop can skip them
        without surfacing a malformed destination on the wire.
        """
        if row_id not in self._owned_names or self._bus is None:
            return None
        app_name = await self._read_identity(row_id)
        desktop_entry = self._root_props.get(row_id, _NO_ROOT_PROPS).desktop_entry
        cached = self._states.get(row_id)
        if cached is not None and row_id not in self._needs_full_read:
            # A signal-populated cache entry carries no app_name (the
            # Player interface doesn't expose Identity); stamp the cached
            # root-interface value on so the row header stays populated.
            # ``DesktopEntry`` is a root property too (#233).
            stamped = dataclasses.replace(
                cached,
                app_name=app_name,
                desktop_entry=desktop_entry or cached.desktop_entry,
            )
            if stamped != cached:
                cached = stamped
                self._states[row_id] = cached
            cached = self._end_carry_at_track_end(row_id, cached)
            if self._position_due(row_id, cached):
                cached = await self._resync_position(row_id, cached)
            return cached
        from dbus_fast.message import Message

        reply = await self._bus.call(
            Message(
                destination=f"{MPRIS_BUS_PREFIX}.{row_id}",
                path=MPRIS_OBJECT_PATH,
                interface=PROPERTIES_INTERFACE,
                member="GetAll",
                signature="s",
                body=[PLAYER_INTERFACE],
            )
        )
        if reply is None or reply.body is None:
            return None
        inner = _unwrap(_first_body_value(reply))
        now = self._clock()
        state, art_url = _properties_to_state(
            inner if isinstance(inner, dict) else {},
            now=now,
            hide_volume=_hides_volume(row_id),
        )
        state = dataclasses.replace(
            state,
            app_name=app_name,
            desktop_entry=desktop_entry or state.desktop_entry,
        )
        props = inner if isinstance(inner, dict) else {}
        memory = self._observe_track(row_id, props.get("Metadata"))
        if memory.carried:
            # Same track, length dropped (#243): keep the length, and read
            # a ``Position`` of 0 as unknown — carry the cached anchor on.
            state = dataclasses.replace(state, duration=memory.duration)
            if state.position == 0:
                previous = self._states.get(row_id)
                anchor = position_at(previous, now) if previous is not None else None
                state = dataclasses.replace(
                    state,
                    position=anchor,
                    position_sampled_at=now if anchor is not None else None,
                )
        # ``art_url`` is already on the state from
        # ``_properties_to_state``; cache the state itself so the
        # proxy can read the URL from the same source the client
        # reads its token (no second cache to drift out of sync —
        # issue #57).
        self._states[row_id] = state
        self._needs_full_read.discard(row_id)
        # The GetAll carried a fresh ``Position``: that is the resync.
        self._position_dirty.discard(row_id)
        self._position_checked_at[row_id] = now
        return state

    def _position_due(self, row_id: str, state: MediaState) -> bool:
        """Whether ``read_state`` should re-read the row's ``Position``
        before answering (issue #226): a change queued one, or the row is
        playing and ``POSITION_RESYNC_SECONDS`` have passed since the last
        read. Paused rows are frozen, so they are never polled."""
        if row_id in self._position_dirty:
            return True
        if state.playing is not True:
            return False
        checked = self._position_checked_at.get(row_id)
        return checked is None or self._clock() - checked >= POSITION_RESYNC_SECONDS

    async def _resync_position(
        self, row_id: str, state: MediaState
    ) -> MediaState | None:
        """Re-read ``Position`` and cache it as a fresh sample.

        ``Properties.Get`` rather than a whole ``GetAll``: everything
        else on the Player interface signals its changes. A failed or
        malformed read leaves the position unknown — a stale sample would
        keep extrapolating from the wrong place — and waits out the poll
        interval before trying again.

        The read is a round trip, and the bus reader keeps running while
        it is in flight: a ``PropertiesChanged`` (a track change), a
        ``Seeked`` or a ``NameOwnerChanged`` can land before the reply.
        So the position is merged into the cache entry as it stands
        *after* the await, never written back over the ``state`` snapshot
        it started from. If the row left (or changed owner) meanwhile,
        nothing is written and ``None`` is returned, like any unknown row.
        """
        owner = self._owners.get(row_id)
        self._position_dirty.discard(row_id)
        position = await self._read_position(row_id)
        current = self._states.get(row_id)
        if (
            current is None
            or row_id not in self._owned_names
            or self._owners.get(row_id) != owner
        ):
            return None
        now = self._clock()
        self._position_checked_at[row_id] = now
        if (position is None or position == 0) and self._carrying_length(row_id):
            # The player lost its position state along with the length
            # (#243, Firefox after a seek): 0 is unknown, so the cached
            # anchor (the ``Seeked`` value or the last non-zero read)
            # keeps extrapolating. A failed read (timeout, error) is no
            # better: dropping the anchor would leave every later 0 read
            # with nothing to keep, and the playhead lost until the carry
            # ends.
            return current
        if position is None and current.position_sampled_at != state.position_sampled_at:
            # The read failed, but a signal (``Seeked``) sampled the
            # playhead while it was in flight — that sample is good.
            return current
        current = dataclasses.replace(
            current,
            position=position,
            position_sampled_at=now if position is not None else None,
        )
        self._states[row_id] = current
        return current

    async def _read_position(self, row_id: str) -> float | None:
        """``Properties.Get(Player, "Position")`` in seconds, or ``None``."""
        return _position_seconds(await self._get_player_property(row_id, "Position"))

    async def _get_player_property(self, row_id: str, name: str) -> Any:
        """``Properties.Get(Player, name)``, unwrapped, or ``None`` when the
        read fails, errors or times out (``POSITION_READ_TIMEOUT_SECONDS``:
        a player that owns its name but never answers must not stall the
        caller)."""
        if self._bus is None:
            return None
        from dbus_fast import MessageType
        from dbus_fast.message import Message

        try:
            reply = await asyncio.wait_for(
                self._bus.call(
                    Message(
                        destination=f"{MPRIS_BUS_PREFIX}.{row_id}",
                        path=MPRIS_OBJECT_PATH,
                        interface=PROPERTIES_INTERFACE,
                        member="Get",
                        signature="ss",
                        body=[PLAYER_INTERFACE, name],
                    )
                ),
                timeout=POSITION_READ_TIMEOUT_SECONDS,
            )
        except Exception as exc:  # includes TimeoutError
            log.debug("MPRIS %s read on %s failed: %s", name, row_id, exc)
            return None
        if reply is None or getattr(reply, "message_type", None) == MessageType.ERROR:
            return None
        return _unwrap(_first_body_value(reply))

    async def _set_volume(self, row_id: str, value: float | None) -> None:
        """Write the row's ``Volume`` from a wire value (0..100), then read
        it back (issue #229).

        Browser rows are refused outright (:func:`_hides_volume`): a
        Firefox write un-mutes the tab and Chrome ignores it, and the
        client has no slider for them anyway. A missing or non-finite value
        is a no-op. The write is ``Properties.Set(Player, "Volume", d)``
        clamped to ``[0, 1]``.

        Success is not trusted: several players reply OK and do nothing,
        so the cache takes whatever a fresh ``Get(Volume)`` returns, and
        the next media-pump tick sends it. A failed read-back leaves the
        cached value alone — the write itself went through, and the
        player's own ``PropertiesChanged`` will correct it.
        """
        if _hides_volume(row_id):
            log.debug("MPRIS volume write to browser row %s refused", row_id)
            return
        target = _volume_target(value)
        if target is None:
            return
        from dbus_fast.message import Message
        from dbus_fast.signature import Variant

        await self._call_player(
            row_id,
            "volume",
            Message(
                destination=f"{MPRIS_BUS_PREFIX}.{row_id}",
                path=MPRIS_OBJECT_PATH,
                interface=PROPERTIES_INTERFACE,
                member="Set",
                signature="ssv",
                body=[PLAYER_INTERFACE, "Volume", Variant("d", target)],
            ),
        )
        owner = self._owners.get(row_id)
        volume = _volume_percent(await self._get_player_property(row_id, "Volume"))
        current = self._states.get(row_id)
        if (
            volume is not None
            and current is not None
            and row_id in self._owned_names
            and self._owners.get(row_id) == owner
            and current.volume != volume
        ):
            # Merged into the cache as it stands *after* the await, like
            # the Position re-read: a signal may have landed meanwhile.
            self._states[row_id] = dataclasses.replace(current, volume=volume)
        self._emit_diagnostic(
            "command",
            row_id,
            {"command": "volume", "requested": round(target * 100), "read_back": volume},
        )

    def art_url(self, row_id: str) -> str | None:
        """The row's current ``mpris:artUrl`` (one of ``file://`` /
        ``http(s)://`` / ``data:``), or ``None`` when there is no art
        or the row is unknown.

        Reads from the cached ``MediaState`` so the URL is always in
        lockstep with the state — the proxy can never see a token
        without a URL, or vice versa (issue #57).
        """
        if row_id not in self._owned_names:
            return None
        state = self._states.get(row_id)
        if state is None:
            return None
        return state.art_url

    def chrome_media_snapshot(self) -> ChromeMediaState:
        """Compute the current chrome-media snapshot (issue #47).

        Reads ``_owned_names`` (the live row set) and the per-row
        cached ``MediaState.playing`` flag directly — the same
        inputs the listener-driven path uses, just synchronously from
        the snapshot caller. A row whose state hasn't been fetched
        yet counts as not-playing (matching the reducer's rule); the
        caller renders ``available=True, playing=False`` for an
        early-connection session, which is the correct
        conservative state until a real ``Playing`` transition arrives.
        """
        return compute_chrome_media(self._owned_names, self._states)

    async def _read_identity(self, row_id: str) -> str | None:
        """Fetch (and cache) the player's root-interface ``Identity``.

        The human-readable app name GNOME shows above each row lives on
        the ``org.mpris.MediaPlayer2`` root interface, a separate object
        from the Player interface ``read_state`` polls. It's stable for a
        bus name, so it's fetched once and cached; a failed read caches
        ``None`` so a broken player doesn't get re-probed every second.
        """
        if row_id in self._identities:
            return self._identities[row_id]
        identity: str | None = None
        root = _NO_ROOT_PROPS
        if self._bus is not None:
            from dbus_fast.message import Message

            try:
                reply = await self._bus.call(
                    Message(
                        destination=f"{MPRIS_BUS_PREFIX}.{row_id}",
                        path=MPRIS_OBJECT_PATH,
                        interface=PROPERTIES_INTERFACE,
                        member="GetAll",
                        signature="s",
                        body=[ROOT_INTERFACE],
                    )
                )
                inner = _unwrap(_first_body_value(reply))
                if isinstance(inner, dict):
                    value = inner.get("Identity")
                    if isinstance(value, str) and value:
                        identity = value
                    root = _root_props_from(inner)
            except Exception as exc:
                log.warning("MPRIS Identity read on %s failed: %s", row_id, exc)
        self._identities[row_id] = identity
        self._root_props[row_id] = root
        return identity

    async def _read_pid(self, row_id: str) -> int | None:
        """The bus name owner's process id, cached per row (#233).

        ``org.freedesktop.DBus.GetConnectionUnixProcessID`` accepts the
        well-known name directly. A failure (or a Flatpak player, whose
        connection is the ``xdg-dbus-proxy``) just means no pid: window
        matching falls back to the names."""
        if row_id in self._pids:
            return self._pids[row_id]
        pid: int | None = None
        if self._bus is not None:
            from dbus_fast import MessageType
            from dbus_fast.message import Message

            try:
                reply = await self._bus.call(
                    Message(
                        destination=DBUS_INTERFACE,
                        path="/org/freedesktop/DBus",
                        interface=DBUS_INTERFACE,
                        member="GetConnectionUnixProcessID",
                        signature="s",
                        body=[f"{MPRIS_BUS_PREFIX}.{row_id}"],
                    )
                )
                if reply is not None and reply.message_type != MessageType.ERROR:
                    value = _first_body_value(reply)
                    if _is_number(value) and isinstance(value, int) and value > 0:
                        pid = value
            except Exception as exc:
                log.debug("GetConnectionUnixProcessID for %s failed: %s", row_id, exc)
        self._pids[row_id] = pid
        return pid

    async def window_hints(self, row_id: str) -> PlayerWindowHints | None:
        """Root-interface ``DesktopEntry`` / ``Identity`` / ``CanRaise``
        and the owner's pid for the row (#233), or ``None`` when the row
        isn't on the bus. All cached after the first read."""
        if row_id not in self._owned_names or self._bus is None:
            return None
        identity = await self._read_identity(row_id)
        root = self._root_props.get(row_id, _NO_ROOT_PROPS)
        return PlayerWindowHints(
            bus_suffix=row_id,
            desktop_entry=root.desktop_entry,
            identity=identity,
            pid=await self._read_pid(row_id),
            can_raise=root.can_raise,
        )

    def identity(self, row_id: str) -> str | None:
        """The row's cached MPRIS ``Identity`` (issue #64)."""
        return self._identities.get(row_id)

    async def _read_player_properties(self, row_id: str) -> dict[str, Any] | None:
        """A fresh ``GetAll`` of the row's Player interface, unwrapped.

        Used by the seeks, which need the *current* ``Position`` — a
        property players never signal, so the cached state can't supply
        it — and by the speed write, which clamps to the current
        ``MinimumRate`` / ``MaximumRate`` (#230). Any failure returns
        ``None``. The ±10 s skips then fall back to a plain ``Seek`` and the
        speed write to the cached rate range (a probe error must not turn a
        tap into an error toast); the scrubber's absolute ``seek`` has no
        fallback, so it reports a *retryable* read failure rather than
        "can't jump".
        """
        if self._bus is None:
            return None
        from dbus_fast import MessageType
        from dbus_fast.message import Message

        try:
            reply = await asyncio.wait_for(
                self._bus.call(
                    Message(
                        destination=f"{MPRIS_BUS_PREFIX}.{row_id}",
                        path=MPRIS_OBJECT_PATH,
                        interface=PROPERTIES_INTERFACE,
                        member="GetAll",
                        signature="s",
                        body=[PLAYER_INTERFACE],
                    )
                ),
                timeout=POSITION_READ_TIMEOUT_SECONDS,
            )
        except Exception as exc:  # includes TimeoutError
            log.debug("MPRIS GetAll probe on %s failed: %s", row_id, exc)
            return None
        if reply is None or getattr(reply, "message_type", None) == MessageType.ERROR:
            return None
        inner = _unwrap(_first_body_value(reply))
        return inner if isinstance(inner, dict) else None

    async def _plan_rate(self, row_id: str, requested: float) -> float | None:
        """The clamped ``Rate`` to write for ``requested``, or ``None``
        when the player has no usable range (issue #230).

        The range comes from a fresh ``GetAll`` when the player answers
        one, else from the cached state (a failed probe must not turn a
        tap on a working player into an error).
        """
        props = await self._read_player_properties(row_id)
        if props is not None:
            minimum = _rate_value(props.get("MinimumRate"))
            maximum = _rate_value(props.get("MaximumRate"))
        else:
            cached = self._states.get(row_id)
            minimum = cached.minimum_rate if cached is not None else None
            maximum = cached.maximum_rate if cached is not None else None
        return _plan_rate_write(minimum, maximum, requested)

    async def send_command(
        self, row_id: str, command: str, value: float | None = None
    ) -> None:
        """Dispatch a browser command to the corresponding MPRIS method.

        ``volume`` writes the player's own ``Volume`` from ``value``
        (0..100) and reads it back; browser rows refuse it (see
        :meth:`_set_volume`).
        ``seek-back`` / ``seek-forward`` move ∓``SEEK_STEP_SECONDS``: an
        absolute ``SetPosition`` computed from a fresh ``Position`` read
        when the player reports one, else a relative ``Seek`` (see
        :func:`_plan_relative_seek`). ``seek`` with a ``value`` (absolute
        seconds, the expanded player's scrubber — #228) is one clamped
        ``SetPosition`` aimed at the same fresh read's trackid (see
        :func:`_plan_absolute_seek`); one that can't be aimed raises a
        non-retryable :class:`MprisCommandError`, a failed read a retryable
        one, and one already at the target sends nothing (its ``command``
        diagnostic says ``skipped``). ``play-pause`` is ``PlayPause``, or
        ``Play`` for a stopped / paused player that can't pause (see
        :func:`_play_pause_method`). ``rate`` with a ``value`` writes the
        Player's ``Rate`` property, clamped into the player's
        ``MinimumRate``..``MaximumRate`` and never 0 (see
        :func:`_plan_rate_write`); a player without a usable range raises
        a non-retryable :class:`MprisCommandError` instead of a write that
        would error (Firefox) or do nothing (Chrome). Unknown *commands* —
        and ``seek`` / ``rate`` without a value — are no-ops (the wire
        model makes them impossible from a real client). A row that
        vanished before the
        command arrived, or a player that rejected the method, raises
        :class:`MprisCommandError` so the server can explain the failure
        to the requesting session (issue #64).

        Diagnostic event emission is unchanged: successful dispatches
        still publish ``command`` (with the ``value`` for a ``seek``);
        failures publish ``dbus_error`` first.
        """
        if self._bus is None or row_id not in self._owned_names:
            raise MprisCommandError(row_id, "player disappeared")
        if command == "volume":
            await self._set_volume(row_id, value)
            return
        from dbus_fast.message import Message

        seek_offset = _SEEK_OFFSETS_US.get(command)
        interface = PLAYER_INTERFACE
        args: dict[str, Any] = {}
        diagnostic: dict[str, Any] = {"command": command}
        if command == "seek":
            if value is None:
                return
            props = self._with_carried_length(
                row_id, await self._read_player_properties(row_id)
            )
            if props is None:
                # A failed probe (busy player, timeout) is transient.
                raise MprisCommandError(row_id, "couldn't read the player's position")
            plan = _plan_absolute_seek(props, value)
            diagnostic["value"] = value
            if plan == _ALREADY_THERE:
                diagnostic["skipped"] = "already there"
                self._emit_diagnostic("command", row_id, diagnostic)
                return
            if plan is None:
                raise MprisCommandError(
                    row_id, "player can't jump to a position", retryable=False
                )
            method, signature, body = plan
            args = {"signature": signature, "body": body}
        elif seek_offset is not None:
            method, signature, body = _plan_relative_seek(
                self._with_carried_length(
                    row_id, await self._read_player_properties(row_id)
                ),
                seek_offset,
            )
            args = {"signature": signature, "body": body}
        elif command == "rate":
            if value is None:
                return
            rate = await self._plan_rate(row_id, value)
            if rate is None:
                raise MprisCommandError(row_id, _NO_SPEED_CONTROL, retryable=False)
            from dbus_fast.signature import Variant

            interface, method = PROPERTIES_INTERFACE, "Set"
            args = {
                "signature": "ssv",
                "body": [PLAYER_INTERFACE, "Rate", Variant("d", rate)],
            }
        elif command in _ROOT_COMMANDS:
            method = _ROOT_COMMANDS[command]
            interface = ROOT_INTERFACE
        else:
            method = _COMMANDS.get(command)
            if method is None:
                return
            if command == "play-pause":
                method = _play_pause_method(self._states.get(row_id))

        await self._call_player(
            row_id,
            command,
            Message(
                destination=f"{MPRIS_BUS_PREFIX}.{row_id}",
                path=MPRIS_OBJECT_PATH,
                interface=interface,
                member=method,
                **args,
            ),
        )
        # A seek or a skip moves the playhead, and a speed change re-times
        # it; not every player says so with ``Seeked`` — re-read
        # ``Position`` on the next tick. A root-interface command
        # (``Raise``) leaves the playhead alone. (A ``rate`` write goes
        # through the Properties interface and still counts.)
        if interface != ROOT_INTERFACE:
            self._position_dirty.add(row_id)
        self._emit_diagnostic("command", row_id, diagnostic)

    async def _call_player(self, row_id: str, command: str, message: Any) -> None:
        """Send one command's D-Bus call to the row's player, turning a
        failure — a raised call, an ERROR reply, or no reply within
        ``COMMAND_TIMEOUT_SECONDS`` — into :class:`MprisCommandError`
        (issue #64) after logging it and publishing a ``dbus_error``
        diagnostic."""
        from dbus_fast import MessageType

        assert self._bus is not None
        method = message.member
        try:
            reply = await asyncio.wait_for(
                self._bus.call(message), timeout=COMMAND_TIMEOUT_SECONDS
            )
        except TimeoutError as exc:
            log.warning(
                "MPRIS %s.%s on %s got no reply in %ss",
                message.interface,
                method,
                row_id,
                COMMAND_TIMEOUT_SECONDS,
            )
            self._emit_diagnostic(
                "dbus_error",
                row_id,
                {"command": command, "error": "no reply"},
            )
            raise MprisCommandError(row_id, "player did not answer") from exc
        except Exception as exc:
            log.warning(
                "MPRIS %s.%s on %s failed: %s",
                message.interface,
                method,
                row_id,
                exc,
            )
            self._emit_diagnostic(
                "dbus_error",
                row_id,
                {"command": command, "error": repr(exc)},
            )
            raise MprisCommandError(row_id, "player rejected the command") from exc
        if getattr(reply, "message_type", None) == MessageType.ERROR:
            # A rejected method comes back as an ERROR *reply* (dbus-fast
            # returns it rather than raising), so checking the reply type
            # is the only way to notice it.
            log.warning("MPRIS %s.%s on %s was rejected", message.interface, method, row_id)
            self._emit_diagnostic(
                "dbus_error",
                row_id,
                {"command": command, "error": "method rejected"},
            )
            raise MprisCommandError(row_id, "player rejected the command")


def _play_pause_method(state: MediaState | None) -> str:
    """The MPRIS method behind the ``play-pause`` button (issue #232).

    ``PlayPause`` is the toggle, but the spec says it "should have no
    effect and raise an error" when ``CanPause`` is false. A paused or
    stopped player that can play but not pause (a live stream) still
    shows a live Play button, so send ``Play`` — the verb the button
    means. Everything else keeps ``PlayPause``: an unknown ``CanPause``
    stays on the historic toggle, and a playing player that can't pause
    has its button disabled in the browser, so a stray command there
    surfaces the player's own error.
    """
    if state is not None and state.can_pause is False and state.playing is not True:
        return "Play"
    return "PlayPause"


@dataclass(frozen=True)
class _RootProps:
    """The root-interface properties besides ``Identity`` deckd uses
    (issue #233): ``DesktopEntry`` and ``CanRaise``."""

    desktop_entry: str | None = None
    can_raise: bool | None = None


_NO_ROOT_PROPS = _RootProps()


def _root_props_from(properties: dict[str, Any]) -> _RootProps:
    desktop_entry = properties.get("DesktopEntry")
    can_raise = properties.get("CanRaise")
    return _RootProps(
        desktop_entry=desktop_entry if isinstance(desktop_entry, str) and desktop_entry else None,
        can_raise=can_raise if isinstance(can_raise, bool) else None,
    )


def _playback_to_playing(
    status: Any, fallback: bool | None = None
) -> bool | None:
    """Map a ``PlaybackStatus`` string to a playing-bool.

    ``"Playing"`` -> ``True``; ``"Paused"`` / ``"Stopped"`` ->
    ``False``; anything else falls back to ``fallback`` (default
    ``None``) so the caller controls whether unknown transitions
    preserve the previous value.
    """
    if status == "Playing":
        return True
    if status in {"Paused", "Stopped"}:
        return False
    return fallback


# Boolean ``Can*`` Player properties relayed verbatim, as
# ``(MPRIS property, MediaState field)``. A missing or non-bool value is
# ``None`` (unknown), which the browser treats as live. ``CanControl`` /
# ``CanPlay`` / ``CanPause`` are issue #232; most players hard-code them
# to true (docs/research/mpris-capabilities.md). ``_properties_to_state``
# names each one explicitly (typed kwargs); the signal path loops over this.
_CAPABILITY_FLAGS: tuple[tuple[str, str], ...] = (
    ("CanGoNext", "can_go_next"),
    ("CanGoPrevious", "can_go_previous"),
    ("CanSeek", "can_seek"),
    ("CanControl", "can_control"),
    ("CanPlay", "can_play"),
    ("CanPause", "can_pause"),
)


def _flag(properties: dict[str, Any], prop: str) -> bool | None:
    """A boolean Player property, or ``None`` when missing / mistyped."""
    value = properties.get(prop)
    return value if isinstance(value, bool) else None


def _properties_to_state(
    properties: dict[str, Any],
    *,
    now: float,
    hide_volume: bool = False,
) -> tuple[MediaState, str | None]:
    """Map a Player-interface property dict to ``(state, art_url)``.

    Populates the documented subset (issue #52 acceptance criterion 4
    + issue #57's art handoff): ``PlaybackStatus``, ``Metadata.title``,
    ``Metadata.artist``, ``Metadata.artUrl`` (as a stable ``art_token``
    the client cache-busts an ``<img>`` on), ``DesktopEntry``,
    ``CanGoNext``, ``CanGoPrevious``, ``CanSeek``, ``CanControl``,
    ``CanPlay``, ``CanPause`` (issue #232), plus the playhead
    (issue #226): ``Position`` and ``Metadata.mpris:length`` in seconds,
    and ``Rate``, with its ``MinimumRate`` / ``MaximumRate`` range (issue
    #230; a non-positive bound is unknown), and the album / track number
    (issue #231): ``Metadata.xesam:album`` and ``Metadata.xesam:trackNumber``
    (or VLC's ``xesam:tracknumber`` string). A known ``Position`` is stamped
    as sampled at ``now`` (monotonic seconds). ``Volume`` becomes ``volume``
    (0..100, issue #229) unless ``hide_volume`` — a browser row, see
    :func:`_hides_volume`. Everything else on ``MediaState`` is ``None``
    so the relay contract stays explicit.
    ``available=True`` whenever the row exists in the owned-names set
    (that's the gate the caller already passed).

    The tuple returns the parsed ``mpris:artUrl`` alongside the
    state so the caller can cache it without re-parsing — the
    proxy's ``/mpris/<row>/art`` route reads the URL itself, and
    recomputing the parse is wasted work (issue #57).
    """
    metadata = properties.get("Metadata") or {}
    if not isinstance(metadata, dict):
        metadata = {}
    title = metadata.get("xesam:title")
    artist_raw = metadata.get("xesam:artist")
    if isinstance(artist_raw, list):
        artist = ", ".join(a for a in artist_raw if isinstance(a, str))
    elif isinstance(artist_raw, str):
        artist = artist_raw
    else:
        artist = None
    desktop_entry = properties.get("DesktopEntry")
    art_url = _parse_mpris_art_url(metadata)
    position = _position_seconds(properties.get("Position"))
    return MediaState(
        available=True,
        stale=False,
        playing=_playback_to_playing(properties.get("PlaybackStatus")),
        position=position,
        position_sampled_at=now if position is not None else None,
        duration=_length_seconds(metadata),
        rate=_rate_value(properties.get("Rate")),
        minimum_rate=_rate_value(properties.get("MinimumRate")),
        maximum_rate=_rate_value(properties.get("MaximumRate")),
        volume=None if hide_volume else _volume_percent(properties.get("Volume")),
        title=title if isinstance(title, str) else None,
        artist=artist,
        album=_album(metadata),
        track_number=_track_number(metadata),
        desktop_entry=desktop_entry if isinstance(desktop_entry, str) else None,
        can_go_next=_flag(properties, "CanGoNext"),
        can_go_previous=_flag(properties, "CanGoPrevious"),
        can_seek=_flag(properties, "CanSeek"),
        can_control=_flag(properties, "CanControl"),
        can_play=_flag(properties, "CanPlay"),
        can_pause=_flag(properties, "CanPause"),
        # ``art_token`` is the cache-busting id the client stamps on
        # ``/mpris/<row>/art?token=<token>``; ``art_url`` is the URL
        # the proxy resolves server-side. Both live on the state so a
        # PropertiesChanged that updates the cover is a single
        # ``dataclasses.replace`` — no second cache to keep in sync.
        # ``art_url`` is stripped from the wire in
        # ``Server._media_message`` (issue #57).
        art_token=_art_token(art_url),
        art_url=art_url,
    ), art_url


def _apply_properties_changed(
    previous: MediaState,
    changed: dict[str, Any],
    *,
    now: float,
    hide_volume: bool = False,
) -> MediaState:
    """Merge a ``PropertiesChanged.changed`` dict into a previous state.

    Used as the cache-write path so a Player signal updates the
    backend's cached ``MediaState`` without a fresh GetAll. Issue
    #52's acceptance criterion 3 calls for ``MediaState`` updates on
    relevant transitions — track changes (title / artist), playback
    transitions, capability flips. Issue #226 adds the playhead: a
    track change replaces ``duration`` (with ``None`` when the new
    track has no usable length), a positive ``Rate`` replaces ``rate``
    (a non-positive one — Firefox's 0 while paused — is ignored), as do
    positive ``MinimumRate`` / ``MaximumRate`` bounds (issue #230), and a
    play / pause flip re-anchors the sampled position at ``now`` so the
    cache never extrapolates across the transition. ``Position`` itself
    never signals; the backend re-reads it. Issue #231 adds the album and
    track number, replaced on a track change like ``duration``. A usable
    ``Volume`` replaces ``volume`` (issue #229) so the slider follows a
    change made in the player, unless ``hide_volume`` (a browser row).

    The ``Metadata`` dict carries ``xesam:title`` /
    ``xesam:artist`` and the spec's documented field subset, so we
    pick them out of ``changed["Metadata"]`` rather than waiting for
    the next 1-second poll — the row's UI wants to reflect a track
    skip immediately.
    """
    if not changed:
        return previous
    updates: dict[str, Any] = {"stale": False}
    if "PlaybackStatus" in changed:
        updates["playing"] = _playback_to_playing(
            changed["PlaybackStatus"], previous.playing
        )
        if (
            updates["playing"] != previous.playing
            and previous.position_sampled_at is not None
        ):
            # Freeze (or restart) the playhead at the moment of the flip.
            updates["position"] = position_at(previous, now)
            updates["position_sampled_at"] = now
    rate = _rate_value(changed.get("Rate"))
    if rate is not None:
        updates["rate"] = rate
    # The speed chips' range (#230); a bogus bound keeps the previous one.
    for prop, field in (("MinimumRate", "minimum_rate"), ("MaximumRate", "maximum_rate")):
        bound = _rate_value(changed.get(prop))
        if bound is not None:
            updates[field] = bound
    volume = None if hide_volume else _volume_percent(changed.get("Volume"))
    if volume is not None:
        updates["volume"] = volume
    position = _position_seconds(changed.get("Position"))
    if position is not None:
        # Off-spec, but some players do signal it; take it as a sample.
        updates["position"] = position
        updates["position_sampled_at"] = now
    metadata = changed.get("Metadata")
    if isinstance(metadata, dict):
        updates["duration"] = _length_seconds(metadata)
        # Album and track number belong to the track, so a new
        # ``Metadata`` replaces both, with ``None`` when the new item has
        # none (a podcast after an album track must not keep its album).
        updates["album"] = _album(metadata)
        updates["track_number"] = _track_number(metadata)
        title = metadata.get("xesam:title")
        if isinstance(title, str):
            updates["title"] = title
        artist_raw = metadata.get("xesam:artist")
        if isinstance(artist_raw, list):
            updates["artist"] = ", ".join(a for a in artist_raw if isinstance(a, str))
        elif isinstance(artist_raw, str):
            updates["artist"] = artist_raw
        # ``Metadata.mpris:artUrl`` tracks the cover; re-hash it so a
        # track skip invalidates the client's cached ``<img>`` and
        # refresh the URL itself so the proxy stays in lockstep.
        # ``_parse_mpris_art_url`` returns ``None`` for missing /
        # unknown shapes, so the new token + URL are the right
        # values whatever the new track carries (issue #57).
        art_url = _parse_mpris_art_url(metadata)
        updates["art_token"] = _art_token(art_url)
        updates["art_url"] = art_url
    for prop, field in _CAPABILITY_FLAGS:
        if isinstance(changed.get(prop), bool):
            updates[field] = changed[prop]
    if "DesktopEntry" in changed and isinstance(changed["DesktopEntry"], str):
        updates["desktop_entry"] = changed["DesktopEntry"]
    if len(updates) == 1:
        # Only the staleness flip; nothing the browser cares about.
        return previous
    return dataclasses.replace(previous, **updates)


def connect_mpris_backend(
    decks: "DeckStore",
    bus_factory: "Callable[[BusType], MessageBus]",
) -> DbusMprisBackend | None:
    """Connect a real :class:`DbusMprisBackend` if any deck uses it.

    Users who don't enable the ``nowplaying`` widget shouldn't pay
    the cost of opening the session bus; this factory checks every
    loaded deck for the widget kind and returns ``None`` when none
    are present. Callers wire the result into the same
    ``Server(mpris_backend=...)`` slot as ``FakeMprisBackend``.

    The check is deck-only (not focus-driven): a user with the
    nowplaying deck in their config pays the cost once on startup
    and re-uses the same backend on every focus change. The backend's
    idle-while-no-active-nowplaying-deck behaviour is owned by
    the server's pump gating (``_has_nowplaying``), not this factory.
    """
    for deck in decks.decks:
        if any(getattr(w, "kind", None) == "nowplaying" for w in deck.widgets):
            return DbusMprisBackend(bus_factory=bus_factory)
    return None
