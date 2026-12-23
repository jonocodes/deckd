"""Platform-independent pieces of the packaged desktop apps, kept here so they test on any host."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

DEFAULT_PORT = 8765


def resource_root() -> Path:
    """Falls back to the repo root so packaging entry points run without freezing."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parents[2]


def client_dist(root: Path) -> Path:
    """``client/dist`` is bundled as ``web``."""
    return root / "web"


def decks_src(root: Path) -> Path:
    return root / "decks"


def overlay_src(root: Path, suffix: str) -> Path:
    return root / f"decks.{suffix}"


def bundle_version() -> str:
    """Release CI sets ``DECKD_VERSION`` to the tag (minus ``v``) so artifact names match it exactly."""
    override = os.environ.get("DECKD_VERSION", "").strip()
    if override:
        return override
    from . import __version__

    return __version__


def seed_decks(
    src: Path, dest: Path, *, overlay: Path | None = None, overlay_suffix: str = "macos"
) -> bool:
    """Never overwrites an existing ``dest``, so hand-edited decks survive upgrades."""
    if dest.exists():
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dest)
    if overlay is not None and overlay.is_dir():
        overlay_dest = dest.parent / f"{dest.name}.{overlay_suffix}"
        if not overlay_dest.exists():
            shutil.copytree(overlay, overlay_dest)
    return True


def app_argv(
    *,
    decks_dir: Path,
    client_dist: Path,
    port: int = DEFAULT_PORT,
    bind: list[str] | None = None,
    password_file: Path | None = None,
    log_file: Path | None = None,
    verbose: bool = False,
) -> list[str]:
    argv = [
        "--decks-dir", str(decks_dir),
        "--client-dist", str(client_dist),
        "--port", str(port),
    ]
    for addr in bind or []:
        argv += ["--bind", addr]
    if password_file is not None:
        argv += ["--password-file", str(password_file)]
    if log_file is not None:
        argv += ["--log-file", str(log_file)]
    if verbose:
        argv.append("--verbose")
    return argv
