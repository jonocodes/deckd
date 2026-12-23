"""macOS app helpers, kept AppKit-free so they test on Linux; ``packaging/macos/menubar.py`` is the thin wrapper."""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import threading
from pathlib import Path
from typing import Protocol

from .app_bundle import (
    DEFAULT_PORT,
    app_argv,
    bundle_version,
    client_dist,
    decks_src,
    resource_root,
    seed_decks,
)

__all__ = [
    "ACCESSIBILITY_SETTINGS_URL",
    "BUNDLE_ID",
    "DEFAULT_PORT",
    "GRANT_ACCESSIBILITY_TITLE",
    "APP_SUPPORT_DIRNAME",
    "LAN_DEFAULTS_KEY",
    "LanAccess",
    "ServerRunner",
    "app_argv",
    "app_support_dir",
    "bundle_info_plist",
    "bundle_version",
    "client_dist",
    "default_log_file",
    "decks_src",
    "overlay_src",
    "resource_root",
    "seed_decks",
]

log = logging.getLogger("deckd.macos_app")

BUNDLE_ID = "com.deckd.daemon"

# Decks are seeded here because the bundle is read-only. The password stays
# at ``~/.config/deckd/password`` so the app and a CLI run share one secret.
APP_SUPPORT_DIRNAME = "deckd"

# User-defaults key for the menu's "Allow LAN access" choice. Documented
# (`defaults write com.deckd.daemon AllowLAN -bool true`), so don't rename.
LAN_DEFAULTS_KEY = "AllowLAN"

# The menu item shown while Accessibility is missing. The phone's
# missing-permission banner and docs/GUIDE.md name it, so keep them in step.
GRANT_ACCESSIBILITY_TITLE = "Grant Accessibility permission…"

# Opens System Settings → Privacy & Security → Accessibility directly.
ACCESSIBILITY_SETTINGS_URL = (
    "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
)


def overlay_src(root: Path) -> Path:
    from .app_bundle import overlay_src as _overlay_src

    return _overlay_src(root, "macos")


class _BoolDefaults(Protocol):
    """The slice of ``NSUserDefaults`` that ``LanAccess`` uses."""

    def objectForKey_(self, key: str) -> object | None: ...
    def setBool_forKey_(self, value: bool, key: str) -> None: ...


class LanAccess:
    """On by default so a fresh install reaches a phone straight away; the
    password still gates every client."""

    def __init__(self, defaults: _BoolDefaults) -> None:
        self._defaults = defaults

    @property
    def enabled(self) -> bool:
        # ``boolForKey_`` would report a never-written key as an explicit off.
        saved = self._defaults.objectForKey_(LAN_DEFAULTS_KEY)
        return True if saved is None else bool(saved)

    def toggle(self) -> bool:
        new = not self.enabled
        self._defaults.setBool_forKey_(new, LAN_DEFAULTS_KEY)
        return new

    def bind(self) -> list[str] | None:
        return ["0.0.0.0"] if self.enabled else None


def menubar_icon_paths(root: Path) -> tuple[Path, Path] | None:
    candidates = (root, root / "packaging" / "macos")
    for base in candidates:
        one_x = base / "deckd-menubar.png"
        if one_x.is_file():
            return one_x, base / "deckd-menubar@2x.png"
    return None


def app_support_dir() -> Path:
    return Path.home() / "Library" / "Application Support" / APP_SUPPORT_DIRNAME


def default_log_file() -> Path:
    return Path.home() / "Library" / "Logs" / "deckd.log"


def bundle_info_plist(version: str) -> dict[str, object]:
    """``NSAppleEventsUsageDescription`` is load-bearing: macOS attributes
    osascript's Apple Events to the bundle, and without it can't show the
    Automation prompt, so it silently refuses them (-1743)."""
    return {
        "LSUIElement": True,
        "CFBundleName": "deckd",
        "CFBundleDisplayName": "deckd",
        "CFBundleShortVersionString": version,
        "CFBundleVersion": version,
        "LSMinimumSystemVersion": "12.0",
        "NSHighResolutionCapable": True,
        "NSAppleEventsUsageDescription": (
            "deckd sends keystrokes and focuses windows through System "
            "Events, and runs the AppleScripts your deck buttons name, "
            "when you press buttons on your deck."
        ),
    }


class ServerRunner:
    """AppKit owns the main thread, so the server gets its own loop on a daemon thread."""

    def __init__(self, args: argparse.Namespace) -> None:
        self._args = args
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task[None] | None = None
        self._server: object | None = None
        self._error: BaseException | None = None
        self._ready = threading.Event()

    @property
    def error(self) -> BaseException | None:
        return self._error

    def wait_ready(self, timeout: float | None = None) -> bool:
        """Also returns if the thread exits first; check ``error``."""
        return self._ready.wait(timeout)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._error = None
        self._ready.clear()
        self._thread = threading.Thread(
            target=self._run, name="deckd-server", daemon=True
        )
        self._thread.start()

    def _run(self) -> None:
        from .__main__ import build_server, serve

        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            self._server = build_server(self._args)
            loop.run_until_complete(
                serve(
                    self._server,  # type: ignore[arg-type]
                    install_signal_handlers=False,
                    on_started=self._on_started,
                )
            )
        except BaseException as exc:  # noqa: BLE001 — surfaced via ``error``
            self._error = exc
            log.exception("deckd server thread exited")
        finally:
            self._loop = None
            self._task = None
            self._server = None
            loop.close()
            self._ready.set()

    def _on_started(self, task: asyncio.Task[None]) -> None:
        self._task = task
        self._ready.set()

    def stop(self, timeout: float = 5.0) -> None:
        loop = self._loop
        task = self._task
        if loop is not None and not loop.is_closed() and task is not None:
            loop.call_soon_threadsafe(task.cancel)
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        self._thread = None
