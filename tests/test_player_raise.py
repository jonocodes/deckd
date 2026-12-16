"""Bring a now-playing player's window to the front (issue #233).

Seam under test: :mod:`deckd.player_raise` — the pure rules that pick
*how* deckd raises an MPRIS player. Matching order, per the issue:

1. deckd's own window raise (the running-windows backend, #122): find
   the player's window by pid, then by ``DesktopEntry`` / bus name /
   ``Identity`` against the window's identity keys;
2. MPRIS ``Raise`` when no window matches and the player reports
   ``CanRaise``;
3. otherwise nothing — the client hides the button.
"""
from __future__ import annotations

from deckd.platform import WindowInfo
from deckd.player_raise import PlayerWindowHints, match_player_window, plan_player_raise


def _window(
    window_id: str,
    *,
    wm_class: str | None = None,
    gtk_application_id: str | None = None,
    sandboxed_app_id: str | None = None,
    app_name: str | None = None,
    pid: int | None = None,
) -> WindowInfo:
    return WindowInfo(
        window_id=window_id,
        wm_class=wm_class,
        gtk_application_id=gtk_application_id,
        sandboxed_app_id=sandboxed_app_id,
        title=None,
        workspace=0,
        minimized=False,
        app_name=app_name,
        pid=pid,
    )


def _hints(
    bus_suffix: str = "vlc",
    *,
    desktop_entry: str | None = None,
    identity: str | None = None,
    pid: int | None = None,
    can_raise: bool | None = None,
) -> PlayerWindowHints:
    return PlayerWindowHints(
        bus_suffix=bus_suffix,
        desktop_entry=desktop_entry,
        identity=identity,
        pid=pid,
        can_raise=can_raise,
    )


# ---------------------------------------------------------------------------
# match_player_window
# ---------------------------------------------------------------------------


def test_matches_desktop_entry_against_wm_class_case_insensitively() -> None:
    windows = [_window("1", wm_class="Gnome-terminal"), _window("2", wm_class="Spotify")]
    match = match_player_window(_hints("spotify", desktop_entry="spotify"), windows)
    assert match is not None and match.window_id == "2"


def test_matches_desktop_entry_against_gtk_application_id() -> None:
    windows = [
        _window("1", wm_class="firefox"),
        _window("2", wm_class="rhythmbox", gtk_application_id="org.gnome.Rhythmbox3"),
    ]
    hints = _hints("rhythmbox", desktop_entry="org.gnome.Rhythmbox3")
    match = match_player_window(hints, windows)
    assert match is not None and match.window_id == "2"


def test_matches_desktop_entry_against_sandboxed_app_id_ignoring_desktop_suffix() -> None:
    """KDE's ``desktopFileName`` (carried as ``sandboxed_app_id``) and some
    players' ``DesktopEntry`` may carry a ``.desktop`` suffix."""
    windows = [_window("9", sandboxed_app_id="org.mozilla.firefox.desktop")]
    hints = _hints("firefox.instance_1_42", desktop_entry="org.mozilla.firefox")
    match = match_player_window(hints, windows)
    assert match is not None and match.window_id == "9"


def test_matches_bus_name_stem_when_desktop_entry_is_missing() -> None:
    """``vlc.instance1234`` → ``vlc``; ``chromium.instance77`` → ``chromium``."""
    windows = [_window("3", wm_class="vlc")]
    match = match_player_window(_hints("vlc.instance1234"), windows)
    assert match is not None and match.window_id == "3"


def test_matches_identity_against_the_window_app_name() -> None:
    windows = [_window("4", wm_class="org.example.Odd", app_name="VLC media player")]
    hints = _hints("odd", identity="VLC media player")
    match = match_player_window(hints, windows)
    assert match is not None and match.window_id == "4"


def test_pid_beats_every_name_match() -> None:
    """Two mpv instances: the pid picks the one that owns the bus name,
    even though both windows carry the same wm_class."""
    windows = [_window("1", wm_class="mpv", pid=100), _window("2", wm_class="mpv", pid=200)]
    hints = _hints("mpv.instance200", desktop_entry="mpv", pid=200)
    match = match_player_window(hints, windows)
    assert match is not None and match.window_id == "2"


def test_desktop_entry_beats_identity() -> None:
    """A stronger key wins over a weaker one even when the weaker key's
    window sorts first (MRU)."""
    windows = [
        _window("1", wm_class="other", app_name="Firefox"),
        _window("2", wm_class="firefox"),
    ]
    hints = _hints("firefox.instance_1_2", desktop_entry="firefox", identity="Firefox")
    match = match_player_window(hints, windows)
    assert match is not None and match.window_id == "2"


def test_first_window_in_mru_order_wins_for_the_same_key() -> None:
    windows = [_window("recent", wm_class="firefox"), _window("older", wm_class="firefox")]
    match = match_player_window(_hints("firefox", desktop_entry="firefox"), windows)
    assert match is not None and match.window_id == "recent"


def test_no_match_returns_none() -> None:
    windows = [_window("1", wm_class="gnome-terminal", app_name="Terminal")]
    hints = _hints("spotify", desktop_entry="spotify", identity="Spotify", pid=55)
    assert match_player_window(hints, windows) is None


def test_unknown_pid_and_empty_keys_never_match_a_window_without_them() -> None:
    """``None`` / empty keys on either side are not wildcards."""
    windows = [_window("1")]
    assert match_player_window(_hints("x", desktop_entry="", identity=None), windows) is None


# ---------------------------------------------------------------------------
# plan_player_raise — window → MPRIS → none
# ---------------------------------------------------------------------------


def test_plan_prefers_the_window_raise() -> None:
    windows = [_window("7", wm_class="vlc")]
    plan = plan_player_raise(_hints("vlc", desktop_entry="vlc", can_raise=True), windows)
    assert plan.via == "window"
    assert plan.window_id == "7"
    # The MPRIS fallback stays available if the window raise fails.
    assert plan.mpris_fallback is True


def test_plan_falls_back_to_mpris_raise_when_no_window_matches() -> None:
    windows = [_window("1", wm_class="gnome-terminal")]
    plan = plan_player_raise(_hints("rhythmbox", desktop_entry="rhythmbox", can_raise=True), windows)
    assert plan.via == "mpris"
    assert plan.window_id is None


def test_plan_falls_back_to_mpris_raise_without_window_support() -> None:
    """``windows=None``: the focus backend can't list / raise windows
    (X11, macOS, headless)."""
    plan = plan_player_raise(_hints("vlc", desktop_entry="vlc", can_raise=True), None)
    assert plan.via == "mpris"


def test_plan_is_none_without_a_window_or_can_raise() -> None:
    """VLC reports ``CanRaise=false``; with no window to match, deckd has
    no way to bring it forward and the button is hidden."""
    plan = plan_player_raise(_hints("vlc", desktop_entry="vlc", can_raise=False), [])
    assert plan.via == "none"
    assert plan.available is False
    assert plan_player_raise(_hints("vlc", can_raise=None), None).via == "none"


def test_plan_window_without_can_raise_has_no_fallback() -> None:
    windows = [_window("7", wm_class="vlc")]
    plan = plan_player_raise(_hints("vlc", desktop_entry="vlc", can_raise=False), windows)
    assert plan.via == "window"
    assert plan.available is True
    assert plan.mpris_fallback is False
