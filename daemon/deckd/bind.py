"""Bind-address specs (literal IPs or ``iface:<name>``) and pairing URLs."""
from __future__ import annotations

import ipaddress
import logging
import socket
from dataclasses import dataclass
from typing import Callable, Iterable

log = logging.getLogger("deckd.bind")

# Loopback only, so a fresh install is invisible on the LAN before
# token auth is configured.
DEFAULT_BIND: tuple[str, ...] = ("127.0.0.1", "::1")

IFACE_PREFIX = "iface:"


@dataclass(frozen=True)
class ResolvedBind:
    """One listen address. ``original`` is the spec the operator wrote."""

    host: str
    family: int
    original: str
    iface: str | None = None

    @property
    def is_ipv6(self) -> bool:
        return self.family == socket.AF_INET6


def parse_bind_specs(specs: Iterable[str] | None) -> tuple[str, ...]:
    """Validate and normalise the bind list without resolving interfaces.

    Strict: a typo is an error, never a silent fallback to another bind.
    """
    if not specs:
        return DEFAULT_BIND
    seen: set[str] = set()
    out: list[str] = []
    for raw in specs:
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError(f"bind spec must be a non-empty string, got {raw!r}")
        spec = raw.strip()
        if spec in seen:
            continue
        seen.add(spec)
        if spec.startswith(IFACE_PREFIX):
            name = spec[len(IFACE_PREFIX) :].strip()
            if not name:
                raise ValueError(
                    f"bind spec {spec!r}: '{IFACE_PREFIX}' requires an interface name"
                )
            out.append(f"{IFACE_PREFIX}{name}")
            continue
        # CIDR is accepted; the prefix length is dropped.
        try:
            ip = ipaddress.ip_interface(spec)
        except ValueError as exc:
            raise ValueError(
                f"bind spec {spec!r} is not a valid IP address or "
                f"'{IFACE_PREFIX}<name>' spec: {exc}"
            ) from exc
        out.append(str(ip.ip))
    return tuple(out)


def resolve_bind(specs: Iterable[str] | None) -> list[ResolvedBind]:
    """Expand bind specs to ``ResolvedBind`` records.

    Errors raise ``ValueError`` so the daemon fails at startup rather than
    falling back to a less specific bind.
    """
    parsed = parse_bind_specs(specs)
    out: list[ResolvedBind] = []
    for spec in parsed:
        if spec.startswith(IFACE_PREFIX):
            name = spec[len(IFACE_PREFIX) :]
            iface_ips = _iface_addresses(name)
            if not iface_ips:
                raise ValueError(
                    f"bind spec '{spec}': interface {name!r} has no usable "
                    f"IPv4/IPv6 addresses (missing or down?)"
                )
            for host, family in iface_ips:
                out.append(
                    ResolvedBind(host=host, family=family, original=spec, iface=name)
                )
            continue
        try:
            ip = ipaddress.ip_address(spec)
        except ValueError as exc:
            raise ValueError(f"bind spec {spec!r} did not parse: {exc}") from exc
        family = socket.AF_INET6 if ip.version == 6 else socket.AF_INET
        out.append(ResolvedBind(host=spec, family=family, original=spec))
    return out


def _iface_addresses(name: str) -> list[tuple[str, int]]:
    """``[(host, family), ...]`` that ``getaddrinfo`` returns for ``name``."""
    # Check the name is a real interface first: getaddrinfo treats it as
    # a hostname, and a typo can resolve somewhere unexpected.
    known = {n for _, n in socket.if_nameindex()}
    if name not in known:
        raise ValueError(
            f"interface {name!r} not found; known: "
            f"{', '.join(sorted(known)) or '(none)'}"
        )
    results: list[tuple[str, int]] = []
    try:
        infos = socket.getaddrinfo(
            name, None, type=socket.SOCK_STREAM
        )
    except socket.gaierror as exc:
        raise ValueError(f"getaddrinfo({name!r}) failed: {exc}") from exc
    for family, *_rest, sockaddr in infos:
        raw_host = sockaddr[0]
        assert isinstance(raw_host, str)
        host: str = raw_host
        # The any-address must be asked for explicitly, as a literal.
        if host == "::":
            continue
        # The ``%zone`` suffix of a link-local IPv6 address is dropped.
        if "%" in host:
            host_part, _, _zone = host.partition("%")
            host = host_part
        results.append((host, family))
    return results


def url_for(binds: Iterable[ResolvedBind], port: int, scheme: str = "http") -> str:
    """Build a pairing URL from the best resolved bind.

    Prefers non-loopback (a phone can't use ``127.0.0.1``), then IPv4,
    which phones on a LAN more often reach than v6. A wildcard bind
    becomes a LAN address of the same family, since IPv6 sockets are
    ``IPV6_V6ONLY`` and ``::`` only answers on v6.
    """
    family_priority: dict[int, int] = {socket.AF_INET: 0, socket.AF_INET6: 1}
    ranked = sorted(
        binds,
        key=lambda b: (_is_loopback(b.host), family_priority.get(b.family, 99)),
    )
    if not ranked:
        return ""
    chosen = ranked[0]
    if _is_wildcard(chosen.host):
        loopback = "::1" if chosen.is_ipv6 else "127.0.0.1"
        host = lan_address(chosen.family) or loopback
        chosen = ResolvedBind(host=host, family=chosen.family, original=chosen.original)
    return f"{scheme}://{_url_host(chosen)}:{port}/"


def _url_host(bind: ResolvedBind) -> str:
    if bind.is_ipv6:
        return f"[{bind.host}]"
    return bind.host


def _ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(host.partition("%")[0])
    except ValueError:
        return None


def _is_wildcard(host: str) -> bool:
    ip = _ip(host)
    return ip is not None and ip.is_unspecified


def _is_loopback(host: str) -> bool:
    ip = _ip(host)
    return ip is not None and ip.is_loopback


# Connecting a UDP socket only asks the kernel to pick a route and a
# source address — no packet is sent. Documentation prefixes (RFC 5737
# / RFC 3849) keep us from naming a real third party.
_ROUTE_PROBE: dict[int, tuple[str, int]] = {
    socket.AF_INET: ("192.0.2.1", 9),
    socket.AF_INET6: ("2001:db8::1", 9),
}


def lan_address(
    family: int,
    *,
    route_source: Callable[[int], str | None] | None = None,
    host_addresses: Callable[[int], list[str]] | None = None,
) -> str | None:
    """An address of ``family`` a LAN client can reach, or ``None``.

    The default route's source address first; then the hostname's own
    addresses, for a LAN with no default route.
    """
    route_source = route_source or _route_source
    host_addresses = host_addresses or _hostname_addresses
    first = route_source(family)
    if first is not None and _usable(first, family):
        return first
    for candidate in host_addresses(family):
        if _usable(candidate, family):
            return candidate
    return None


def _usable(host: str, family: int) -> bool:
    ip = _ip(host)
    if ip is None or (ip.version == 6) != (family == socket.AF_INET6):
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        # ``::ffff:a.b.c.d`` is really v4; a V6ONLY socket won't see it.
        return False
    return not (ip.is_loopback or ip.is_link_local or ip.is_unspecified)


def _route_source(family: int) -> str | None:
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as sock:
            sock.connect(_ROUTE_PROBE[family])
            return str(sock.getsockname()[0])
    except (OSError, KeyError):
        return None


def _hostname_addresses(family: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(
            socket.gethostname(), None, family, socket.SOCK_STREAM
        )
    except OSError:
        return []
    return [str(info[4][0]).partition("%")[0] for info in infos]
