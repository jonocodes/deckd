from __future__ import annotations

import argparse
import asyncio
import hashlib
import logging
import os
import signal
import sys
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from aiohttp import web

from . import __version__
from .auth import PasswordError, default_password_path, load_or_create_password
from .decks import DeckLoadError
from .input import (
    KeySink,
    LoggingKeySink,
    LoggingScrollSink,
    ScrollController,
    ScrollSink,
    UinputSink,
    use_keymap,
)
from .keymap import LayoutKeymaps
from .logging_setup import setup_logging
from .platform import default_backend
from .protocol import CLIENT_BUILD_META
from .media import MediaManager
from .origin import normalize_allowed_origins
from .sensors import default_sensor_manager
from .server import PortInUseError, Server


async def serve(
    server: Server,
    *,
    install_signal_handlers: bool = True,
    on_started: "Callable[[asyncio.Task[None]], None] | None" = None,
) -> None:
    """The macOS app runs this off the main thread, where ``add_signal_handler``
    is illegal, so it disables signal handlers and cancels via ``on_started``'s task."""
    loop = asyncio.get_running_loop()
    server_task = asyncio.create_task(server.start())
    server.start_focus_watcher()
    server.start_windows_watcher()
    server.start_session_state_watcher()
    # Polled so a permission granted while running clears the banner without a restart.
    server.start_health_watcher()

    if on_started is not None:
        on_started(server_task)

    if install_signal_handlers:
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, server_task.cancel)

    try:
        await server_task
    except asyncio.CancelledError:
        pass
    finally:
        await server.stop()


def _overlay_dir_for(decks_dir: Path) -> Path:
    suffix = {"darwin": "macos"}.get(sys.platform, "linux")
    return decks_dir.parent / f"{decks_dir.name}.{suffix}"


def _sink_failure_hint(exc: BaseException) -> str:
    """An AppImage user has no checkout, so the hint names the helper script they were given."""
    if isinstance(exc, PermissionError):
        return (
            " — /dev/uinput is not accessible: install the udev rule or run "
            "the Linux AppImage's install-system-integration.sh"
        )
    if isinstance(exc, FileNotFoundError):
        return " — /dev/uinput is missing: load the uinput kernel module"
    return ""


