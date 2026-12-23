"""Rules for bringing a now-playing player's window to the front.

deckd's own window raise is preferred because MPRIS ``Raise`` is unreliable:
Chrome, Spotify and mpv report success and do nothing, VLC says
``CanRaise=false`` yet it works, and on Wayland it can't pass an activation
token. See ``docs/research/mpris-capabilities.md``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Sequence

if TYPE_CHECKING:
    from .platform import WindowInfo


@dataclass(frozen=True)
class PlayerWindowHints:
    """``bus_suffix`` is the bus name after ``org.mpris.MediaPlayer2.``."""

    bus_suffix: str
    desktop_entry: str | None = None
    identity: str | None = None
    pid: int | None = None
    can_raise: bool | None = None


@dataclass(frozen=True)
class RaisePlan:
    """``mpris_fallback`` is also tried after a failed window raise."""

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


# Per-process suffix: ``vlc.instance1234``, ``mpv.instance-ab12``, ``firefox.instance_1_42``.
_INSTANCE_SUFFIX = re.compile(r"\.instance.*$")


def _norm(value: object) -> str | None:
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
    """Strongest key first; within a key the first window wins.

    Windows arrive most-recently-used first, so a multi-window browser raises
    its last-used window, which may not be the one holding the playing tab.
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
    """``windows`` is ``None`` when the focus backend can't list windows (X11, macOS, headless)."""
    match = match_player_window(hints, windows) if windows else None
    return RaisePlan(
        window_id=match.window_id if match is not None else None,
        mpris_fallback=hints.can_raise is True,
    )
