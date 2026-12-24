from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
from dataclasses import dataclass
from urllib.parse import urlencode
from urllib.request import Request, urlopen

log = logging.getLogger("deckd.media")


@dataclass(frozen=True)
class MediaState:
    available: bool
    stale: bool = False
    playing: bool | None = None
    position: float | None = None
    duration: float | None = None
    volume: int | None = None
    rate: float | None = None
    # ``None`` unless positive (Firefox publishes neither). Chrome and Rhythmbox
    # report a fixed 1/1, so the client shows speed only when min < max.
    minimum_rate: float | None = None
    maximum_rate: float | None = None
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    # 1-based position on its album.
    track_number: int | None = None
    # Changes with the art, so the client's proxied <img> cache-busts on track change.
    art_token: str | None = None
    # Server-only (stripped from the wire). Beside ``art_token`` so one
    # ``replace`` updates both and the proxy keeps no second cache to drift.
    # The proxy tries ``art_url`` first, then ``art_fallback_url``.
    art_url: str | None = None
    art_fallback_url: str | None = None
    # MPRIS-only from here on; the VLC widget leaves them ``None``.
    desktop_entry: str | None = None
    can_go_next: bool | None = None
    can_go_previous: bool | None = None
    # False means ``Seek`` is a no-op per the spec, so the ±10 s buttons grey out.
    can_seek: bool | None = None
    # ``None`` (unknown) leaves controls live.
    can_control: bool | None = None
    can_play: bool | None = None
    can_pause: bool | None = None
    # MPRIS ``Identity``, e.g. "VLC media player".
    app_name: str | None = None
    # True when the player's window is in the running-windows list or it reports ``CanRaise``.
    can_raise: bool | None = None
    # Server-only, ``time.monotonic()``. MPRIS ``Position`` never signals a
    # change, so sends extrapolate from the sample via :func:`position_at`.
    position_sampled_at: float | None = None


def position_at(state: "MediaState", now: float) -> float | None:
    """A non-positive rate counts as 1x: Firefox reports ``Rate = 0`` while paused."""
    position = state.position
    if position is None:
        return None
    if state.playing is True and state.position_sampled_at is not None:
        elapsed = max(0.0, now - state.position_sampled_at)
        rate = state.rate if state.rate is not None and state.rate > 0 else 1.0
        position += elapsed * rate
    if state.duration is not None and state.duration > 0:
        position = min(position, state.duration)
    return position


def _art_token(artwork_url: object) -> str | None:
    if not isinstance(artwork_url, str) or not artwork_url:
        return None
    return hashlib.sha1(artwork_url.encode()).hexdigest()[:16]


def _identity(state: "MediaState") -> str:
    return "|".join(p for p in (state.artist, state.album, state.title) if p)


def effective_art_token(state: "MediaState", sources: list[str]) -> str | None:
    """With online lookup on, a track without art of its own still gets a token
    so the client requests art; the daemon resolves it lazily."""
    if state.art_token is not None:
        return state.art_token
    if "itunes" in sources:
        ident = _identity(state)
        if ident:
            return "id:" + hashlib.sha1(ident.encode()).hexdigest()[:16]
    return None


class ItunesArtResolver:
    """Misses are cached too, so each track is looked up at most once."""

    _USER_AGENT = "deckd/1.0 (+https://github.com/jonocodes/deckd)"
    # iTunes returns 100px thumbs; the mzstatic CDN honours arbitrary sizes in
    # the ``<N>x<N>bb`` path segment.
    _ART_SIZE = 600

    def __init__(self, cache_cap: int = 128) -> None:
        self._cache: dict[str, tuple[str, bytes] | None] = {}
        self._cache_cap = cache_cap

    async def resolve(self, state: "MediaState") -> tuple[str, bytes] | None:
        ident = _identity(state)
        if not ident:
            return None
        if ident in self._cache:
            return self._cache[ident]
        result = await asyncio.to_thread(self._resolve_sync, state.artist, state.album, state.title)
        if len(self._cache) >= self._cache_cap:
            self._cache.pop(next(iter(self._cache)))
        self._cache[ident] = result
        return result

    def clear(self) -> None:
        self._cache.clear()

    def _get_json(self, url: str) -> dict:
        request = Request(url, headers={"User-Agent": self._USER_AGENT})
        with urlopen(request, timeout=4.0) as response:
            return json.loads(response.read())

    def _get_image(self, url: str) -> tuple[str, bytes]:
        request = Request(url, headers={"User-Agent": self._USER_AGENT})
        with urlopen(request, timeout=4.0) as response:
            return response.headers.get_content_type(), response.read()

    def _resolve_sync(
        self, artist: str | None, album: str | None, title: str | None
    ) -> tuple[str, bytes] | None:
        # Prefer artist+album (album entity); fall back to artist+track.
        term = " ".join(p for p in (artist, album or title) if p).strip()
        if not term:
            return None
        entity = "album" if album else "song"
        url = "https://itunes.apple.com/search?" + urlencode(
            {"term": term, "entity": entity, "limit": 1}
        )
        try:
            data = self._get_json(url)
        except Exception as exc:
            log.debug("iTunes search failed for %r: %s", term, exc)
            return None
        results = data.get("results") or []
        if not results:
            return None
        art_url = results[0].get("artworkUrl100")
        if not isinstance(art_url, str) or not art_url:
            return None
        art_url = art_url.replace("100x100bb", f"{self._ART_SIZE}x{self._ART_SIZE}bb")
        try:
            return self._get_image(art_url)
        except Exception as exc:
            log.debug("iTunes art fetch failed for %r: %s", art_url, exc)
            return None


