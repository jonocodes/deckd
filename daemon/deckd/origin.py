"""Which browser origins may talk to the daemon.

The password is optional (``--no-auth``) and some routes are open, so the
daemon also refuses requests a web page on another site makes on a visitor's
behalf. A browser stamps ``Origin`` on those; non-browser clients (``deckctl``,
scripts) send none and are let through.
"""

from __future__ import annotations

from typing import Iterable, Mapping
from urllib.parse import urlsplit

_DEFAULT_PORTS = {"http": 80, "https": 443}

Origin = tuple[str, str, int]


def parse_origin(value: str) -> Origin | None:
    """``(scheme, host, port)`` for an ``http(s)://host[:port]`` origin, else ``None``
    (including the opaque ``null`` a sandboxed frame or ``file://`` page sends)."""
    try:
        parts = urlsplit(value.strip())
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS or not parts.hostname:
        return None
    if parts.path not in ("", "/") or parts.query or parts.fragment or parts.username:
        return None
    return scheme, parts.hostname.lower(), port or _DEFAULT_PORTS[scheme]


def normalize_allowed_origins(values: Iterable[str]) -> frozenset[Origin]:
    """Validate ``--allow-origin`` values; raises ``ValueError`` naming the bad one."""
    allowed: set[Origin] = set()
    for value in values:
        origin = parse_origin(value)
        if origin is None:
            raise ValueError(
                f"--allow-origin {value!r}: expected scheme://host[:port], "
                "e.g. http://192.168.1.5:5173"
            )
        allowed.add(origin)
    return frozenset(allowed)


def _host_matches(host_header: str, origin: Origin) -> bool:
    scheme, host, port = origin
    try:
        parts = urlsplit(f"//{host_header.strip()}")
        header_port = parts.port
    except ValueError:
        return False
    if not parts.hostname:
        return False
    return (parts.hostname.lower(), header_port or _DEFAULT_PORTS[scheme]) == (host, port)


def is_same_origin(origin: Origin, headers: Mapping[str, str]) -> bool:
    """True when ``origin`` names the host the request was sent to.

    ``X-Forwarded-Host`` counts too, for a TLS proxy that rewrites ``Host``.
    Trusting it is safe here: a page can't set it on a cross-site request
    without a CORS preflight, which the daemon never grants.
    """
    candidates = [headers.get("Host"), (headers.get("X-Forwarded-Host") or "").split(",")[0]]
    return any(c and _host_matches(c, origin) for c in candidates)
