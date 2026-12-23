from __future__ import annotations

from deckd.media import MediaState
from deckd.mpris import ChromeMediaState, compute_chrome_media


def test_compute_chrome_media_no_players_reports_unavailable() -> None:
    state = compute_chrome_media([], {})
    assert state == ChromeMediaState(available=False, playing=False, playing_count=0)


def test_compute_chrome_media_paused_player_reports_available_not_playing() -> None:
    state = compute_chrome_media(
        ["vlc"],
        {"vlc": MediaState(available=True, stale=False, playing=False)},
    )
    assert state == ChromeMediaState(available=True, playing=False, playing_count=0)


def test_compute_chrome_media_single_playing_player_reports_one() -> None:
    state = compute_chrome_media(
        ["vlc"],
        {"vlc": MediaState(available=True, stale=False, playing=True)},
    )
    assert state == ChromeMediaState(available=True, playing=True, playing_count=1)


def test_compute_chrome_media_two_players_one_playing() -> None:
    state = compute_chrome_media(
        ["vlc", "spotify"],
        {
            "vlc": MediaState(available=True, stale=False, playing=True),
            "spotify": MediaState(available=True, stale=False, playing=False),
        },
    )
    assert state == ChromeMediaState(available=True, playing=True, playing_count=1)


def test_compute_chrome_media_two_players_both_playing() -> None:
    state = compute_chrome_media(
        ["vlc", "spotify"],
        {
            "vlc": MediaState(available=True, stale=False, playing=True),
            "spotify": MediaState(available=True, stale=False, playing=True),
        },
    )
    assert state == ChromeMediaState(available=True, playing=True, playing_count=2)


def test_compute_chrome_media_missing_state_is_treated_as_not_playing() -> None:
    """A common race right after ``NameOwnerChanged``."""
    state = compute_chrome_media(["vlc"], {})
    assert state == ChromeMediaState(available=True, playing=False, playing_count=0)


def test_compute_chrome_media_none_playing_state_treated_as_not_playing() -> None:
    """``None`` means no PlaybackStatus seen yet; the icon tints only on a
    confirmed Playing."""
    state = compute_chrome_media(
        ["vlc"],
        {"vlc": MediaState(available=True, stale=False, playing=None)},
    )
    assert state == ChromeMediaState(available=True, playing=False, playing_count=0)


def test_compute_chrome_media_only_counts_owned_rows() -> None:
    """A player that disconnected mid-transition can leave a stale cache entry."""
    state = compute_chrome_media(
        ["vlc"],
        {
            "vlc": MediaState(available=True, stale=False, playing=False),
            "ghost": MediaState(available=True, stale=False, playing=True),
        },
    )
    assert state == ChromeMediaState(available=True, playing=False, playing_count=0)
