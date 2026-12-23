"""Unit tests for the macOS ``desktop`` icon source (``MacAppIconIndex``).

The macOS analogue of ``test_desktop_icons.py``: every test builds fake
``*.app`` bundles (just ``Contents/Info.plist`` and maybe an ``.icns``)
under ``tmp_path`` and injects fake converters, so nothing calls ``sips``
or AppKit and nothing reads the host's real ``/Applications``.
"""
from __future__ import annotations

import os
import plistlib
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "daemon"))

from deckd.desktop_icons import DesktopIconIndex, default_icon_index
from deckd.mac_app_icons import MacAppIconIndex, default_app_roots


def _bundle(root: Path, stem: str, plist: dict | None, *, icns: str | None = None) -> Path:
    app = root / f"{stem}.app"
    contents = app / "Contents"
    (contents / "Resources").mkdir(parents=True, exist_ok=True)
    if plist is not None:
        (contents / "Info.plist").write_bytes(plistlib.dumps(plist))
    if icns is not None:
        (contents / "Resources" / icns).write_bytes(b"icns:" + stem.encode())
    return app


class FakeConverters:
    """Records conversions; writes a recognisable payload instead of a PNG."""

    def __init__(self, *, icns_ok: bool = True, bundle_ok: bool = True) -> None:
        self.icns_ok = icns_ok
        self.bundle_ok = bundle_ok
        self.icns_calls: list[tuple[Path, Path]] = []
        self.bundle_calls: list[tuple[Path, Path]] = []

    def icns(self, src: Path, dest: Path) -> bool:
        self.icns_calls.append((src, dest))
        if not self.icns_ok:
            return False
        dest.write_bytes(b"png-from-icns:" + src.read_bytes())
        return True

    def bundle(self, app: Path, dest: Path) -> bool:
        self.bundle_calls.append((app, dest))
        if not self.bundle_ok:
            return False
        dest.write_bytes(b"png-from-appkit:" + app.name.encode())
        return True


def _index(roots: list[Path], cache: Path, conv: FakeConverters, **kw) -> MacAppIconIndex:
    return MacAppIconIndex(
        roots,
        cache_dir=cache,
        icns_to_png=conv.icns,
        bundle_to_png=conv.bundle,
        **kw,
    )


def test_lists_apps_by_bundle_id_and_name(tmp_path: Path) -> None:
    apps = tmp_path / "Applications"
    _bundle(apps, "Firefox", {"CFBundleIdentifier": "org.mozilla.firefox", "CFBundleName": "Firefox"})
    _bundle(
        apps,
        "Visual Studio Code",
        {"CFBundleIdentifier": "com.microsoft.VSCode", "CFBundleName": "Code", "CFBundleDisplayName": "VS Code"},
    )
    _bundle(apps, "Bare", {"CFBundleIdentifier": "com.example.bare"})

    listed = _index([apps], tmp_path / "cache", FakeConverters()).apps()

    assert [(a.id, a.name) for a in listed] == [
        ("com.example.bare", "Bare"),  # no name keys: the bundle stem
        ("org.mozilla.firefox", "Firefox"),
        ("com.microsoft.VSCode", "VS Code"),  # display name beats bundle name
    ]


def test_skips_bundles_without_id_or_plist_and_non_bundles(tmp_path: Path) -> None:
    apps = tmp_path / "Applications"
    _bundle(apps, "NoId", {"CFBundleName": "No Id"})
    _bundle(apps, "NoPlist", None)
    broken = _bundle(apps, "Broken", None)
    (broken / "Contents" / "Info.plist").write_bytes(b"not a plist")
    _bundle(apps, "Odd", {"CFBundleIdentifier": "../../etc/passwd"})  # unsafe as a cache filename
    (apps / "README.txt").write_text("hi")
    _bundle(apps, "Good", {"CFBundleIdentifier": "com.example.good"})

    assert [a.id for a in _index([apps], tmp_path / "c", FakeConverters()).apps()] == ["com.example.good"]


