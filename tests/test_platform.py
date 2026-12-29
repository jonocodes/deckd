"""The X11 backend is faked at ``deckd.platform_x11._run`` rather than at
``subprocess``. The GNOME backend's bus behaviour is in
``test_platform_gnome_bus.py``."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from deckd import platform as plat
from deckd import platform_gnome, platform_x11
from deckd.platform import (
    AppInfo,
    FocusBackendUnavailable,
    UnimplementedCapability,
    WindowInfo,
)
from deckd.platform_gnome import GnomeShellFocusBackend
from deckd.platform_x11 import X11FocusBackend


def _reset_module_env(monkeypatch) -> None:
    """Pins Linux too: on darwin ``default_backend()`` short-circuits before reading the env."""
    monkeypatch.setattr(plat.sys, "platform", "linux")
    for var in ("XDG_SESSION_TYPE",):
        monkeypatch.delenv(var, raising=False)


def test_default_backend_picks_x11_on_x11_session(monkeypatch) -> None:
    """The daemon must not poll a GNOME extension that an X11 DE doesn't have."""
    _reset_module_env(monkeypatch)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    backend = plat.default_backend()
    assert isinstance(backend, X11FocusBackend)


def test_default_backend_ignores_xdg_current_desktop_when_x11(monkeypatch) -> None:
    _reset_module_env(monkeypatch)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "XFCE")
    backend = plat.default_backend()
    assert isinstance(backend, X11FocusBackend)


def test_default_backend_picks_gnome_when_no_session_type(monkeypatch) -> None:
    _reset_module_env(monkeypatch)
    backend = plat.default_backend()
    assert isinstance(backend, GnomeShellFocusBackend)


def test_default_backend_picks_gnome_on_wayland(monkeypatch) -> None:
    _reset_module_env(monkeypatch)
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    backend = plat.default_backend()
    assert isinstance(backend, GnomeShellFocusBackend)


def test_default_backend_picks_macos_on_darwin(monkeypatch) -> None:
    """A Mac shell can carry a stray ``XDG_SESSION_TYPE`` from a profile or flox env."""
    from deckd.platform_macos import MacFocusBackend

    monkeypatch.setattr(plat.sys, "platform", "darwin")
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    backend = plat.default_backend()
    assert isinstance(backend, MacFocusBackend)


@pytest.mark.asyncio
async def test_x11_backend_happy_path(monkeypatch) -> None:
    """X11 has no app_id analogue; ``wm_class`` is the identity."""
    calls: list[tuple] = []

    async def fake_run(*args: str) -> str:
        calls.append(args)
        if args[0] != "xdotool":
            raise RuntimeError(f"unexpected call: {args!r}")
        sub = args[1]
        if sub == "getactivewindow":
            return "12345678\n"
        if sub == "getwindowclassname":
            return "firefox\n"
        if sub == "getwindowname":
            return "YouTube — Mozilla Firefox\n"
        raise RuntimeError(f"unexpected xdotool subcommand: {sub}")

    monkeypatch.setattr(platform_x11, "_run", fake_run)

    app = await X11FocusBackend().get_active_app()
    assert app == AppInfo(
        app_id=None,
        wm_class="firefox",
        title="YouTube — Mozilla Firefox",
        pid=None,
    )
    assert calls == [
        ("xdotool", "getactivewindow"),
        ("xdotool", "getwindowclassname", "12345678"),
        ("xdotool", "getwindowname", "12345678"),
    ]


@pytest.mark.asyncio
async def test_x11_backend_strips_whitespace_and_empties(monkeypatch) -> None:
    async def fake_run(*args: str) -> str:
        sub = args[1]
        if sub == "getactivewindow":
            return "  42  \n"
        if sub == "getwindowclassname":
            return "   \n"
        if sub == "getwindowname":
            return "  Terminal — bash  \n"
        raise AssertionError(sub)

    monkeypatch.setattr(platform_x11, "_run", fake_run)

    app = await X11FocusBackend().get_active_app()
    assert app.wm_class is None
    assert app.title == "Terminal — bash"


