"""Linux AppImage launcher helpers (entry point: ``packaging/linux/launcher.py``)."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from .app_bundle import (
    DEFAULT_PORT,
    app_argv,
    bundle_version,
    client_dist,
    decks_src,
    resource_root,
)
from .app_bundle import overlay_src as _overlay_src
from .app_bundle import seed_decks as _seed_decks

__all__ = [
    "APP_NAME",
    "DEFAULT_PORT",
    "EXTRACT_INTEGRATION_FLAG",
    "app_argv",
    "build_argv",
    "bundle_version",
    "client_dist",
    "data_dir",
    "default_log_file",
    "extract_integration",
    "integration_src",
    "decks_src",
    "overlay_src",
    "prepare",
    "resource_root",
    "seed_decks",
]

APP_NAME = "deckd"

# The install helper's fallback when the runtime's own `--appimage-extract`
# never reaches it, e.g. under a binfmt wrapper like NixOS's `programs.appimage`.
EXTRACT_INTEGRATION_FLAG = "--extract-integration"


def data_dir() -> Path:
    """Decks are seeded here: the editor saves back to disk but the payload is read-only squashfs."""
    base = os.environ.get("XDG_DATA_HOME", "").strip()
    root = Path(base) if base else Path.home() / ".local" / "share"
    return root / APP_NAME


def default_log_file() -> Path:
    """An AppImage launched from XDG autostart has no journal for stderr."""
    return data_dir() / f"{APP_NAME}.log"


def overlay_src(root: Path) -> Path:
    return _overlay_src(root, "linux")


def integration_src() -> Path:
    """The AppImage recipe puts these under ``usr/share`` beside the frozen ``usr/bin/deckd``."""
    return Path(sys.executable).resolve().parents[1] / "share" / "deckd" / "integration"


def extract_integration(dest: Path) -> None:
    src = integration_src()
    if not src.is_dir():
        raise FileNotFoundError(f"no bundled integration assets at {src}")
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dest, dirs_exist_ok=True)


def seed_decks(src: Path, dest: Path, *, overlay: Path | None = None) -> bool:
    return _seed_decks(src, dest, overlay=overlay, overlay_suffix="linux")


def prepare() -> tuple[Path, Path, Path]:
    """Returns (decks_dir, client_dist, log_file)."""
    root = resource_root()
    decks_dir = data_dir() / "decks"
    seed_decks(decks_src(root), decks_dir, overlay=overlay_src(root))
    log_file = default_log_file()
    log_file.parent.mkdir(parents=True, exist_ok=True)
    return decks_dir, client_dist(root), log_file


def build_argv(extra: list[str] | None = None) -> list[str]:
    decks_dir, web, log_file = prepare()
    return app_argv(decks_dir=decks_dir, client_dist=web, log_file=log_file) + list(extra or [])