def _build_sinks() -> tuple[object | None, ScrollSink, KeySink]:
    """``DECKD_FAKE_INPUT`` exists for e2e on macOS: unlike Linux's no-evdev shim,
    nothing there can be shadowed, and ``MacKeySink`` would type into the
    developer's focused window."""
    if os.environ.get("DECKD_FAKE_INPUT"):
        logging.getLogger("deckd").warning(
            "DECKD_FAKE_INPUT set; input is logged, not injected"
        )
        return None, LoggingScrollSink(), LoggingKeySink()
    try:
        if sys.platform == "darwin":
            from .input_macos import MacKeySink, MacScrollSink

            sink = MacKeySink()
            return sink, MacScrollSink(), sink
        sink = UinputSink()
        return sink, sink, sink
    except Exception as exc:
        hint = _sink_failure_hint(exc) if sys.platform != "darwin" else ""
        logging.getLogger("deckd").warning(
            "platform sink unavailable; falling back to logging only: %s%s",
            exc,
            hint,
        )
        return None, LoggingScrollSink(), LoggingKeySink()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="deckd")
    parser.add_argument("--version", action="version", version=f"deckd {__version__}")
    parser.add_argument(
        "--bind",
        action="append",
        default=None,
        metavar="ADDR",
        help=(
            "Address (or 'iface:<name>') to bind the daemon to. Repeatable. "
            "Defaults to 127.0.0.1 + ::1 (localhost only). Examples: "
            "--bind 0.0.0.0, --bind 192.168.1.5, --bind iface:wlan0."
        ),
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8765,
        help="Listen port (issue #66). ``0`` asks the kernel to pick one.",
    )
    parser.add_argument(
        "--decks-dir",
        type=Path,
        default=Path("decks"),
        help="Directory of per-app YAML decks (one file per app + default.yaml)",
    )
    parser.add_argument(
        "--no-overlay",
        action="store_true",
        help="Skip the per-platform overlay (decks.<platform>) even if present",
    )
    parser.add_argument(
        "--no-focus",
        action="store_true",
        help="Disable the focus watcher (serve only the default deck)",
    )
    parser.add_argument(
        "--allow-while-locked",
        action="store_true",
        help=(
            "Keep actions working while the desktop session is locked "
            "(issue #160 default: locked sessions refuse presses, key/"
            "type injection, jog, trackpad, and window raising)."
        ),
    )
    parser.add_argument(
        "--client-dist",
        type=Path,
        default=None,
        help="Optional path to built client (served at /)",
    )
    parser.add_argument(
        "--password-file",
        type=Path,
        default=None,
        help=(
            "Shared password every client must present. Defaults to "
            "$XDG_CONFIG_HOME/deckd/password (~/.config/deckd/password); "
            "generated on first start if absent."
        ),
    )
    parser.add_argument(
        "--allow-origin",
        action="append",
        default=None,
        metavar="ORIGIN",
        help=(
            "Also accept browser requests from this origin (scheme://host[:port]). "
            "Repeatable. The daemon's own origin is always allowed; use this for "
            "a client served from somewhere else, e.g. built with VITE_DECKD_WS."
        ),
    )
    parser.add_argument(
        "--no-auth",
        action="store_true",
        help="Disable password auth entirely (all connections allowed)",
    )
    parser.add_argument(
        "--scroll-momentum-friction",
        type=float,
        default=0.90,
        help="Momentum decay per 60Hz frame; 0 disables momentum, values below 1 decay",
    )
    parser.add_argument(
        "--scroll-momentum-cutoff",
        type=int,
        default=20,
        help="Stop momentum when absolute velocity drops below this high-res-wheel-units/sec value",
    )
    parser.add_argument(
        "--log-format",
        choices=("text", "json"),
        default="text",
        help="Logging output format. ``json`` is structured (one JSON object per record); ``text`` is the human-readable default.",
    )
    parser.add_argument(
        "--log-file",
        type=Path,
        default=None,
        help="Append logs to this path in addition to stderr (issue #70).",
    )
    parser.add_argument(
        "--keyboard-layout",
        default=None,
        metavar="LAYOUT",
        help=(
            "XKB layout the desktop types with, e.g. de or de(nodeadkeys). "
            "Linux only. Overrides detection from GNOME, KDE, setxkbmap "
            "and localectl; set it when those report the wrong layout."
        ),
    )
    parser.add_argument("-v", "--verbose", action="store_true")
    return parser


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if not 0 <= args.scroll_momentum_friction < 1:
        parser.error("--scroll-momentum-friction must be >= 0 and < 1")
    try:
        normalize_allowed_origins(args.allow_origin or [])
    except ValueError as exc:
        parser.error(str(exc))
    return args