@pytest.mark.asyncio
async def test_x11_backend_missing_xdotool_raises_focus_unavailable(monkeypatch) -> None:
    """A raw ``FileNotFoundError`` would only log as an opaque ``[Errno 2]``."""
    async def fake_run(*args: str) -> str:
        raise FileNotFoundError(2, "No such file or directory", "xdotool")

    monkeypatch.setattr(platform_x11, "_run", fake_run)

    with pytest.raises(FocusBackendUnavailable) as excinfo:
        await X11FocusBackend().get_active_app()
    assert "xdotool" in str(excinfo.value)
    assert excinfo.value.hint
    assert "install" in excinfo.value.hint.lower() or "apt" in excinfo.value.hint.lower()


@pytest.mark.asyncio
async def test_x11_backend_xdotool_failure_raises_focus_unavailable(monkeypatch) -> None:
    async def fake_run(*args: str) -> str:
        raise RuntimeError("xdotool getactivewindow failed: Can't open display")

    monkeypatch.setattr(platform_x11, "_run", fake_run)

    with pytest.raises(FocusBackendUnavailable) as excinfo:
        await X11FocusBackend().get_active_app()
    assert "xdotool" in str(excinfo.value)
    assert excinfo.value.hint


@pytest.mark.asyncio
async def test_focus_backend_unavailable_is_runtime_error() -> None:
    """``run_focus_watcher``'s existing handlers catch ``RuntimeError``."""
    err = FocusBackendUnavailable("boom", hint="do something")
    assert isinstance(err, RuntimeError)
    assert err.hint == "do something"
    assert "boom" in str(err)


# Browser identity gates the web-app badge.


@pytest.mark.parametrize(
    "app_id, wm_class",
    [
        ("firefox", "firefox"),
        ("org.mozilla.firefox", None),
        ("firefox-esr", None),
        (None, "Navigator"),  # Firefox's X11 wm_class
        ("google-chrome", "Google-chrome"),
        ("chromium", "Chromium-browser"),
        ("brave-browser", None),
        ("microsoft-edge", None),
        ("org.gnome.Epiphany", None),
    ],
)
def test_appinfo_is_browser_true(app_id, wm_class) -> None:
    assert AppInfo(app_id=app_id, wm_class=wm_class, title="x - YouTube").is_browser


@pytest.mark.parametrize(
    "app_id, wm_class",
    [
        ("org.gnome.Console", "org.gnome.Console"),
        ("com.gexperts.Tilix", "Tilix"),
        ("code", "Code"),
        (None, None),
    ],
)
def test_appinfo_is_browser_false(app_id, wm_class) -> None:
    assert not AppInfo(app_id=app_id, wm_class=wm_class, title="x - YouTube").is_browser


def test_default_capabilities_advertise_focus_only() -> None:
    """The server reads this once at startup, so a backend that overrides nothing keeps working."""
    from deckd.platform import PlatformBackend

    assert PlatformBackend().capabilities() == frozenset({"watch_active_app"})


def test_x11_backend_does_not_advertise_watch_windows() -> None:
    assert X11FocusBackend().capabilities() == frozenset({"watch_active_app"})


def test_gnome_backend_advertises_watch_windows() -> None:
    assert GnomeShellFocusBackend().capabilities() == frozenset(
        {
            "watch_active_app",
            "watch_windows",
            "raise_window",
            "raise_app",
            "session_lock",
            "session_blank",
        }
    )


def _extension_xml() -> str:
    source = (
        Path(__file__).parent.parent
        / "packaging/gnome-shell/deckd-focus@local/extension.js"
    ).read_text()
    return source.split("const DBUS_XML = `", 1)[1].split("`", 1)[0]


def test_extension_declares_what_the_gnome_backend_uses() -> None:
    """The daemon introspects for ``WindowListChanged`` to decide whether to
    stop polling, so a renamed signal would silently fall back to polling."""
    import xml.etree.ElementTree as ET

    iface = ET.fromstring(_extension_xml()).find(
        f"interface[@name='{GnomeShellFocusBackend.INTERFACE}']"
    )
    assert iface is not None
    signals = {el.get("name") for el in iface.findall("signal")}
    methods = {el.get("name") for el in iface.findall("method")}
    assert {GnomeShellFocusBackend.FOCUS_SIGNAL, GnomeShellFocusBackend.WINDOWS_SIGNAL} <= signals
    assert {"GetActiveWindow", "ListWindows", "RaiseWindow", "RaiseApp"} <= methods


