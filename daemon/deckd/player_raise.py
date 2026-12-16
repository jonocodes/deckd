"""Bring a now-playing player's window to the front (issue #233).

The expanded player's header names the app; tapping it asks deckd to
show that player on the desktop. There are two ways to do it, tried in
order:

1. **deckd's own window raise** — the running-windows backend (#122)
   already lists every open window and can activate one. We find the
   player's window here and hand its id to ``raise_window``. This is the
   preferred path: MPRIS ``Raise`` is unreliable (Chrome, Spotify and mpv
   reply success and do nothing; VLC says ``CanRaise=false`` yet Raise
   works; on Wayland MPRIS can't pass an activation token, so the
   compositor may only highlight the window). See
   ``docs/research/mpris-capabilities.md``.
2. **MPRIS ``Raise``** — only when no window matched and the player
   reports ``CanRaise``.

Neither available means no button. This module holds only the pure
rules (which window, which path); the server runs them against the live
windows snapshot and does the raising.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Sequence

if TYPE_CHECKING:
    from .platform import WindowInfo


@dataclass(frozen=True)
class PlayerWindowHints:
    """What an MPRIS row knows that can identify its desktop window.

    - ``bus_suffix``: the row id, i.e. the bus name after
      ``org.mpris.MediaPlayer2.`` (``vlc``, ``firefox.instance_1_42``,
      ``chromium.instance4242``).
    - ``desktop_entry``: the root interface's ``DesktopEntry`` — the
      ``.desktop`` basename, usually the window's app id or WM class.
    - ``identity``: the root interface's ``Identity`` ("VLC media
      player"), compared with the window's app name.
    - ``pid``: the bus name owner's process id, when the bus reports it.
    - ``can_raise``: the root interface's ``CanRaise``; gates the MPRIS
      fallback only.
    """

    bus_suffix: str
    desktop_entry: str | None = None
    identity: str | None = None
    pid: int | None = None
    can_raise: bool | None = None


@dataclass(frozen=True)
class RaisePlan:
    """How deckd would bring a player forward right now.

    ``window_id`` is set when a desktop window matched; ``mpris_fallback``
    when the player reports ``CanRaise`` (used on its own when no window
    matched, or after a window raise fails)."""

    window_id: str | None = None
    mpris_fallback: bool = False

    @property
    def via(self) -> Literal["window", "mpris", "none"]:
        if self.window_id is not None:
            return "window"
        if self.mpris_fallback:
            return "mpris"
        return "none"

    @property
    def available(self) -> bool:
        return self.via != "none"


# ``vlc.instance1234`` / ``chromium.instance4242`` / ``mpv.instance-ab12``
# / ``firefox.instance_1_42``: a per-process suffix on a shared app name.
_INSTANCE_SUFFIX = re.compile(r"\.instance.*$")


def _norm(value: object) -> str | None:
    """Case-folded key with any ``.desktop`` suffix dropped; ``None`` for
    anything that isn't a non-empty string."""
    if not isinstance(value, str):
        return None
    key = value.strip().lower()
    if key.endswith(".desktop"):
        key = key[: -len(".desktop")]
    return key or None


def _bus_stem(bus_suffix: str) -> str | None:
    return _norm(_INSTANCE_SUFFIX.sub("", bus_suffix))


def _window_ids(window: "WindowInfo") -> set[str]:
    keys = {
        _norm(window.wm_class),
        _norm(window.gtk_application_id),
        _norm(window.sandboxed_app_id),
    }
    keys.discard(None)
    return keys  # type: ignore[return-value]  # None removed above


def match_player_window(
    hints: PlayerWindowHints, windows: Sequence["WindowInfo"]
) -> "WindowInfo | None":
    """The open window that belongs to the player, or ``None``.

    Strongest key first; within a key, the first window wins. The
    focus backends order the snapshot most-recently-used first (focused
    window, then by last use — see ``PlatformBackend.watch_windows``), so a
    browser with several windows raises the one used last; it may not
    be the window holding the playing tab:

    1. ``pid`` — the bus owner's process owns the window. Only when the
       window list carries pids (a current GNOME extension / KWin script).
    2. ``DesktopEntry`` vs the window's WM class / app id / sandboxed id.
    3. The bus name minus its ``.instance…`` tail, against the same keys.
    4. ``Identity`` vs the window's app name or WM class.

    Every comparison is case-insensitive and ignores a ``.desktop``
    suffix. A missing key on either side never matches.
    """
    if hints.pid is not None and hints.pid > 0:
        for window in windows:
            if window.pid == hints.pid:
                return window
    for key in (_norm(hints.desktop_entry), _bus_stem(hints.bus_suffix)):
        if key is None:
            continue
        for window in windows:
            if key in _window_ids(window):
                return window
    identity = _norm(hints.identity)
    if identity is not None:
        for window in windows:
            if identity in {_norm(window.app_name), _norm(window.wm_class)}:
                return window
    return None


def plan_player_raise(
    hints: PlayerWindowHints, windows: Sequence["WindowInfo"] | None
) -> RaisePlan:
    """Decide how to raise the player: window → MPRIS ``Raise`` → none.

    ``windows`` is the running-windows snapshot, or ``None`` when the
    focus backend can't list and raise windows (X11, macOS, headless) —
    then only MPRIS ``Raise`` is left."""
    match = match_player_window(hints, windows) if windows else None
    return RaisePlan(
        window_id=match.window_id if match is not None else None,
        mpris_fallback=hints.can_raise is True,
    )
