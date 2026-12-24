"""Firefox on a YouTube watch page: the HD thumbnail first, the browser's own
small copy behind it."""
from __future__ import annotations

import pytest

from deckd.media import _art_token
from deckd.mpris import _apply_properties_changed, _properties_to_state
from deckd.mpris_art import youtube_hd_art_url

HD = "https://i.ytimg.com/vi/aqz-KE-bpKQ/maxresdefault.jpg"
FIREFOX_ART = "file:///home/u/.config/mozilla/firefox/firefox-mpris/20_0.png"
CHROMIUM_ART = "file:///tmp/.org.chromium.Chromium.mCd603"


@pytest.mark.parametrize(
    "page_url",
    [
        "https://www.youtube.com/watch?v=aqz-KE-bpKQ",
        "https://www.youtube.com/watch?v=aqz-KE-bpKQ&list=PL123&index=2&t=42s",
        "https://youtube.com/watch?v=aqz-KE-bpKQ",
        "https://m.youtube.com/watch?v=aqz-KE-bpKQ",
        "https://youtu.be/aqz-KE-bpKQ",
    ],
)
def test_youtube_watch_pages_get_the_hd_thumbnail(page_url: str) -> None:
    assert youtube_hd_art_url(page_url) == HD


@pytest.mark.parametrize(
    "page_url",
    [
        "https://music.youtube.com/watch?v=4D7u5KF7SP8",
        "https://www.youtube.com/shorts/aqz-KE-bpKQ",
        "https://www.youtube.com/",
        "https://www.youtube.com/watch?v=short",
        "https://www.youtube.com/watch?v=aqz-KE-bpKQ/../x",
        "https://www.youtube.com.evil.test/watch?v=aqz-KE-bpKQ",
        "javascript://www.youtube.com/watch?v=aqz-KE-bpKQ",
        "https://open.spotify.com/track/abc",
        "",
        None,
        42,
    ],
)
def test_other_pages_get_none(page_url: object) -> None:
    assert youtube_hd_art_url(page_url) is None


def test_firefox_youtube_state_puts_the_hd_thumbnail_first() -> None:
    metadata = {
        "xesam:title": "Big Buck Bunny",
        "xesam:url": "https://www.youtube.com/watch?v=aqz-KE-bpKQ",
        "mpris:artUrl": FIREFOX_ART,
    }
    state, art_url = _properties_to_state({"Metadata": metadata}, now=0.0)
    assert (state.art_url, state.art_fallback_url) == (HD, FIREFOX_ART)
    assert art_url == HD
    assert state.art_token == _art_token(HD)


def test_chromium_sends_no_page_url_so_its_own_art_stays() -> None:
    metadata = {"xesam:title": "Big Buck Bunny", "mpris:artUrl": CHROMIUM_ART}
    state, _ = _properties_to_state({"Metadata": metadata}, now=0.0)
    assert (state.art_url, state.art_fallback_url) == (CHROMIUM_ART, None)


def test_youtube_page_with_no_browser_art_still_gets_the_hd_thumbnail() -> None:
    metadata = {"xesam:url": "https://www.youtube.com/watch?v=aqz-KE-bpKQ"}
    state, _ = _properties_to_state({"Metadata": metadata}, now=0.0)
    assert (state.art_url, state.art_fallback_url) == (HD, None)


def test_leaving_youtube_drops_the_fallback() -> None:
    youtube, _ = _properties_to_state(
        {
            "Metadata": {
                "xesam:url": "https://www.youtube.com/watch?v=aqz-KE-bpKQ",
                "mpris:artUrl": FIREFOX_ART,
            }
        },
        now=0.0,
    )
    other_art = "file:///home/u/.config/mozilla/firefox/firefox-mpris/20_1.png"
    nxt = _apply_properties_changed(
        youtube,
        {"Metadata": {"xesam:url": "https://example.test/song", "mpris:artUrl": other_art}},
        now=1.0,
    )
    assert (nxt.art_url, nxt.art_fallback_url) == (other_art, None)
    assert nxt.art_token == _art_token(other_art)