def test_extension_stays_enabled_behind_the_screen_shield() -> None:
    """The shield pushes ``unlock-dialog`` on every blank, lock or not; an
    extension without it is disabled and drops ``org.deckd.Focus`` until wake."""
    metadata = json.loads(
        (
            Path(__file__).parent.parent
            / "packaging/gnome-shell/deckd-focus@local/metadata.json"
        ).read_text()
    )
    assert {"user", "unlock-dialog"} <= set(metadata.get("session-modes", []))


@pytest.mark.asyncio
async def test_gnome_start_without_dbus_fast_names_the_extra(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "dbus_fast", None)
    with pytest.raises(FocusBackendUnavailable) as excinfo:
        await GnomeShellFocusBackend().start()
    assert "[dbus]" in excinfo.value.hint


@pytest.mark.asyncio
async def test_gnome_start_survives_an_unreachable_bus() -> None:
    """At login the session bus can lag the daemon; queries reconnect, so
    start must not fail the focus watcher."""
    pytest.importorskip("dbus_fast")

    def no_bus():
        raise ConnectionRefusedError("no session bus")

    backend = GnomeShellFocusBackend(bus_factory=no_bus)
    await backend.start()
    with pytest.raises(ConnectionRefusedError):
        await backend.get_active_app()
    await backend.stop()


@pytest.mark.asyncio
async def test_base_raise_window_raises_unimplemented_capability() -> None:
    from deckd.platform import PlatformBackend

    with pytest.raises(UnimplementedCapability) as excinfo:
        await PlatformBackend().raise_window("1")
    assert excinfo.value.capability == "raise_window"


@pytest.mark.asyncio
async def test_base_watch_windows_raises_unimplemented_capability() -> None:
    from deckd.platform import PlatformBackend

    backend = PlatformBackend()
    # The unreachable ``yield`` makes the base an async generator, so the raise
    # happens on first ``anext``, not on creation.
    with pytest.raises(UnimplementedCapability) as excinfo:
        await anext(backend.watch_windows())
    assert excinfo.value.capability == "watch_windows"


def test_unimplemented_capability_is_runtime_error() -> None:
    """A defensive ``except Exception`` must keep catching it."""
    err = UnimplementedCapability("boom", capability="watch_windows")
    assert isinstance(err, RuntimeError)
    assert err.capability == "watch_windows"


def test_unimplemented_capability_carries_capability_name() -> None:
    err = UnimplementedCapability("nope", capability="raise_window")
    assert err.capability == "raise_window"


def test_window_info_is_frozen_and_carries_seven_keys() -> None:
    """Hashable for dedupe."""
    info = WindowInfo(
        window_id="1",
        wm_class="firefox",
        gtk_application_id="org.mozilla.firefox",
        sandboxed_app_id="org.flathub.Firefox",
        title="YouTube",
        workspace=2,
        minimized=False,
    )
    assert info.window_id == "1"
    assert info.wm_class == "firefox"
    assert info.gtk_application_id == "org.mozilla.firefox"
    assert info.sandboxed_app_id == "org.flathub.Firefox"
    assert info.title == "YouTube"
    assert info.workspace == 2
    assert info.minimized is False
    import dataclasses

    with pytest.raises(dataclasses.FrozenInstanceError):
        info.window_id = "2"  # type: ignore[misc]


def test_window_info_from_payload_full_shape() -> None:
    info = platform_gnome._window_info_from_payload(
        {
            "window_id": "42",
            "wm_class": "firefox",
            "app_name": "Firefox",
            "gtk_application_id": "org.mozilla.firefox",
            "sandboxed_app_id": "org.flathub.Firefox",
            "title": "YouTube",
            "workspace": 1,
            "minimized": False,
        }
    )
    assert info == WindowInfo(
        window_id="42",
        wm_class="firefox",
        app_name="Firefox",
        gtk_application_id="org.mozilla.firefox",
        sandboxed_app_id="org.flathub.Firefox",
        title="YouTube",
        workspace=1,
        minimized=False,
    )


