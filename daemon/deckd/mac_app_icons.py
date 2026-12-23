"""macOS resolver for the ``desktop`` icon source (issue #187 on a Mac).

The macOS twin of :class:`deckd.desktop_icons.DesktopIconIndex`, with the
same interface the server consumes (``apps()`` and ``icon_path(id)``), so
``icon: {source: desktop, name: org.mozilla.firefox}`` and the editor's
**Apps** tab work on a Mac. The id is the app's ``CFBundleIdentifier``.

1. **Scan** (cheap, every ``ttl`` seconds): ``*.app`` bundles directly in
   ``/Applications``, ``/System/Applications`` and ``~/Applications``, plus
   one level of subfolders (``Utilities``, ``Home Manager Apps``, Chrome's
   ``Chrome Apps.localized``…). Only ``Contents/Info.plist`` is read:
   id = ``CFBundleIdentifier``; name = ``CFBundleDisplayName`` or
   ``CFBundleName`` or the bundle stem. Bundles with no id (or an id that
   isn't a plain reverse-DNS string) are skipped. ``LSUIElement`` /
   ``LSBackgroundOnly`` apps are *kept*: menu-bar utilities are real apps
   a deck may launch, and the picker's search copes with a longer list.
   The earliest root wins when two bundles share an id.
2. **Render** (lazy, at icon-request time — never during the scan; the
   server already calls this off the event loop): the bundle's
   ``CFBundleIconFile`` ``.icns`` is converted with ``sips`` to a 256 px
   PNG. Apps with an asset catalog (``Assets.car``) render through AppKit's
   ``NSWorkspace.iconForFile_`` instead — the catalog is what Finder shows,
   and the ``.icns`` beside it can be a blank stub (macOS 26's Books) — with
   ``sips`` as the fallback; apps whose ``sips`` run fails fall back to
   AppKit too. Results are cached in
   ``~/Library/Caches/deckd/app-icons/<id>.png``; the PNG's mtime is set to
   the source's, and it is re-rendered whenever they differ (an updated app
   can carry an *older* build-time mtime than our cache, so "newer" is not
   enough).

Like the Linux index, the icon route only serves ids found by the scan, so
a client string never becomes a filesystem path. Both converters are
injectable so tests never call ``sips`` or AppKit.
"""
from __future__ import annotations

import importlib
import logging
import os
import plistlib
import re
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger("deckd.mac_app_icons")

ICON_SIZE = 256
# Apple's bundle-id alphabet (plus ``_``, seen in the wild). Anything else
# is skipped rather than escaped: the id doubles as the cache filename.
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

# Absolute so a launchd / app-bundle PATH without /usr/bin still finds it.
_SIPS = "/usr/bin/sips" if os.path.exists("/usr/bin/sips") else "sips"

# ``(source, dest) -> ok``. ``dest`` is a temp path in the cache dir.
Converter = Callable[[Path, Path], bool]


@dataclass(frozen=True)
class MacApp:
    """One installed ``.app`` bundle. ``icns`` is where its plist says the
    ``.icns`` should be; it may not exist (``Assets.car``-only apps)."""

    id: str
    name: str
    bundle: Path
    icns: Path | None


def default_app_roots(home: Path | None = None) -> list[Path]:
    """Where installed apps live, in precedence order. ``Utilities`` and
    other one-level folders inside these are picked up by the scan."""
    home = Path.home() if home is None else home
    return [Path("/Applications"), Path("/System/Applications"), home / "Applications"]


def default_cache_dir(home: Path | None = None) -> Path:
    home = Path.home() if home is None else home
    return home / "Library" / "Caches" / "deckd" / "app-icons"