class MediaBackend:
    async def read(self) -> MediaState:
        raise NotImplementedError

    async def command(self, command: str, value: float) -> None:
        raise NotImplementedError

    async def art(self) -> tuple[str, bytes] | None:
        return None


class VlcHttpBackend(MediaBackend):
    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8080,
        password_ref: str | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.password_ref = password_ref

    def _password(self) -> str | None:
        return os.environ.get(self.password_ref) if self.password_ref else None

    def _authorized_request(self, path: str) -> Request:
        request = Request(f"http://{self.host}:{self.port}{path}")
        password = self._password()
        if password is not None:
            token = base64.b64encode(f":{password}".encode()).decode()
            request.add_header("Authorization", f"Basic {token}")
        return request

    def _request(self, path: str) -> dict:
        with urlopen(self._authorized_request(path), timeout=1.0) as response:
            return json.loads(response.read())

    def _request_raw(self, path: str) -> tuple[str, bytes]:
        with urlopen(self._authorized_request(path), timeout=2.0) as response:
            return response.headers.get_content_type(), response.read()

    async def read(self) -> MediaState:
        try:
            data = await asyncio.to_thread(self._request, "/requests/status.json")
        except Exception as exc:
            log.debug("VLC HTTP state unavailable: %s", exc)
            return MediaState(available=False, stale=True)
        information = data.get("information", {})
        meta = information.get("meta", {})
        category_meta = information.get("category", {}).get("meta", {})
        if not isinstance(meta, dict):
            meta = {}
        if not isinstance(category_meta, dict):
            category_meta = {}
        combined_meta = {**category_meta, **meta}
        length = data.get("length")
        time = data.get("time")
        volume = data.get("volume")
        artwork_url = combined_meta.get("artwork_url")
        return MediaState(
            available=True,
            stale=False,
            playing=data.get("state") == "playing",
            position=float(time) if isinstance(time, (int, float)) else None,
            duration=float(length) if isinstance(length, (int, float)) else None,
            volume=round(float(volume) / 256 * 100) if isinstance(volume, (int, float)) else None,
            rate=float(data["rate"]) if isinstance(data.get("rate"), (int, float)) else None,
            title=combined_meta.get("title"),
            artist=combined_meta.get("artist"),
            album=combined_meta.get("album"),
            art_token=_art_token(artwork_url),
        )

    async def art(self) -> tuple[str, bytes] | None:
        try:
            return await asyncio.to_thread(self._request_raw, "/art")
        except Exception as exc:
            log.debug("VLC art unavailable: %s", exc)
            return None

    async def command(self, command: str, value: float) -> None:
        if command == "volume":
            params = {"command": "volume", "val": str(round(value / 100 * 256))}
        elif command == "rate":
            params = {"command": "rate", "val": str(max(0.1, value))}
        elif command == "seek":
            # VLC's seek takes an absolute time in seconds.
            params = {"command": "seek", "val": str(max(0, round(value)))}
        else:
            raise ValueError(f"unsupported media command: {command}")
        await asyncio.to_thread(self._request, f"/requests/status.json?{urlencode(params)}")


class MediaManager:
    def __init__(self, art_resolver: ItunesArtResolver | None = None) -> None:
        self._backends: dict[str, MediaBackend] = {}
        self._latest: dict[str, MediaState] = {}
        self._art_resolver = art_resolver or ItunesArtResolver()

    def backend_for(self, key: str, *, host: str, port: int, password_ref: str | None) -> MediaBackend:
        backend = self._backends.get(key)
        if backend is None:
            backend = VlcHttpBackend(host, port, password_ref)
            self._backends[key] = backend
        return backend

    async def read(self, key: str, *, host: str, port: int, password_ref: str | None) -> MediaState:
        state = await self.backend_for(key, host=host, port=port, password_ref=password_ref).read()
        self._latest[key] = state
        return state

    async def command(self, key: str, command: str, value: float, *, host: str, port: int, password_ref: str | None) -> None:
        await self.backend_for(key, host=host, port=port, password_ref=password_ref).command(command, value)

    async def art(
        self,
        key: str,
        *,
        host: str,
        port: int,
        password_ref: str | None,
        sources: list[str],
    ) -> tuple[str, bytes] | None:
        state = self._latest.get(key)
        if "vlc" in sources and state is not None and state.art_token is not None:
            art = await self.backend_for(key, host=host, port=port, password_ref=password_ref).art()
            if art is not None:
                return art
        if "itunes" in sources and state is not None:
            art = await self._art_resolver.resolve(state)
            if art is not None:
                return art
        return None

    def stop(self) -> None:
        self._backends.clear()
        self._latest.clear()
        self._art_resolver.clear()