def test_focus_wire_fixture_parses_into_both_domain_models() -> None:
    fixture = json.loads(
        (Path(__file__).parent / "fixtures" / "focus-wire.json").read_text()
    )
    schema = json.loads(
        (Path(__file__).parent / "fixtures" / "focus-wire.schema.json").read_text()
    )
    _assert_focus_wire_schema(fixture, schema)
    assert platform_gnome._app_info_from_payload(fixture["active_window"]) == AppInfo(
        app_id="org.mozilla.firefox",
        wm_class="firefox",
        title="YouTube - Mozilla Firefox",
        pid=4242,
    )
    assert platform_gnome._window_info_from_payload(fixture["window"]) == WindowInfo(
        window_id="42",
        wm_class="firefox",
        app_name="Firefox",
        gtk_application_id="org.mozilla.firefox",
        sandboxed_app_id="org.mozilla.Firefox",
        title="YouTube - Mozilla Firefox",
        workspace=1,
        minimized=False,
        pid=4242,
    )


def _assert_focus_wire_schema(value: dict, schema: dict) -> None:
    assert set(value) == set(schema["required"])
    for name, definition in schema["properties"].items():
        payload = value[name]
        shape = schema["$defs"][definition["$ref"].rsplit("/", 1)[-1]]
        assert set(payload) == set(shape["required"])
        for key, property_schema in shape["properties"].items():
            item = payload[key]
            allowed = property_schema["type"]
            if not isinstance(allowed, list):
                allowed = [allowed]
            assert any(
                item is None
                if kind == "null"
                else isinstance(item, str)
                if kind == "string"
                else isinstance(item, bool)
                if kind == "boolean"
                else isinstance(item, int) and not isinstance(item, bool)
                for kind in allowed
            )


def test_window_info_from_payload_handles_missing_keys() -> None:
    """An extension revision that drops a field mustn't crash an older daemon."""
    info = platform_gnome._window_info_from_payload({})
    assert info.window_id == ""
    assert info.wm_class is None
    assert info.app_name is None
    assert info.gtk_application_id is None
    assert info.sandboxed_app_id is None
    assert info.title is None
    assert info.workspace is None
    assert info.minimized is False


def test_window_info_from_payload_coerces_window_id_to_str() -> None:
    """The extension stringifies ``Meta.Window.get_id()``, but a backend that forgets mustn't crash."""
    info = platform_gnome._window_info_from_payload({"window_id": 42})
    assert info.window_id == "42"


def test_window_info_from_payload_non_int_workspace_is_none() -> None:
    info = platform_gnome._window_info_from_payload({"workspace": "primary"})
    assert info.workspace is None


@pytest.mark.asyncio
async def test_watch_active_app_survives_transient_backend_errors() -> None:
    """Regression: before the GNOME extension owned ``org.deckd.Focus`` the first poll raised
    ``ServiceUnknown`` and killed the watcher task, stranding clients on Home."""

    class FlakyBackend(plat.PlatformBackend):
        def __init__(self) -> None:
            self.calls = 0

        async def get_active_app(self) -> AppInfo:
            self.calls += 1
            if self.calls <= 3:
                raise FocusBackendUnavailable("The name is not activatable")
            return AppInfo(app_id=None, wm_class="firefox", title="x", pid=None)

    backend = FlakyBackend()
    gen = backend.watch_active_app(interval_s=0)
    first = await gen.__anext__()
    await gen.aclose()
    assert first.wm_class == "firefox"
    assert backend.calls == 4
    assert backend._focus_query_error is None


def test_window_info_from_payload_drops_an_unknown_pid() -> None:
    """Mutter answers ``get_pid()`` with -1 / 0 for an unknown process; an old extension sends none.
    A bogus pid would let a now-playing row match the wrong window."""
    base = {"window_id": "1", "wm_class": "vlc", "minimized": False}
    assert platform_gnome._window_info_from_payload({**base, "pid": -1}).pid is None
    assert platform_gnome._window_info_from_payload({**base, "pid": 0}).pid is None
    assert platform_gnome._window_info_from_payload(base).pid is None
    assert platform_gnome._window_info_from_payload({**base, "pid": 31337}).pid == 31337
