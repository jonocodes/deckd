from __future__ import annotations

import asyncio
import dataclasses
import logging
import math
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Literal, Protocol, TypeGuard

from pydantic import BaseModel, ConfigDict

from .decks import NowPlayingEmptyState
from .media import MediaState, _art_token, position_at
from .mpris_art import is_supported_art_url, youtube_hd_art_url
from .player_raise import PlayerWindowHints

if TYPE_CHECKING:
    from dbus_fast import BusType
    from dbus_fast.aio import MessageBus

    from .decks import DeckStore

log = logging.getLogger("deckd.mpris")


# A closed set: any other command is a no-op, so a client can't reach a
# destructive MPRIS method.
_COMMANDS: dict[str, str] = {
    "play-pause": "PlayPause",
    "next": "Next",
    "previous": "Previous",
}

# Fixed rather than per-deck: 10 s is the near-universal skip step, and it
# keeps the wire commands value-less.
SEEK_STEP_SECONDS = 10

# The only client number that reaches a D-Bus body is the scrubber's
# ``seek`` value, and only once checked finite and clamped
# (:func:`_plan_absolute_seek`).
_SEEK_OFFSETS_US: dict[str, int] = {
    "seek-back": -SEEK_STEP_SECONDS * 1_000_000,
    "seek-forward": SEEK_STEP_SECONDS * 1_000_000,
}

# Not retryable: the player's rate range won't change.
_NO_SPEED_CONTROL = "player can't change speed"

# The server only sends ``raise`` when deckd's own window raise can't find
# the player's window (:mod:`deckd.player_raise`).
_ROOT_COMMANDS: dict[str, str] = {"raise": "Raise"}

# Never a valid SetPosition target.
_NO_TRACK = "/org/mpris/MediaPlayer2/TrackList/NoTrack"

# ``Position`` never emits ``PropertiesChanged`` (and Spotify's ``Seeked`` is
# unconfirmed), so a playing row is polled to bound drift.
POSITION_RESYNC_SECONDS = 5.0

# dbus_fast's ``call`` has no timeout and dbus-broker enforces none, so a
# player that owns its name but never answers (hung browser, SIGSTOPped app)
# would stall the media pump and every other row with it.
POSITION_READ_TIMEOUT_SECONDS = 1.0

# Firefox drops ``mpris:length`` ~30 ms after a ``Seeked`` (see
# :class:`_TrackLength`).
CARRY_AFTER_SEEK_SECONDS = 1.0

# Commands are dispatched inline in the session's receive loop, so a player
# that never answers would freeze every later press from that phone.
COMMAND_TIMEOUT_SECONDS = 2.0

# Chromium publishes int64-max µs for live media; a week clears any real
# recording.
_MAX_LENGTH_US = 7 * 24 * 3600 * 1_000_000

_POSITION_RESYNC_TRIGGERS = frozenset({"PlaybackStatus", "Metadata", "Rate"})


def _is_number(value: object) -> TypeGuard[int | float]:
    """``bool`` is an ``int`` subclass, and never a valid time or rate."""
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and math.isfinite(value)


def _position_seconds(value: object) -> float | None:
    if not _is_number(value) or value < 0:
        return None
    return float(value) / 1_000_000


def _length_seconds(metadata: dict[str, Any]) -> float | None:
    """``None`` (unknown) when missing (mpv), ``<= 0`` (VLC -1, Rhythmbox 0
    for streams) or Chromium's live-stream sentinel."""
    value = metadata.get("mpris:length")
    if not _is_number(value) or not 0 < value <= _MAX_LENGTH_US:
        return None
    return float(value) / 1_000_000


