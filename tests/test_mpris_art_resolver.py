from __future__ import annotations

import base64
import sys
from pathlib import Path
from urllib.error import URLError

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "daemon"))

from deckd.mpris_art import resolve_mpris_art  # noqa: E402


def test_file_url_reads_local_bytes(tmp_path: Path) -> None:
    art = tmp_path / "cover.png"
    art.write_bytes(b"PNGDATA")
    out = resolve_mpris_art(f"file://{art}", urlopen=lambda *a, **k: None)
    assert out == ("image/png", b"PNGDATA")


def test_file_url_decodes_percent_encoded_path(tmp_path: Path) -> None:
    """VLC / Firefox percent-encode the path; the filesystem holds the
    decoded form."""
    art = tmp_path / "Dance The Devil Away"
    art.mkdir()
    cover = art / "art.jpg"
    cover.write_bytes(b"JPGDATA")
    out = resolve_mpris_art(
        f"file://{tmp_path}/Dance%20The%20Devil%20Away/art.jpg",
        urlopen=lambda *a, **k: None,
    )
    assert out == ("image/jpeg", b"JPGDATA")


ART_FIXTURES = Path(__file__).parent.parent / "client" / "e2e" / "fixtures" / "art"


def test_file_url_without_extension_is_typed_from_its_bytes() -> None:
    chromium_art = ART_FIXTURES / "youtube-chromium"
    out = resolve_mpris_art(chromium_art.as_uri(), urlopen=lambda *a, **k: None)
    assert out == ("image/png", chromium_art.read_bytes())


def test_file_url_bytes_win_over_a_wrong_extension(tmp_path: Path) -> None:
    art = tmp_path / "cover.png"
    art.write_bytes(b"\xff\xd8\xff\xe0JFIF")
    out = resolve_mpris_art(art.as_uri(), urlopen=lambda *a, **k: None)
    assert out is not None and out[0] == "image/jpeg"


def test_file_url_rejects_path_outside_file_scheme() -> None:
    assert resolve_mpris_art("smb://server/cover.jpg", urlopen=lambda *a, **k: None) is None


def test_http_url_fetches_via_injected_urlopen() -> None:
    class _Headers:
        def get_content_type(self) -> str:
            return "image/jpeg"

    class _Resp:
        def __init__(self) -> None:
            self.headers = _Headers()

        def read(self) -> bytes:
            return b"JPEGBYTES"

        def __enter__(self) -> "_Resp":
            return self

        def __exit__(self, *a: object) -> None:
            return None

    seen: list[str] = []

    def _fake_urlopen(req, timeout=0.0):  # type: ignore[no-untyped-def]
        seen.append(req.full_url)
        return _Resp()

    out = resolve_mpris_art("https://example.com/cover.jpg", urlopen=_fake_urlopen)
    assert out == ("image/jpeg", b"JPEGBYTES")
    assert seen == ["https://example.com/cover.jpg"]


def test_http_url_returns_none_when_urlopen_raises() -> None:
    def _boom(*a: object, **k: object) -> object:
        raise URLError("connection refused")

    assert resolve_mpris_art("https://example.com/cover.jpg", urlopen=_boom) is None


def test_data_url_decodes_base64_payload() -> None:
    payload = base64.b64encode(b"INLINEPNG").decode()
    out = resolve_mpris_art(
        f"data:image/png;base64,{payload}",
        urlopen=lambda *a, **k: None,
    )
    assert out == ("image/png", b"INLINEPNG")


def test_data_url_without_base64_marker_is_rejected() -> None:
    # Valid per the data: URL spec but rare in the wild; only base64 is supported.
    assert (
        resolve_mpris_art(
            "data:image/png,AAA", urlopen=lambda *a, **k: None
        )
        is None
    )


def test_unknown_scheme_returns_none() -> None:
    assert (
        resolve_mpris_art("ftp://server/cover.jpg", urlopen=lambda *a, **k: None)
        is None
    )


def test_empty_or_non_string_url_returns_none() -> None:
    assert resolve_mpris_art("", urlopen=lambda *a, **k: None) is None
    assert resolve_mpris_art(None, urlopen=lambda *a, **k: None) is None  # type: ignore[arg-type]


def test_malformed_data_url_returns_none() -> None:
    assert resolve_mpris_art("data:", urlopen=lambda *a, **k: None) is None
    assert (
        resolve_mpris_art("data:image/png", urlopen=lambda *a, **k: None) is None
    )