def sips_icns_to_png(src: Path, dest: Path) -> bool:
    """Convert an ``.icns`` to a ``ICON_SIZE`` px PNG with the built-in ``sips``."""
    try:
        proc = subprocess.run(
            [_SIPS, "-s", "format", "png", "-Z", str(ICON_SIZE), str(src), "--out", str(dest)],
            capture_output=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("sips failed for %s: %s", src, exc)
        return False
    return proc.returncode == 0


# AppKit drawing state (the current NSGraphicsContext) is per-thread, but
# NSWorkspace/NSImage thread-safety is only loosely documented — render one
# icon at a time. Each render is ~0.1 s, and only for apps without an .icns.
_APPKIT_LOCK = threading.Lock()


def appkit_bundle_to_png(bundle: Path, dest: Path) -> bool:
    """Render the icon Finder/Dock show for ``bundle`` (including one from
    ``Assets.car``) to a ``ICON_SIZE`` px PNG via AppKit."""
    try:
        # pyobjc ships no stubs; ``Any`` keeps pyright quiet on Linux too.
        AppKit: Any = importlib.import_module("AppKit")
        Foundation: Any = importlib.import_module("Foundation")
        objc: Any = importlib.import_module("objc")
    except ImportError:
        log.debug("AppKit unavailable; cannot render %s", bundle)
        return False
    with _APPKIT_LOCK, objc.autorelease_pool():
        image = AppKit.NSWorkspace.sharedWorkspace().iconForFile_(str(bundle))
        if image is None:
            return False
        px = ICON_SIZE
        rep = AppKit.NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
            None, px, px, 8, 4, True, False, "NSCalibratedRGBColorSpace", 0, 0
        )
        rep.setSize_((px, px))
        ctx = AppKit.NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
        AppKit.NSGraphicsContext.saveGraphicsState()
        try:
            AppKit.NSGraphicsContext.setCurrentContext_(ctx)
            image.drawInRect_fromRect_operation_fraction_(
                Foundation.NSMakeRect(0, 0, px, px), Foundation.NSZeroRect, AppKit.NSCompositingOperationCopy, 1.0
            )
            ctx.flushGraphics()
        finally:
            AppKit.NSGraphicsContext.restoreGraphicsState()
        data = rep.representationUsingType_properties_(AppKit.NSPNGFileType, {})
        if data is None:
            return False
        dest.write_bytes(bytes(data))
    return True


def _bundles(root: Path) -> list[Path]:
    """``*.app`` directly in ``root`` and in its immediate subfolders."""
    found: list[Path] = []
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return found
    for entry in entries:
        if entry.suffix == ".app":
            found.append(entry)
            continue
        try:
            if not entry.is_dir():
                continue
            found.extend(sorted(c for c in entry.iterdir() if c.suffix == ".app"))
        except OSError:
            continue
    return found


def _read_app(bundle: Path) -> MacApp | None:
    try:
        with open(bundle / "Contents" / "Info.plist", "rb") as fh:
            info = plistlib.load(fh)
    except (OSError, plistlib.InvalidFileException, ValueError, TypeError, KeyError):
        return None
    if not isinstance(info, dict):
        return None
    app_id = info.get("CFBundleIdentifier")
    if not isinstance(app_id, str) or not _SAFE_ID.match(app_id):
        return None
    name = next(
        (v for v in (info.get("CFBundleDisplayName"), info.get("CFBundleName")) if isinstance(v, str) and v.strip()),
        bundle.stem,
    )
    icon_file = info.get("CFBundleIconFile")
    icns: Path | None = None
    if isinstance(icon_file, str) and icon_file and "/" not in icon_file:
        if not icon_file.endswith(".icns"):
            icon_file += ".icns"
        icns = bundle / "Contents" / "Resources" / icon_file
    return MacApp(app_id, name.strip(), bundle, icns)