@dataclass(frozen=True)
class _TrackLength:
    """A track length carried across a same-track ``Metadata`` that drops it.

    Firefox + YouTube, after any seek, re-send the same track's ``Metadata``
    without ``mpris:length`` and read ``Position`` as 0 until a pause / play.
    Taken at face value that looks like a live stream. A drop within
    ``CARRY_AFTER_SEEK_SECONDS`` of a ``Seeked`` keeps the last length, and
    while carried a ``Position`` of 0 means unknown. A drop with no
    ``Seeked`` is believed (a preroll ad giving way to a live stream keeps
    the same identity). Identity is trackid + title + url because Firefox's
    trackid is constant. See tests/test_mpris_seek_length.py and
    docs/research/mpris-capabilities.md.
    """

    identity: tuple[object, object, object]
    length_us: int | None
    carried: bool = False

    @staticmethod
    def observe(
        previous: "_TrackLength | None",
        metadata: dict[str, Any],
        *,
        after_seek: bool = False,
    ) -> "_TrackLength":
        """``after_seek`` lets a dropped length *start* a carry; an existing
        carry goes on without one (every later ``Metadata`` lacks it too)."""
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
    """A non-positive rate is invalid per the spec (Firefox reports 0 while
    paused); ``PlaybackStatus`` is the paused signal, never the rate."""
    if not _is_number(value) or value <= 0:
        return None
    return float(value)


def _album(metadata: dict[str, Any]) -> str | None:
    """Firefox and VLC send ``""`` for anything without an album."""
    value = metadata.get("xesam:album")
    if not isinstance(value, str) or not value.strip():
        return None
    return value


def _positive_track_number(value: object) -> int | None:
    """From an int or VLC's ``"3"`` / ``"3/12"``; Rhythmbox's 0 is unknown."""
    if isinstance(value, str):
        head = value.split("/", 1)[0].strip()
        if not (head.isascii() and head.isdigit()):
            return None
        value = int(head)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _track_number(metadata: dict[str, Any]) -> int | None:
    """VLC publishes a lower-case string ``xesam:tracknumber`` instead of the
    spec's int ``xesam:trackNumber``."""
    return _positive_track_number(
        metadata.get("xesam:trackNumber")
    ) or _positive_track_number(metadata.get("xesam:tracknumber"))


def _plan_rate_write(
    minimum: float | None, maximum: float | None, requested: float
) -> float | None:
    """The ``Rate`` to write, or ``None`` to refuse.

    Only a real range is written to: Firefox publishes none and errors on a
    write, Chrome reports a fake 1/1 and ignores writes, Rhythmbox is fixed
    at 1/1. Clamping to a positive minimum means never writing 0, which the
    spec treats as Pause and mpv ignores.
    """
    if minimum is None or maximum is None or not minimum < maximum:
        return None
    if not math.isfinite(requested):
        return None
    return max(minimum, min(maximum, float(requested)))


# Volume neither shown nor written: Chrome publishes a constant 1.0 and
# ignores writes; Firefox keeps a write-only shadow value, and a write
# un-mutes the tab. All Chromium-based browsers register
# ``chromium.instance<pid>``.
_VOLUMELESS_PLAYERS = frozenset({"firefox", "chromium"})


def _hides_volume(row_id: str) -> bool:
    return row_id.split(".", 1)[0] in _VOLUMELESS_PLAYERS


def _volume_percent(value: object) -> int | None:
    """Capped at 100: VLC reports its stream volume, which can exceed 1.0."""
    if not _is_number(value):
        return None
    return max(0, min(100, round(float(value) * 100)))


def _volume_target(percent: object) -> float | None:
    """Clamped to ``[0, 1]``: mpv silently ignores an out-of-range write."""
    if not _is_number(percent):
        return None
    return max(0.0, min(1.0, float(percent) / 100))


def _is_object_path(value: object) -> bool:
    if not isinstance(value, str) or not value.startswith("/"):
        return False
    if value == "/":
        return True
    return all(
        seg and all(c.isascii() and (c.isalnum() or c == "_") for c in seg)
        for seg in value[1:].split("/")
    )


# ``(member, signature, body)``
SeekPlan = tuple[str, str, list[Any]]