def build_server(args: argparse.Namespace) -> Server:
    from .bind import DEFAULT_BIND

    setup_logging(
        level=logging.DEBUG if args.verbose else logging.INFO,
        fmt=args.log_format,
    )
    if args.log_file is not None:
        from .logging_setup import JsonFormatter

        file_handler = logging.FileHandler(args.log_file)
        file_handler.setFormatter(
            JsonFormatter() if args.log_format == "json"
            else logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s")
        )
        logging.getLogger().addHandler(file_handler)

    sink, scroll_sink, key_sink = _build_sinks()
    keymaps = None
    if sys.platform != "darwin":
        keymaps = LayoutKeymaps(args.keyboard_layout)
        use_keymap(keymaps)

    focus_backend = None if args.no_focus else default_backend()
    if focus_backend is not None:
        logging.getLogger("deckd").info(
            "focus backend: %s (sys.platform=%s)",
            type(focus_backend).__name__,
            sys.platform,
        )

    overlay_dir = None if args.no_overlay else _overlay_dir_for(args.decks_dir)
    if overlay_dir is not None and overlay_dir.is_dir():
        logging.getLogger("deckd").info("loading decks overlay from %s", overlay_dir)

    if args.no_auth:
        password = None
        logging.getLogger("deckd").warning(
            "remote-client auth disabled (--no-auth); all connections allowed"
        )
    else:
        password_path = args.password_file or default_password_path()
        password = load_or_create_password(password_path)

    # ``dbus-fast`` is an optional extra (macOS skips it); every consumer skips
    # cleanly on a ``None`` factory.
    dbus_bus_factory: "Callable[[Any], Any] | None" = None
    try:
        from dbus_fast.aio import MessageBus
    except ImportError:
        logging.getLogger("deckd").warning(
            "dbus-fast not installed; D-Bus actions and MPRIS now-playing "
            "disabled (install the '[dbus]' extra to enable)"
        )
    else:
        def _make_dbus_bus(bus_type):
            return MessageBus(bus_type=bus_type)

        dbus_bus_factory = _make_dbus_bus

    # The AT-SPI accessibility bus only exists on Linux desktops.
    app_state_source_factory = None
    if dbus_bus_factory is not None and sys.platform.startswith("linux"):
        from .a11y import AtspiToggleSource

        app_state_source_factory = AtspiToggleSource

    # Test-only: lets e2e boot a real daemon with a playing player but no
    # session bus. The JSON is ``{row_id: {field: value}}``.
    fake_mpris_backend = None
    fake_mpris_path = os.environ.get("DECKD_FAKE_MPRIS")
    if fake_mpris_path:
        import json as _json

        from .mpris import build_fake_mpris

        seed = _json.loads(Path(fake_mpris_path).read_text())
        fake_mpris_backend = build_fake_mpris(seed, base_dir=Path(fake_mpris_path).parent)
        logging.getLogger("deckd").warning(
            "DECKD_FAKE_MPRIS set; injecting fake MPRIS backend from %s "
            "(%d row(s)) — test-only, no session bus opened",
            fake_mpris_path,
            len(seed),
        )

    server = Server(
        decks_dir=args.decks_dir,
        bind=args.bind if args.bind is not None else list(DEFAULT_BIND),
        port=args.port,
        scroll=ScrollController(
            sink=scroll_sink,
            momentum_friction=args.scroll_momentum_friction,
            momentum_cutoff=args.scroll_momentum_cutoff,
        ),
        key_sink=key_sink,
        dbus_bus_factory=dbus_bus_factory,
        mpris_backend=fake_mpris_backend,
        focus_backend=focus_backend,
        overlay_dir=overlay_dir,
        password=password,
        allow_while_locked=args.allow_while_locked,
        sensor_manager=default_sensor_manager(),
        media_manager=MediaManager(),
        app_state_source_factory=app_state_source_factory,
        allowed_origins=args.allow_origin or (),
        keymaps=keymaps,
    )

    if args.client_dist is not None:
        serve_client(server, args.client_dist)

    return server


def client_build_id(dist: Path) -> str:
    """A fingerprint of every file in the built client, paths included."""
    digest = hashlib.sha256()
    for path in sorted(p for p in dist.rglob("*") if p.is_file()):
        digest.update(path.relative_to(dist).as_posix().encode())
        digest.update(b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()[:16]


def serve_client(server: Server, dist: Path) -> None:
    """Must run after the daemon's routes are registered so they match first."""
    server.client_build = client_build_id(dist)
    meta = f'<meta name="{CLIENT_BUILD_META}" content="{server.client_build}">'
    shell = (dist / "index.html").read_text().replace("</head>", f"{meta}</head>", 1)

    async def client(req: web.Request) -> web.StreamResponse:
        rel = PurePosixPath(req.match_info["tail"])
        if ".." in rel.parts:
            raise web.HTTPNotFound()
        if rel.name != "index.html":
            candidate = dist / rel
            if rel.parts and candidate.is_file():
                # Vite names everything under assets/ by content hash.
                hashed = rel.parts[0] == "assets"
                cache = "public, max-age=31536000, immutable" if hashed else "no-cache"
                return web.FileResponse(candidate, headers={"Cache-Control": cache})
            # The client routes by path, so a reload of /trackpad needs index.html;
            # a missing /assets/x.js must stay a 404, not parse HTML as a script.
            if "." in rel.name:
                raise web.HTTPNotFound()
        # An installed PWA otherwise keeps a heuristically cached shell across upgrades.
        return web.Response(
            text=shell, content_type="text/html", headers={"Cache-Control": "no-store"}
        )

    server.app.router.add_get("/{tail:.*}", client)

def main() -> None:
    args = parse_args()
    try:
        server = build_server(args)
    except PasswordError as exc:
        logging.getLogger("deckd").error("%s", exc)
        raise SystemExit(2) from None
    except DeckLoadError as exc:
        logging.getLogger("deckd").error("%s", exc)
        raise SystemExit(1) from None
    try:
        asyncio.run(serve(server))
    except PortInUseError as exc:
        # The actionable message, not a raw traceback ending in Errno 98.
        logging.getLogger("deckd").error("%s", exc)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
