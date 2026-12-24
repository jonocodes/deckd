"""Resolves a row's ``mpris:artUrl`` to ``(content_type, bytes)`` for the art proxy.

Only ever the URL the player reported, never a client-supplied one. ``None``
makes the proxy 404, so the client falls back to the disc glyph.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import logging
import mimetypes
import os
import pathlib
import re
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

log = logging.getLogger("deckd.mpris_art")

_SUPPORTED_SCHEMES: tuple[str, ...] = ("file://", "http://", "https://", "data:")


Resolver = Callable[[str], "tuple[str, bytes] | None"]


def _content_type_from_url(url: str) -> str:
    guess, _ = mimetypes.guess_type(url)
    return guess or "application/octet-stream"


_IMAGE_SIGNATURES: tuple[tuple[bytes, int, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", 0, "image/png"),
    (b"\xff\xd8\xff", 0, "image/jpeg"),
    (b"GIF8", 0, "image/gif"),
    (b"WEBP", 8, "image/webp"),
    (b"ftypavif", 4, "image/avif"),
)


def _sniff_image_type(data: bytes) -> str | None:
    for signature, offset, content_type in _IMAGE_SIGNATURES:
        if data[offset : offset + len(signature)] == signature:
            return content_type
    return None


def _read_file(url: str) -> tuple[str, bytes] | None:
    """Players percent-encode the path (``Dance%20The``) but the file on disk is
    decoded. Art caches churn, so a vanished file is the common miss. Chromium
    names its art file with no extension, so the bytes decide the type."""
    from urllib.parse import unquote

    path = unquote(url[len("file://") :])
    if not os.path.isfile(path):
        return None
    try:
        with pathlib.Path(path).open("rb") as fp:
            data = fp.read()
    except OSError as exc:
        log.debug("MPRIS art file read failed for %s: %s", path, exc)
        return None
    return _sniff_image_type(data) or _content_type_from_url(path), data


def _read_http(
    url: str, urlopen: Callable[..., Any] = urlopen
) -> tuple[str, bytes] | None:
    """Fetched server-side: the phone can't carry an authenticated CDN's
    credentials. The User-Agent gets past CDNs that gate on it."""
    request = Request(url, headers={"User-Agent": "deckd/1.0"})
    try:
        with urlopen(request, timeout=4.0) as response:  # type: ignore[misc]
            content_type = response.headers.get_content_type()
            return content_type, response.read()
    except Exception as exc:  # network errors, HTTPError, etc.
        log.debug("MPRIS art http fetch failed for %s: %s", url, exc)
        return None


def _read_data(url: str) -> tuple[str, bytes] | None:
    if not url.startswith("data:") or ";base64," not in url:
        return None
    head, _, payload = url.partition(";base64,")
    media_type = head[len("data:") :] or "application/octet-stream"
    try:
        return media_type, base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        log.debug("MPRIS art data URL decode failed: %s", exc)
        return None


_YOUTUBE_WATCH_HOSTS = frozenset({"www.youtube.com", "youtube.com", "m.youtube.com"})
_YOUTUBE_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")


def youtube_hd_art_url(page_url: Any) -> str | None:
    """YouTube's 1280x720 thumbnail for a watch page, or ``None``.

    Browsers hand over at most a 336x188 copy. YouTube Music is left out on
    purpose: its own art is the square cover, while this thumbnail is that
    cover with flat side panels."""
    if not isinstance(page_url, str):
        return None
    parts = urlsplit(page_url)
    if parts.scheme not in ("http", "https"):
        return None
    if parts.hostname in _YOUTUBE_WATCH_HOSTS and parts.path == "/watch":
        video_id = parse_qs(parts.query).get("v", [""])[0]
    elif parts.hostname == "youtu.be":
        video_id = parts.path.removeprefix("/")
    else:
        return None
    if not _YOUTUBE_VIDEO_ID.fullmatch(video_id):
        return None
    return f"https://i.ytimg.com/vi/{video_id}/maxresdefault.jpg"


def is_supported_art_url(url: Any) -> bool:
    """Gates the ``art_token``, so the client never requests art the proxy can't serve."""
    return (
        isinstance(url, str)
        and bool(url)
        and any(url.startswith(scheme) for scheme in _SUPPORTED_SCHEMES)
    )


def resolve_mpris_art(
    url: str | None,
    *,
    urlopen: Callable[..., Any] = urlopen,
) -> tuple[str, bytes] | None:
    if not isinstance(url, str) or not url:
        return None
    if url.startswith("file://"):
        return _read_file(url)
    if url.startswith("http://") or url.startswith("https://"):
        return _read_http(url, urlopen=urlopen)
    if url.startswith("data:"):
        return _read_data(url)
    return None


async def resolve_mpris_art_async(url: str | None) -> tuple[str, bytes] | None:
    if not isinstance(url, str) or not url:
        return None
    if url.startswith("http://") or url.startswith("https://"):
        return await asyncio.to_thread(resolve_mpris_art, url)
    return resolve_mpris_art(url)