def _whole_us(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


class _SeekTarget:
    """Where a fresh ``GetAll`` says a player can be aimed."""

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
        """Rhythmbox wraps a negative position into a huge seek, and the spec
        ignores one past the end."""
        target = max(0, target_us)
        return min(self.length, target) if self.length is not None else target

    def set_position(self, target_us: int) -> SeekPlan | None:
        """The trackid is sent typed ``o`` even when the player published it
        as ``s`` (Rhythmbox, Spotify)."""
        if self.length is None or self.trackid is None:
            return None
        return "SetPosition", "ox", [self.trackid, self.clamp(target_us)]


def _plan_relative_seek(
    player_props: dict[str, Any] | None, offset_us: int
) -> SeekPlan:
    """Prefer an absolute ``SetPosition`` over ``Seek(offset)``.

    Browsers mangle the offset: Firefox caps it at 10 s, Chromium drops it,
    and YouTube steps 5 s x playback rate. ``Seek`` is the fallback for live
    streams and unknown positions.
    """
    target = _SeekTarget(player_props)
    if target.position is not None:
        plan = target.set_position(target.position + offset_us)
        if plan is not None:
            return plan
    return "Seek", "x", [offset_us]


_ALREADY_THERE: Literal["already-there"] = "already-there"


def _plan_absolute_seek(
    player_props: dict[str, Any] | None, seconds: float
) -> SeekPlan | Literal["already-there"] | None:
    """``SetPosition`` when possible, else ``Seek`` by the difference.

    Old Spotify builds publish a non-path trackid *and* report ``Position``
    0 wherever they are, so a zero ``Position`` is never aimed from: a
    refusal (``None``) beats a wrong jump. A zero ``Seek`` is
    :data:`_ALREADY_THERE` (Chromium trips an internal check on ``Seek(0)``).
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


# https://specifications.freedesktop.org/mpris-spec/latest/
MPRIS_BUS_PREFIX = "org.mpris.MediaPlayer2"
MPRIS_OBJECT_PATH = "/org/mpris/MediaPlayer2"
ROOT_INTERFACE = "org.mpris.MediaPlayer2"
PLAYER_INTERFACE = "org.mpris.MediaPlayer2.Player"
PROPERTIES_INTERFACE = "org.freedesktop.DBus.Properties"
DBUS_INTERFACE = "org.freedesktop.DBus"
NAME_OWNER_CHANGED = "NameOwnerChanged"
PROPERTIES_CHANGED = "PropertiesChanged"
SEEKED = "Seeked"

# ``playerctld`` re-dispatches every other player's commands; listing it
# would duplicate a real row.
EXCLUDED_PLAYER_SUFFIXES = frozenset({"playerctld"})

# Broadcast once for a row whose player left the bus. A live MPRIS row is
# always ``available: true``, so the client reads this as "drop the row".
ROW_GONE = MediaState(available=False)


def _is_mpris_bus_name(name: str) -> bool:
    return _mpris_suffix(name) is not None


def _mpris_suffix(name: str) -> str | None:
    """``"vlc"`` from ``org.mpris.MediaPlayer2.vlc``, or ``None`` when the
    name isn't a row."""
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
    """dbus_fast may surface a ``None`` or empty body on failure paths."""
    body = getattr(message, "body", None)
    if not body:
        return None
    return body[0]


def _unwrap(value: Any) -> Any:
    """Recursively strip ``dbus_fast`` ``Variant`` wrappers.

    Duck-typed (``.value`` + ``.signature``) to avoid a hard ``dbus_fast``
    import on the test path.
    """
    if hasattr(value, "value") and hasattr(value, "signature"):
        return _unwrap(value.value)
    if isinstance(value, dict):
        return {k: _unwrap(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_unwrap(v) for v in value]
    return value


def _is_awaitable(value: Any) -> bool:
    return hasattr(value, "__await__")


def _parse_mpris_art_url(metadata: Any) -> str | None:
    """Only URLs the ``/mpris/<row>/art`` proxy can serve; the predicate is
    shared with :mod:`deckd.mpris_art` so the two can't drift."""
    if not isinstance(metadata, dict):
        return None
    value = metadata.get("mpris:artUrl")
    if not is_supported_art_url(value):
        return None
    return value


def _parse_art_urls(metadata: Any) -> tuple[str | None, str | None]:
    """``(art_url, art_fallback_url)``. Only Firefox sends the page URL
    (``xesam:url``); on a YouTube watch page the HD thumbnail goes first and the
    browser's own small copy stays behind it, since older videos have no HD one."""
    own = _parse_mpris_art_url(metadata)
    hd = youtube_hd_art_url(metadata.get("xesam:url")) if isinstance(metadata, dict) else None
    if hd is None:
        return own, None
    return hd, own


class NowPlaying(BaseModel):
    """The ``nowplaying`` widget kind.

    Lives here, not in :mod:`decks`, to keep the deck module decoupled from
    a second media source. ``empty_state``: whether a placeholder row shows
    when no player is on the bus.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    size: list[int] | Literal["full"] | None = None
    empty_state: NowPlayingEmptyState = "show"


class MprisCommandError(Exception):
    """A media command couldn't be delivered; the server sends the requesting
    session a ``media_error``."""

    def __init__(self, row_id: str, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.row_id = row_id
        self.message = message
        self.retryable = retryable


class MprisBackend(Protocol):
    def row_ids(self) -> list[str]:
        ...

    def identity(self, row_id: str) -> str | None:
        """The row's cached MPRIS ``Identity``."""
        ...

    async def read_state(self, row_id: str) -> MediaState | None:
        ...

    async def send_command(
        self, row_id: str, command: str, value: float | None = None
    ) -> None:
        """``value``: 0..100 for ``volume``, absolute seconds for ``seek``, the
        speed for ``rate``; ``None`` for the transport verbs."""
        ...

    async def window_hints(self, row_id: str) -> PlayerWindowHints | None:
        ...

    def art_url(self, row_id: str) -> str | None:
        """A proxy-servable ``mpris:artUrl``, or ``None``."""
        ...

    def art_fallback_url(self, row_id: str) -> str | None:
        """Served when ``art_url`` can't be fetched."""
        ...

    def set_chrome_media_listener(
        self, listener: "Callable[[ChromeMediaState], None] | None"
    ) -> None:
        """Fired on every ``NameOwnerChanged`` and every Playing ↔ non-Playing
        crossing, never on updates that don't flip ``playing``."""
        ...

    def chrome_media_snapshot(self) -> ChromeMediaState:
        """For a session that joins mid-lifetime: the listener only fires on
        transitions."""
        ...

    def set_diagnostic_listener(
        self, listener: "Callable[[str, str | None, dict[str, Any]], None] | None"
    ) -> None:
        """Called synchronously with ``(kind, row_id, data)``. ``data`` must
        not contain the shared password or arbitrary URLs."""
        ...


@dataclass(frozen=True)
class ChromeMediaState:
    """Chrome-icon playback snapshot.

    ``supported`` differs from ``available``: no players right now is
    transient, while no session bus (macOS) never changes, and the client
    words the two differently. Compared by value: the broadcast loop
    debounces on equality.
    """

    available: bool
    playing: bool
    playing_count: int
    supported: bool = True


def compute_chrome_media(
    owned_names: list[str], states: dict[str, MediaState]
) -> ChromeMediaState:
    """A missing or unknown ``playing`` counts as not playing: the icon
    must not tint on unconfirmed state."""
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
        self.commands: list[tuple[str, str] | tuple[str, str, float]] = []
        self.art_urls: dict[str, str] = {}
        self.art_fallback_urls: dict[str, str] = {}
        self._diagnostic_listener: Callable[[str, str | None, dict[str, Any]], None] | None = None
        # Never fired (no live bus), but the server registers one on any
        # backend; ``chrome_media_snapshot`` lights the dot for a seed.
        self._chrome_media_listener: Callable[[ChromeMediaState], None] | None = None

    def row_ids(self) -> list[str]:
        return list(self.states)

    def identity(self, row_id: str) -> str | None:
        """No live bus, so a seeded state's ``app_name`` stands in."""
        state = self.states.get(row_id)
        return getattr(state, "app_name", None) if state is not None else None

    async def read_state(self, row_id: str) -> MediaState | None:
        state = self.states.get(row_id)
        if state is None:
            return None
        art_url = self.art_urls.get(row_id)
        if art_url is not None and state.art_url != art_url:
            return replace(state, art_url=art_url)
        return state

    async def send_command(
        self, row_id: str, command: str, value: float | None = None
    ) -> None:
        """Publishes the same ``command`` diagnostic as the real backend so the
        e2e can read what a tap sent from ``/mpris/events/recent``. A
        ``seek`` never moves the seeded state (every e2e test shares it); a
        ``rate`` or ``volume`` write does, so the UI follows."""
        data: dict[str, Any] = {"command": command}
        if value is None:
            self.commands.append((row_id, command))
        else:
            self.commands.append((row_id, command, value))
            data["value"] = value
        # A row that reports no volume has no slider, and stays that way.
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
        """No live bus: the seeded state stands in for the root properties."""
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
        return self.art_urls.get(row_id)

    def art_fallback_url(self, row_id: str) -> str | None:
        return self.art_fallback_urls.get(row_id)

    def chrome_media_snapshot(self) -> ChromeMediaState:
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


# Minus the fields the daemon owns: ``stale``, ``art_fallback_url`` (derived
# from the page URL) and ``position_sampled_at`` (a monotonic-clock stamp).
_SEED_FIELDS = frozenset(
    f.name for f in dataclasses.fields(MediaState)
) - {"stale", "art_fallback_url", "position_sampled_at"}


def build_fake_mpris(
    seed: dict[str, dict[str, Any]], base_dir: Path | None = None
) -> FakeMprisBackend:
    """From ``{row_id: {field: value}}`` (the ``DECKD_FAKE_MPRIS`` JSON).
    Unknown fields raise so a typo fails loudly. An ``art_url`` with no scheme
    is a path relative to ``base_dir``, so a checked-in seed can point at
    checked-in art."""
    states: dict[str, MediaState] = {}
    art_urls: dict[str, str] = {}
    for row_id, fields in seed.items():
        unknown = set(fields) - _SEED_FIELDS
        if unknown:
            raise ValueError(
                f"fake-mpris seed row {row_id!r} has unknown field(s) "
                f"{sorted(unknown)}; allowed: {sorted(_SEED_FIELDS)}"
            )
        fields = {"available": True, **fields}
        art_url = fields.get("art_url")
        if isinstance(art_url, str) and not is_supported_art_url(art_url):
            art_url = fields["art_url"] = ((base_dir or Path.cwd()) / art_url).resolve().as_uri()
        if art_url is not None:
            art_urls[row_id] = art_url
            fields.setdefault("art_token", _art_token(art_url))
        states[row_id] = MediaState(**fields)
    backend = FakeMprisBackend(states)
    backend.art_urls.update(art_urls)
    return backend


class DbusMprisBackend(MprisBackend):
    """Session-bus MPRIS backend. ``bus_factory`` lets tests swap in a fake
    bus."""

    def __init__(
        self,
        bus_factory: "Callable[[BusType], MessageBus] | None" = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._bus_factory = bus_factory
        self._bus: MessageBus | None = None
        self._clock = clock
        # Rows whose ``Position`` must be re-read on the next ``read_state``.
        self._position_dirty: set[str] = set()
        # A failed read also stamps this, so it waits out the poll interval
        # rather than retrying every pump tick.
        self._position_checked_at: dict[str, float] = {}
        # Rows whose cache entry was started by a ``PropertiesChanged`` before
        # any ``GetAll``: it holds only what the signal carried.
        self._needs_full_read: set[str] = set()
        self._track_lengths: dict[str, _TrackLength] = {}
        self._seeked_at: dict[str, float] = {}
        # Bus-appearance order (``ListNames``, then arrivals appended), like
        # GNOME Shell's media widget.
        self._owned_names: list[str] = []
        # Row -> unique name (``:1.42``): signals carry the unique name as
        # sender, not the well-known one.
        self._owners: dict[str, str] = {}
        self._states: dict[str, MediaState] = {}
        # Fetched once per row (stable for a bus name); a failed read caches
        # ``None`` so a broken player isn't re-probed every second.
        self._identities: dict[str, str | None] = {}
        self._root_props: dict[str, _RootProps] = {}
        self._pids: dict[str, int | None] = {}
        # Tests leave this returning a plain list; ``start`` rebinds it to a
        # coroutine calling ``ListNames``. ``refresh_names`` accepts both.
        self.list_names: Callable[[], Any] = lambda: []
        self._chrome_media_listener: Callable[[ChromeMediaState], None] | None = None

    def set_chrome_media_listener(
        self, listener: Callable[[ChromeMediaState], None] | None
    ) -> None:
        self._chrome_media_listener = listener

    def set_diagnostic_listener(
        self, listener: Callable[[str, str | None, dict[str, Any]], None] | None
    ) -> None:
        self._diagnostic_listener = listener

    def _emit_diagnostic(
        self, kind: str, row_id: str | None, data: dict[str, Any]
    ) -> None:
        listener = getattr(self, "_diagnostic_listener", None)
        if listener is not None:
            listener(kind, row_id, data)

    def _emit_chrome_media(self) -> None:
        listener = self._chrome_media_listener
        if listener is None:
            return
        listener(compute_chrome_media(self._owned_names, self._states))

    def row_ids(self) -> list[str]:
        return list(self._owned_names)

    async def start(self) -> None:
        """Connect, enumerate and subscribe. A second call before :meth:`stop`
        is a no-op."""
        if self._bus is not None:
            return
        factory = self._bus_factory
        if factory is None:  # pragma: no cover -- guarded by factory caller
            raise RuntimeError("DbusMprisBackend requires a bus_factory")
        from dbus_fast import BusType

        self._bus = factory(BusType.SESSION)
        await self._bus.connect()
        # The bus daemon only delivers signals that match a rule.
        await self._add_match(
            "type='signal',sender='org.freedesktop.DBus',"
            "interface='org.freedesktop.DBus',member='NameOwnerChanged'"
        )
        await self._add_match(
            "type='signal',interface='org.freedesktop.DBus.Properties',"
            "member='PropertiesChanged',arg0namespace='org.mpris'"
        )
        # ``Seeked`` is the only change signal ``Position`` has.
        await self._add_match(
            f"type='signal',interface='{PLAYER_INTERFACE}',"
            f"member='{SEEKED}',path='{MPRIS_OBJECT_PATH}'"
        )
        self._override_list_names_from_bus()
        await self.refresh_names()
        self._bus.add_message_handler(self._on_message)
        await self._populate_owners()

    async def stop(self) -> None:
        """Safe without a prior :meth:`start`."""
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
        """Re-read ``ListNames`` and reconcile the row set and caches, keeping
        the reply's order."""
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
        gone = [row_id for row_id in self._owned_names if row_id not in seen]
        self._owned_names = new_names
        for row_id in gone:
            self._forget_row(row_id)

    async def _populate_owners(self) -> None:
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
        """dbus_fast hands every inbound message, method returns included, to
        every handler."""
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
        if not isinstance(sender, str):
            return None
        for row_id, owner in self._owners.items():
            if owner == sender:
                return row_id
        return None

    def _observe_track(self, row_id: str, metadata: object) -> _TrackLength:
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
        """While carried, a ``Position`` of 0 means unknown."""
        memory = self._track_lengths.get(row_id)
        return memory is not None and memory.carried

    def _end_carry_at_track_end(self, row_id: str, state: MediaState) -> MediaState:
        """Backstop for a wrong carry: a track can't play past its end, so
        reaching the carried length means the drop was real."""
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
        """A seek probe with the carried length put back, and a ``Position`` of
        0 replaced by the extrapolated anchor (dropped with no anchor, so a
        skip falls back rather than aiming from 0). Otherwise the skips would
        fall back to ``Seek`` and the scrubber would refuse.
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
        """Treated as "resync now", not "the user seeked": browsers fire it on
        play / pause and rate changes too. The payload is µs-accurate where
        Firefox and Rhythmbox truncate ``Position`` to whole seconds.

        Trusted even while a length is carried, 0 included: in Firefox's
        post-seek sequence ``Seeked`` is the one signal with the right
        position.
        """
        row_id = self._row_for_sender(getattr(message, "sender", None))
        if row_id is None:
            return
        now = self._clock()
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
        # A handoff (both owners set) is handled as remove-then-add so the
        # row's cached state is rebuilt for the new owner.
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
        was_owned = suffix in self._owned_names
        if old_owner:
            if was_owned:
                self._owned_names.remove(suffix)
            self._forget_row(suffix)
        if new_owner and suffix not in self._owned_names:
            self._owned_names.append(suffix)
            self._owners[suffix] = new_owner
            data: dict[str, Any] = {"owner": new_owner}
            if old_owner and was_owned:
                data["handoff"] = True
            self._emit_diagnostic("player_added", suffix, data)
        elif not new_owner and old_owner and was_owned:
            self._emit_diagnostic("player_removed", suffix, {"old_owner": old_owner})
        self._emit_chrome_media()

    def _handle_properties_changed(self, message: Any) -> None:
        body = message.body or []
        if len(body) < 2 or body[0] != PLAYER_INTERFACE:
            return
        changed = _unwrap(body[1] or {})
        row_id = self._row_for_sender(getattr(message, "sender", None))
        if row_id is None or not isinstance(changed, dict):
            return
        if _POSITION_RESYNC_TRIGGERS & changed.keys():
            self._position_dirty.add(row_id)
        previous = self._states.get(row_id)
        if previous is None:
            # A player can signal before the pump's first read.
            previous = MediaState(available=True, stale=False)
            self._needs_full_read.add(row_id)
        previous_playing = previous.playing is True
        now = self._clock()
        merged = _apply_properties_changed(
            previous, changed, now=now, hide_volume=_hides_volume(row_id)
        )
        if "Metadata" in changed:
            memory = self._observe_track(row_id, changed["Metadata"])
            if memory.carried:
                merged = dataclasses.replace(merged, duration=memory.duration)
        if (
            _position_seconds(changed.get("Position")) == 0
            and self._carrying_length(row_id)
        ):
            # Off-spec signalled ``Position``; 0 while carried is unknown.
            anchor = position_at(previous, now)
            merged = dataclasses.replace(
                merged,
                position=anchor,
                position_sampled_at=now if anchor is not None else None,
            )
        self._states[row_id] = merged
        next_playing = self._states[row_id].playing is True
        if previous_playing != next_playing:
            self._emit_chrome_media()
            self._emit_diagnostic(
                "playback_changed",
                row_id,
                {"playing": self._states[row_id].playing},
            )
        elif "Metadata" in changed:
            self._emit_diagnostic(
                "metadata_changed",
                row_id,
                {
                    "title": self._states[row_id].title,
                    "artist": self._states[row_id].artist,
                },
            )

    async def read_state(self, row_id: str) -> MediaState | None:
        """The cached state (signals keep it current) or a full ``GetAll``.

        ``Position`` never signals, so a cache hit re-reads it when a change
        queued a resync or, while playing, every ``POSITION_RESYNC_SECONDS``.
        The media pump's 1 Hz call is that poll.
        """
        if row_id not in self._owned_names or self._bus is None:
            return None
        app_name = await self._read_identity(row_id)
        desktop_entry = self._root_props.get(row_id, _NO_ROOT_PROPS).desktop_entry
        cached = self._states.get(row_id)
        if cached is not None and row_id not in self._needs_full_read:
            # Signals only cover the Player interface; the root-interface
            # values come from their own cache.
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
            state = dataclasses.replace(state, duration=memory.duration)
            if state.position == 0:
                previous = self._states.get(row_id)
                anchor = position_at(previous, now) if previous is not None else None
                state = dataclasses.replace(
                    state,
                    position=anchor,
                    position_sampled_at=now if anchor is not None else None,
                )
        self._states[row_id] = state
        self._needs_full_read.discard(row_id)
        # The GetAll carried a fresh ``Position``: that is the resync.
        self._position_dirty.discard(row_id)
        self._position_checked_at[row_id] = now
        return state

    def _position_due(self, row_id: str, state: MediaState) -> bool:
        if row_id in self._position_dirty:
            return True
        if state.playing is not True:
            return False
        checked = self._position_checked_at.get(row_id)
        return checked is None or self._clock() - checked >= POSITION_RESYNC_SECONDS

    async def _resync_position(
        self, row_id: str, state: MediaState
    ) -> MediaState | None:
        """A failed read leaves the position unknown: a stale sample would
        keep extrapolating from the wrong place.

        Signals can land while the read is in flight, so the result is merged
        into the cache entry as it stands *after* the await; if the row left
        or changed owner meanwhile, nothing is written.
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
            # 0 is unknown while carried, and a failed read is no better:
            # dropping the anchor would lose the playhead until the carry ends.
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
        return _position_seconds(await self._get_player_property(row_id, "Position"))

    async def _get_player_property(self, row_id: str, name: str) -> Any:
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
        """Write ``Volume``, then read it back: several players reply OK and
        do nothing. A failed read-back leaves the cache alone; the player's
        own ``PropertiesChanged`` will correct it.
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
        """Read from the cached state, so the proxy never sees a token without
        its URL or vice versa."""
        state = self._states.get(row_id) if row_id in self._owned_names else None
        return state.art_url if state is not None else None

    def art_fallback_url(self, row_id: str) -> str | None:
        state = self._states.get(row_id) if row_id in self._owned_names else None
        return state.art_fallback_url if state is not None else None

    def chrome_media_snapshot(self) -> ChromeMediaState:
        return compute_chrome_media(self._owned_names, self._states)

    async def _read_identity(self, row_id: str) -> str | None:
        """Also caches the other root properties from the same ``GetAll``."""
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
        """A failure (or a Flatpak player, whose connection is the
        ``xdg-dbus-proxy``) means no pid; window matching falls back to names."""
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
        return self._identities.get(row_id)

    async def _read_player_properties(self, row_id: str) -> dict[str, Any] | None:
        """A fresh Player ``GetAll``, or ``None`` on any failure. Seeks need the
        current ``Position``, which the cache can't supply."""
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
        """Falls back to the cached range: a failed probe must not turn a tap
        on a working player into an error."""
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
        """Unknown commands, and ``seek`` / ``rate`` without a value, are
        no-ops: a real client can't send them."""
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
        # Not every player sends ``Seeked`` after a command that moves or
        # re-times the playhead.
        if interface != ROOT_INTERFACE:
            self._position_dirty.add(row_id)
        self._emit_diagnostic("command", row_id, diagnostic)

    async def _call_player(self, row_id: str, command: str, message: Any) -> None:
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
            # dbus-fast returns an ERROR reply rather than raising.
            log.warning("MPRIS %s.%s on %s was rejected", message.interface, method, row_id)
            self._emit_diagnostic(
                "dbus_error",
                row_id,
                {"command": command, "error": "method rejected"},
            )
            raise MprisCommandError(row_id, "player rejected the command")


def _play_pause_method(state: MediaState | None) -> str:
    """Per the spec, ``PlayPause`` errors when ``CanPause`` is false, yet a
    stopped live stream still shows a live Play button."""
    if state is not None and state.can_pause is False and state.playing is not True:
        return "Play"
    return "PlayPause"


@dataclass(frozen=True)
class _RootProps:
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
    if status == "Playing":
        return True
    if status in {"Paused", "Stopped"}:
        return False
    return fallback


# ``(MPRIS property, MediaState field)``. A missing or non-bool value is
# ``None`` (unknown), which the browser treats as live.
_CAPABILITY_FLAGS: tuple[tuple[str, str], ...] = (
    ("CanGoNext", "can_go_next"),
    ("CanGoPrevious", "can_go_previous"),
    ("CanSeek", "can_seek"),
    ("CanControl", "can_control"),
    ("CanPlay", "can_play"),
    ("CanPause", "can_pause"),
)


def _flag(properties: dict[str, Any], prop: str) -> bool | None:
    value = properties.get(prop)
    return value if isinstance(value, bool) else None


def _properties_to_state(
    properties: dict[str, Any],
    *,
    now: float,
    hide_volume: bool = False,
) -> tuple[MediaState, str | None]:
    """A Player-interface ``GetAll`` as ``(state, art_url)``; a known
    ``Position`` is stamped as sampled at ``now``."""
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
    art_url, art_fallback_url = _parse_art_urls(metadata)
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
        art_token=_art_token(art_url),
        art_url=art_url,
        art_fallback_url=art_fallback_url,
    ), art_url


def _apply_properties_changed(
    previous: MediaState,
    changed: dict[str, Any],
    *,
    now: float,
    hide_volume: bool = False,
) -> MediaState:
    """Merge a ``PropertiesChanged`` dict into the cached state. Unusable
    values (Firefox's ``Rate`` 0 while paused) keep the previous ones."""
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
        # ``None`` when absent: a podcast after an album track must not keep
        # its album.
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
        art_url, art_fallback_url = _parse_art_urls(metadata)
        updates["art_token"] = _art_token(art_url)
        updates["art_url"] = art_url
        updates["art_fallback_url"] = art_fallback_url
    for prop, field in _CAPABILITY_FLAGS:
        if isinstance(changed.get(prop), bool):
            updates[field] = changed[prop]
    if "DesktopEntry" in changed and isinstance(changed["DesktopEntry"], str):
        updates["desktop_entry"] = changed["DesktopEntry"]
    if len(updates) == 1:
        return previous
    return dataclasses.replace(previous, **updates)


def connect_mpris_backend(
    decks: "DeckStore",
    bus_factory: "Callable[[BusType], MessageBus]",
) -> DbusMprisBackend | None:
    """``None`` when no deck has a ``nowplaying`` widget, so the session bus
    is never opened."""
    for deck in decks.decks:
        if any(getattr(w, "kind", None) == "nowplaying" for w in deck.widgets):
            return DbusMprisBackend(bus_factory=bus_factory)
    return None