def test_keeps_menu_bar_agents(tmp_path: Path) -> None:
    apps = tmp_path / "Applications"
    _bundle(apps, "Bar", {"CFBundleIdentifier": "com.example.bar", "LSUIElement": True})

    assert [a.id for a in _index([apps], tmp_path / "c", FakeConverters()).apps()] == ["com.example.bar"]


def test_scans_one_level_of_subfolders_only(tmp_path: Path) -> None:
    apps = tmp_path / "Applications"
    _bundle(apps / "Utilities", "Terminal", {"CFBundleIdentifier": "com.apple.Terminal"})
    _bundle(apps / "Home Manager Apps", "Kitty", {"CFBundleIdentifier": "net.kovidgoyal.kitty"})
    _bundle(apps / "a" / "b", "Deep", {"CFBundleIdentifier": "com.example.deep"})
    # A bundle's own nested apps (helpers) are never listed.
    outer = _bundle(apps, "Outer", {"CFBundleIdentifier": "com.example.outer"})
    _bundle(outer / "Contents" / "Library", "Helper", {"CFBundleIdentifier": "com.example.helper"})

    ids = {a.id for a in _index([apps], tmp_path / "c", FakeConverters()).apps()}

    assert ids == {"com.apple.Terminal", "net.kovidgoyal.kitty", "com.example.outer"}


def test_earlier_root_wins_for_same_id(tmp_path: Path) -> None:
    first, second = tmp_path / "one", tmp_path / "two"
    _bundle(first, "Firefox", {"CFBundleIdentifier": "org.mozilla.firefox", "CFBundleName": "Firefox"})
    _bundle(second, "Firefox Copy", {"CFBundleIdentifier": "org.mozilla.firefox", "CFBundleName": "Copy"})

    listed = _index([first, second, tmp_path / "missing"], tmp_path / "c", FakeConverters()).apps()

    assert [(a.id, a.name) for a in listed] == [("org.mozilla.firefox", "Firefox")]


def test_listing_never_converts_icons(tmp_path: Path) -> None:
    apps = tmp_path / "Applications"
    _bundle(apps, "Firefox", {"CFBundleIdentifier": "org.mozilla.firefox", "CFBundleIconFile": "firefox"}, icns="firefox.icns")
    conv = FakeConverters()

    _index([apps], tmp_path / "c", conv).apps()

    assert conv.icns_calls == [] and conv.bundle_calls == []
    assert not (tmp_path / "c").exists()


def test_icns_converted_once_into_cache(tmp_path: Path) -> None:
    apps = tmp_path / "Applications"
    _bundle(apps, "Firefox", {"CFBundleIdentifier": "org.mozilla.firefox", "CFBundleIconFile": "firefox"}, icns="firefox.icns")
    conv = FakeConverters()
    index = _index([apps], tmp_path / "cache", conv)

    path = index.icon_path("org.mozilla.firefox")

    assert path == tmp_path / "cache" / "org.mozilla.firefox.png"
    assert path.read_bytes() == b"png-from-icns:icns:Firefox"
    assert [src.name for src, _ in conv.icns_calls] == ["firefox.icns"]  # extension added
    assert conv.bundle_calls == []
    # Second request is served from the cache.
    assert index.icon_path("org.mozilla.firefox") == path
    assert len(conv.icns_calls) == 1
    # Only the PNG is left behind — no temp files.
    assert sorted(p.name for p in (tmp_path / "cache").iterdir()) == ["org.mozilla.firefox.png"]


def test_icon_file_with_extension_is_used_as_is(tmp_path: Path) -> None:
    apps = tmp_path / "Applications"
    _bundle(apps, "VLC", {"CFBundleIdentifier": "org.videolan.vlc", "CFBundleIconFile": "VLC.icns"}, icns="VLC.icns")
    conv = FakeConverters()

    assert _index([apps], tmp_path / "c", conv).icon_path("org.videolan.vlc") is not None
    assert [src.name for src, _ in conv.icns_calls] == ["VLC.icns"]