class MacAppIconIndex:
    """Lazily-built, periodically refreshed bundle-id -> icon index.

    Same shape as :class:`deckd.desktop_icons.DesktopIconIndex`: ``apps()``
    for the picker, ``icon_path(id)`` for the icon route (blocking; call
    it off the event loop).
    """

    def __init__(
        self,
        roots: Sequence[Path] | None = None,
        *,
        cache_dir: Path | None = None,
        icns_to_png: Converter = sips_icns_to_png,
        bundle_to_png: Converter = appkit_bundle_to_png,
        ttl: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._roots = list(roots) if roots is not None else None
        self._cache_dir = cache_dir if cache_dir is not None else default_cache_dir()
        self._icns_to_png = icns_to_png
        self._bundle_to_png = bundle_to_png
        self._ttl = ttl
        self._clock = clock
        self._built_at: float | None = None
        self._apps: dict[str, MacApp] = {}
        self._scan_lock = threading.Lock()
        self._render_locks: dict[str, threading.Lock] = {}
        self._render_locks_guard = threading.Lock()

    def apps(self) -> list[MacApp]:
        """Installed apps, sorted by name."""
        return sorted(self._index().values(), key=lambda a: (a.name.casefold(), a.id))

    def icon_path(self, app_id: str) -> Path | None:
        """The cached PNG for ``app_id``, rendering it first if needed."""
        app = self._index().get(app_id)
        if app is None:
            return None
        with self._render_lock(app_id):
            return self._render(app)

    def _index(self) -> dict[str, MacApp]:
        with self._scan_lock:
            now = self._clock()
            if self._built_at is None or now - self._built_at >= self._ttl:
                self._apps = self._scan()
                self._built_at = now
            return self._apps

    def _scan(self) -> dict[str, MacApp]:
        roots = self._roots if self._roots is not None else default_app_roots()
        apps: dict[str, MacApp] = {}
        for root in roots:
            for bundle in _bundles(root):
                app = _read_app(bundle)
                if app is not None and app.id not in apps:
                    apps[app.id] = app
        return apps

    def _render_lock(self, app_id: str) -> threading.Lock:
        with self._render_locks_guard:
            return self._render_locks.setdefault(app_id, threading.Lock())

    def _render(self, app: MacApp) -> Path | None:
        icns = app.icns if app.icns is not None and app.icns.is_file() else None
        car = app.bundle / "Contents" / "Resources" / "Assets.car"
        has_car = car.is_file()
        # An asset catalog is the icon macOS itself shows. Its sibling .icns
        # may be a stub: macOS 26's Books ships a ~2 KB placeholder
        # AppIcon.icns that sips renders blank. So AppKit goes first when
        # there's a catalog, and sips first otherwise (faster, no AppKit lock).
        source = car if has_car else (icns or app.bundle / "Contents" / "Info.plist")
        try:
            stamp = source.stat().st_mtime_ns
        except OSError:
            return None
        dest = self._cache_dir / f"{app.id}.png"
        try:
            cached = dest.stat()
            if cached.st_mtime_ns == stamp and cached.st_size > 0:
                return dest
        except OSError:
            pass
        try:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            log.warning("cannot create icon cache %s: %s", self._cache_dir, exc)
            return None
        tmp = self._cache_dir / f".{app.id}.{os.getpid()}.{threading.get_ident()}.png"
        try:
            if has_car:
                ok = self._bundle_to_png(app.bundle, tmp)
                if not ok and icns is not None:
                    ok = self._icns_to_png(icns, tmp)
            else:
                ok = icns is not None and self._icns_to_png(icns, tmp)
                if not ok:
                    ok = self._bundle_to_png(app.bundle, tmp)
            if not ok or not tmp.is_file() or tmp.stat().st_size == 0:
                log.debug("no icon rendered for %s (%s)", app.id, app.bundle)
                return None
            os.utime(tmp, ns=(stamp, stamp))
            os.replace(tmp, dest)
            return dest
        except Exception as exc:  # a converter blowing up must not 500 the route
            log.warning("icon render failed for %s: %s", app.id, exc)
            return None
        finally:
            tmp.unlink(missing_ok=True)
