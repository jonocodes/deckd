from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from deckd.media import _art_token
from deckd.mpris import build_fake_mpris
from deckd.mpris_art import resolve_mpris_art


def test_build_fake_mpris_seeds_rows_and_defaults_available() -> None:
    """``available`` defaults to True so the common seed stays terse."""
    backend = build_fake_mpris(
        {"vlc": {"playing": True, "title": "Track", "artist": "Artist"}}
    )
    assert backend.row_ids() == ["vlc"]
    state = asyncio.run(backend.read_state("vlc"))
    assert state is not None
    assert state.available is True
    assert state.playing is True
    assert state.title == "Track"
    assert state.artist == "Artist"


def test_build_fake_mpris_honours_explicit_available_false() -> None:
    backend = build_fake_mpris({"vlc": {"available": False}})
    state = asyncio.run(backend.read_state("vlc"))
    assert state is not None
    assert state.available is False


def test_build_fake_mpris_rejects_unknown_field() -> None:
    """An e2e that seeds ``titel`` should break, not render a blank row."""
    with pytest.raises(ValueError) as excinfo:
        build_fake_mpris({"vlc": {"titel": "oops"}})
    assert "titel" in str(excinfo.value)


def test_fake_backend_accepts_chrome_media_listener() -> None:
    """The server wires the listener on whatever backend it holds, and a
    seeded row lights the chrome dot only through the snapshot."""
    backend = build_fake_mpris({"vlc": {"playing": True}})
    backend.set_chrome_media_listener(lambda _state: None)  # must not raise
    snap = backend.chrome_media_snapshot()
    assert snap.available is True
    assert snap.playing is True
    assert snap.playing_count == 1


def test_seed_art_url_is_a_path_relative_to_the_seed_file(tmp_path: Path) -> None:
    (tmp_path / "art").mkdir()
    cover = tmp_path / "art" / "cover.png"
    cover.write_bytes(b"\x89PNG\r\n\x1a\n")
    backend = build_fake_mpris({"vlc": {"art_url": "art/cover.png"}}, base_dir=tmp_path)
    assert backend.art_url("vlc") == cover.resolve().as_uri()
    state = asyncio.run(backend.read_state("vlc"))
    assert state is not None
    assert state.art_token == _art_token(cover.resolve().as_uri())


def test_seed_art_url_with_a_scheme_is_kept_as_is() -> None:
    backend = build_fake_mpris({"vlc": {"art_url": "https://example.test/cover.jpg"}})
    assert backend.art_url("vlc") == "https://example.test/cover.jpg"


def test_e2e_seed_art_resolves_to_the_checked_in_capture() -> None:
    seed_path = Path(__file__).parent.parent / "client" / "e2e" / "fixtures" / "mpris-seed.json"
    backend = build_fake_mpris(json.loads(seed_path.read_text()), base_dir=seed_path.parent)
    art = resolve_mpris_art(backend.art_url("vlc"))
    assert art is not None
    assert art[0] == "image/png"