def test_reconverts_when_source_icon_changes(tmp_path: Path) -> None:
    apps = tmp_path / "Applications"
    app = _bundle(apps, "Firefox", {"CFBundleIdentifier": "org.mozilla.firefox", "CFBundleIconFile": "firefox"}, icns="firefox.icns")
    icns = app / "Contents" / "Resources" / "firefox.icns"
    conv = FakeConverters()
    index = _index([apps], tmp_path / "c", conv)
    index.icon_path("org.mozilla.firefox")

    # An app update replaces the icon. Its mtime may even be *older* than
    # our cache (a copied bundle keeps its build-time mtime), so any change
    # counts, not just a newer one.
    icns.write_bytes(b"icns:v2")
    os.utime(icns, (1_000_000, 1_000_000))
    path = index.icon_path("org.mozilla.firefox")

    assert len(conv.icns_calls) == 2
    assert path is not None and path.read_bytes() == b"png-from-icns:icns:v2"


def test_assets_car_only_app_falls_back_to_appkit(tmp_path: Path) -> None:
    apps = tmp_path / "System" / "Applications"
    app = _bundle(apps, "Calculator", {"CFBundleIdentifier": "com.apple.calculator", "CFBundleIconName": "AppIcon"})
    (app / "Contents" / "Resources" / "Assets.car").write_bytes(b"car")
    conv = FakeConverters()

    path = _index([apps], tmp_path / "c", conv).icon_path("com.apple.calculator")

    assert path is not None and path.read_bytes() == b"png-from-appkit:Calculator.app"
    assert conv.icns_calls == []
    assert [a for a, _ in conv.bundle_calls] == [app]


def test_asset_catalog_beats_a_stub_icns(tmp_path: Path) -> None:
    """macOS 26's Books ships a ~2 KB placeholder ``AppIcon.icns`` next to
    the real icon in ``Assets.car``; ``sips`` renders the stub blank. When
    the bundle has an asset catalog, AppKit (what Finder shows) wins."""
    apps = tmp_path / "System" / "Applications"
    app = _bundle(
        apps,
        "Books",
        {"CFBundleIdentifier": "com.apple.iBooksX", "CFBundleIconFile": "AppIcon", "CFBundleIconName": "AppIcon"},
        icns="AppIcon.icns",
    )
    (app / "Contents" / "Resources" / "Assets.car").write_bytes(b"car")
    conv = FakeConverters()

    path = _index([apps], tmp_path / "c", conv).icon_path("com.apple.iBooksX")

    assert path is not None and path.read_bytes() == b"png-from-appkit:Books.app"
    assert conv.icns_calls == []


def test_asset_catalog_app_falls_back_to_icns_when_appkit_fails(tmp_path: Path) -> None:
    apps = tmp_path / "Applications"
    app = _bundle(
        apps,
        "Both",
        {"CFBundleIdentifier": "com.example.both", "CFBundleIconFile": "AppIcon", "CFBundleIconName": "AppIcon"},
        icns="AppIcon.icns",
    )
    (app / "Contents" / "Resources" / "Assets.car").write_bytes(b"car")
    conv = FakeConverters(bundle_ok=False)

    path = _index([apps], tmp_path / "c", conv).icon_path("com.example.both")

    assert path is not None and path.read_bytes() == b"png-from-icns:icns:Both"


def test_missing_icns_file_falls_back_to_appkit(tmp_path: Path) -> None:
    apps = tmp_path / "Applications"
    _bundle(apps, "Ghost", {"CFBundleIdentifier": "com.example.ghost", "CFBundleIconFile": "gone"})
    conv = FakeConverters()

    assert _index([apps], tmp_path / "c", conv).icon_path("com.example.ghost") is not None
    assert conv.icns_calls == [] and len(conv.bundle_calls) == 1


def test_failed_sips_falls_back_to_appkit(tmp_path: Path) -> None:
    apps = tmp_path / "Applications"
    _bundle(apps, "Odd", {"CFBundleIdentifier": "com.example.odd", "CFBundleIconFile": "odd"}, icns="odd.icns")
    conv = FakeConverters(icns_ok=False)

    path = _index([apps], tmp_path / "c", conv).icon_path("com.example.odd")

    assert path is not None and path.read_bytes() == b"png-from-appkit:Odd.app"


def test_failed_conversion_resolves_to_none(tmp_path: Path) -> None:
    apps = tmp_path / "Applications"
    _bundle(apps, "Odd", {"CFBundleIdentifier": "com.example.odd"})
    index = MacAppIconIndex(
        [apps],
        cache_dir=tmp_path / "c",
        icns_to_png=lambda src, dest: False,
        bundle_to_png=lambda app, dest: False,
    )

    assert index.icon_path("com.example.odd") is None
    assert list((tmp_path / "c").iterdir()) == []


def test_converter_exception_resolves_to_none(tmp_path: Path) -> None:
    apps = tmp_path / "Applications"
    _bundle(apps, "Odd", {"CFBundleIdentifier": "com.example.odd"})

    def boom(app: Path, dest: Path) -> bool:
        dest.write_bytes(b"partial")
        raise RuntimeError("AppKit unavailable")

    index = MacAppIconIndex([apps], cache_dir=tmp_path / "c", icns_to_png=lambda s, d: False, bundle_to_png=boom)

    assert index.icon_path("com.example.odd") is None
    assert list((tmp_path / "c").iterdir()) == []


def test_unknown_and_traversal_ids_resolve_to_none(tmp_path: Path) -> None:
    apps = tmp_path / "Applications"
    _bundle(apps, "Good", {"CFBundleIdentifier": "com.example.good"})
    conv = FakeConverters()
    index = _index([apps], tmp_path / "c", conv)

    for bad in ("not.installed", "../../etc/passwd", "/etc/passwd", ""):
        assert index.icon_path(bad) is None
    assert conv.bundle_calls == []


def test_index_refreshes_after_ttl(tmp_path: Path) -> None:
    apps = tmp_path / "Applications"
    now = [0.0]
    index = _index([apps], tmp_path / "c", FakeConverters(), ttl=30.0, clock=lambda: now[0])
    assert index.apps() == []

    _bundle(apps, "New", {"CFBundleIdentifier": "com.example.new"})
    now[0] = 10.0
    assert index.apps() == []  # still cached
    now[0] = 31.0
    assert [a.id for a in index.apps()] == ["com.example.new"]


def test_concurrent_requests_convert_once(tmp_path: Path) -> None:
    apps = tmp_path / "Applications"
    _bundle(apps, "Firefox", {"CFBundleIdentifier": "org.mozilla.firefox", "CFBundleIconFile": "firefox"}, icns="firefox.icns")
    gate = threading.Event()
    calls: list[Path] = []

    def slow(src: Path, dest: Path) -> bool:
        calls.append(src)
        gate.wait(2)
        dest.write_bytes(b"png")
        return True

    index = MacAppIconIndex([apps], cache_dir=tmp_path / "c", icns_to_png=slow, bundle_to_png=lambda a, d: False)
    results: list[Path | None] = []
    threads = [threading.Thread(target=lambda: results.append(index.icon_path("org.mozilla.firefox"))) for _ in range(4)]
    for t in threads:
        t.start()
    gate.set()
    for t in threads:
        t.join()

    assert len(calls) == 1
    assert results == [tmp_path / "c" / "org.mozilla.firefox.png"] * 4


def test_default_roots_cover_system_and_user_apps(tmp_path: Path) -> None:
    roots = default_app_roots(home=tmp_path)

    assert roots == [Path("/Applications"), Path("/System/Applications"), tmp_path / "Applications"]


@pytest.mark.parametrize(("platform", "cls"), [("darwin", MacAppIconIndex), ("linux", DesktopIconIndex)])
def test_default_index_picks_by_platform(platform: str, cls: type) -> None:
    assert isinstance(default_icon_index(platform), cls)
