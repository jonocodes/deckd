"""D-Bus is faked: the service is exercised through the cache seam, never a live session bus."""
from __future__ import annotations

import asyncio
import json

import pytest

from conftest import requires_dbus

from deckd import platform as plat
from deckd.platform import AppInfo, FocusBackendUnavailable, PlatformBackend
from deckd.platform_gnome import GnomeShellFocusBackend
from deckd.platform_kde import DeckdFocusCache, DeckdFocusDBusService, KdeFocusBackend
from deckd.platform_x11 import X11FocusBackend

# The KDE backend imports ``dbus_fast.service``, an optional extra.
pytestmark = requires_dbus


def test_cache_default_payload_is_all_nulls() -> None:
    cache = DeckdFocusCache()
    data = json.loads(cache.payload)
    assert data == {
        "app_id": None,
        "wm_class": None,
        "title": None,
        "pid": None,
    }


def test_cache_default_playback_to_app_info_keeps_all_none() -> None:
    app = DeckdFocusCache().to_app_info()
    assert app == AppInfo(app_id=None, wm_class=None, title=None, pid=None)


def test_cache_update_stores_payload_and_renders_app_info() -> None:
    cache = DeckdFocusCache()
    cache.update(
        json.dumps(
            {
                "app_id": "org.kde.dolphin",
                "wm_class": "dolphin",
                "title": "Dolphin — Home",
                "pid": 4242,
            }
        )
    )
    app = cache.to_app_info()
    assert app == AppInfo(
        app_id="org.kde.dolphin",
        wm_class="dolphin",
        title="Dolphin — Home",
        pid=4242,
    )


def test_cache_update_rejects_invalid_json_without_overwriting_existing() -> None:
    """The daemon keeps the last-good payload until a parseable push arrives."""
    cache = DeckdFocusCache()
    cache.update(json.dumps({"app_id": "kcalc", "wm_class": "kcalc", "title": None, "pid": None}))
    with pytest.raises(json.JSONDecodeError):
        cache.update("not-json")
    assert json.loads(cache.payload)["app_id"] == "kcalc"


def test_cache_update_missing_keys_render_as_none() -> None:
    """The KWin script may omit keys on focus-loss."""
    cache = DeckdFocusCache()
    cache.update(json.dumps({"app_id": "firefox", "wm_class": "firefox"}))
    app = cache.to_app_info()
    assert app.app_id == "firefox"
    assert app.wm_class == "firefox"
    assert app.title is None
    assert app.pid is None


def test_cache_identity_falls_back_to_wm_class() -> None:
    """An XWayland window without a desktop-file hint has no app_id."""
    cache = DeckdFocusCache()
    cache.update(json.dumps({"app_id": None, "wm_class": "firefox", "title": "YT", "pid": 99}))
    assert cache.to_app_info().identity == "firefox"


def test_cache_default_windows_payload_is_empty_list() -> None:
    cache = DeckdFocusCache()
    assert json.loads(cache.windows_payload) == []
    assert cache.to_window_infos() == []


def test_cache_update_windows_stores_and_renders_window_infos() -> None:
    cache = DeckdFocusCache()
    cache.update_windows(
        json.dumps(
            [
                {
                    "window_id": "42",
                    "wm_class": "dolphin",
                    "gtk_application_id": None,
                    "sandboxed_app_id": None,
                    "app_name": "Dolphin",
                    "title": "Dolphin — Home",
                    "workspace": 1,
                    "minimized": False,
                },
                {
                    "window_id": "43",
                    "wm_class": "firefox",
                    "gtk_application_id": None,
                    "sandboxed_app_id": None,
                    "app_name": "Firefox",
                    "title": "deckd — GitHub",
                    "workspace": 2,
                    "minimized": True,
                },
            ]
        )
    )
    windows = cache.to_window_infos()
    assert [w.window_id for w in windows] == ["42", "43"]
    assert windows[0].wm_class == "dolphin"
    assert windows[0].minimized is False
    assert windows[1].minimized is True
    assert windows[1].title == "deckd — GitHub"


def test_cache_update_windows_rejects_non_list_without_overwriting() -> None:
    cache = DeckdFocusCache()
    cache.update_windows(json.dumps([{"window_id": "1", "wm_class": "kate"}]))
    with pytest.raises(ValueError):
        cache.update_windows(json.dumps({"not": "a list"}))
    assert cache.to_window_infos()[0].window_id == "1"


def test_cache_update_windows_rejects_invalid_json_without_overwriting() -> None:
    cache = DeckdFocusCache()
    cache.update_windows(json.dumps([{"window_id": "1", "wm_class": "kate"}]))
    with pytest.raises(json.JSONDecodeError):
        cache.update_windows("not-json")
    assert cache.to_window_infos()[0].window_id == "1"


def test_cache_update_windows_empty_list_clears_snapshot() -> None:
    cache = DeckdFocusCache()
    cache.update_windows(json.dumps([{"window_id": "1", "wm_class": "kate"}]))
    cache.update_windows("[]")
    assert cache.to_window_infos() == []


# KWin scripts can only ``callDBus`` outbound, so the daemon can't push a raise:
# it enqueues ids here and the KWin script drains them on a ``QTimer`` tick.
def test_cache_drain_pending_raises_default_empty() -> None:
    cache = DeckdFocusCache()
    assert json.loads(cache.drain_pending_raises()) == []


def test_cache_enqueue_and_drain_pending_raises_fifo_then_clears() -> None:
    cache = DeckdFocusCache()
    cache.enqueue_raise("42")
    cache.enqueue_raise("43")
    assert json.loads(cache.drain_pending_raises()) == ["42", "43"]
    assert json.loads(cache.drain_pending_raises()) == []


def test_cache_enqueue_raise_is_bounded() -> None:
    """A script that stops draining mustn't grow the queue without bound."""
    cache = DeckdFocusCache()
    for i in range(DeckdFocusCache.MAX_PENDING_RAISES + 25):
        cache.enqueue_raise(str(i))
    drained = json.loads(cache.drain_pending_raises())
    assert len(drained) == DeckdFocusCache.MAX_PENDING_RAISES
    assert drained[-1] == str(DeckdFocusCache.MAX_PENDING_RAISES + 24)


def test_dbus_service_interface_name_matches_gnome_wire() -> None:
    svc = DeckdFocusDBusService()
    assert svc.name == "org.deckd.Focus"


def test_dbus_service_exposes_get_and_update_methods() -> None:
    from dbus_fast.service import ServiceInterface

    svc = DeckdFocusDBusService()
    methods = {m.name: m for m in ServiceInterface._get_methods(svc.interface)}
    assert "GetActiveWindow" in methods
    assert "UpdateActiveWindow" in methods
    # Wire-shape contract shared with the KWin script and the GNOME extension.
    assert methods["GetActiveWindow"].in_signature == ""
    assert methods["GetActiveWindow"].out_signature == "s"
    assert methods["UpdateActiveWindow"].in_signature == "s"
    assert methods["UpdateActiveWindow"].out_signature == ""


def test_dbus_service_get_returns_cache_payload() -> None:
    cache = DeckdFocusCache()
    cache.update(json.dumps({"app_id": "x", "wm_class": "y", "title": None, "pid": 7}))
    svc = DeckdFocusDBusService(cache=cache)
    # @dbus_method's wrapper discards the return value on a direct call;
    # ``fn`` is what dbus_fast invokes over the bus.
    from dbus_fast.service import ServiceInterface

    method = next(
        m
        for m in ServiceInterface._get_methods(svc.interface)
        if m.name == "GetActiveWindow"
    )
    assert method.fn(svc.interface) == cache.payload


def test_dbus_service_update_writes_through_to_shared_cache() -> None:
    cache = DeckdFocusCache()
    svc = DeckdFocusDBusService(cache=cache)
    from dbus_fast.service import ServiceInterface

    method = next(
        m
        for m in ServiceInterface._get_methods(svc.interface)
        if m.name == "UpdateActiveWindow"
    )
    method.fn(
        svc.interface,
        json.dumps({"app_id": "k", "wm_class": "k", "title": None, "pid": 1}),
    )
    assert json.loads(cache.payload)["app_id"] == "k"


def _service_method(svc, name):
    from dbus_fast.service import ServiceInterface

    return next(
        m for m in ServiceInterface._get_methods(svc.interface) if m.name == name
    )


def test_dbus_service_exposes_list_and_update_window_methods() -> None:
    """Byte-identical wire shape to the GNOME extension's ``ListWindows``."""
    from dbus_fast.service import ServiceInterface

    svc = DeckdFocusDBusService()
    names = {m.name for m in ServiceInterface._get_methods(svc.interface)}
    assert "ListWindows" in names
    assert "UpdateWindowList" in names
    list_m = _service_method(svc, "ListWindows")
    update_m = _service_method(svc, "UpdateWindowList")
    assert list_m.in_signature == ""
    assert list_m.out_signature == "s"
    assert update_m.in_signature == "s"
    assert update_m.out_signature == ""


def test_dbus_service_list_windows_returns_cache_windows_payload() -> None:
    cache = DeckdFocusCache()
    cache.update_windows(json.dumps([{"window_id": "9", "wm_class": "kate"}]))
    svc = DeckdFocusDBusService(cache=cache)
    method = _service_method(svc, "ListWindows")
    assert method.fn(svc.interface) == cache.windows_payload


def test_dbus_service_update_window_list_writes_through_to_shared_cache() -> None:
    cache = DeckdFocusCache()
    svc = DeckdFocusDBusService(cache=cache)
    method = _service_method(svc, "UpdateWindowList")
    method.fn(svc.interface, json.dumps([{"window_id": "5", "wm_class": "okular"}]))
    assert cache.to_window_infos()[0].window_id == "5"


def test_dbus_service_exposes_drain_pending_raises() -> None:
    from dbus_fast.service import ServiceInterface

    svc = DeckdFocusDBusService()
    names = {m.name for m in ServiceInterface._get_methods(svc.interface)}
    assert "DrainPendingRaises" in names
    drain_m = _service_method(svc, "DrainPendingRaises")
    assert drain_m.in_signature == ""
    assert drain_m.out_signature == "s"


def test_dbus_service_drain_pending_raises_returns_and_clears_queue() -> None:
    cache = DeckdFocusCache()
    cache.enqueue_raise("7")
    svc = DeckdFocusDBusService(cache=cache)
    method = _service_method(svc, "DrainPendingRaises")
    assert json.loads(method.fn(svc.interface)) == ["7"]
    assert json.loads(method.fn(svc.interface)) == []


@pytest.mark.asyncio
async def test_kde_backend_reads_focus_from_its_own_cache_without_the_bus() -> None:
    cache = DeckdFocusCache()
    backend = KdeFocusBackend(cache=cache, bus_factory=_no_bus)
    assert await backend.get_active_app() == AppInfo(None, None, None, None)
    cache.update(
        json.dumps(
            {"app_id": "org.kde.dolphin", "wm_class": "dolphin", "title": "Home", "pid": 4242}
        )
    )
    assert await backend.get_active_app() == AppInfo(
        app_id="org.kde.dolphin", wm_class="dolphin", title="Home", pid=4242
    )


def _no_bus():
    raise AssertionError("reading the KDE cache must not open a bus")


async def _next(gen, timeout: float = 2.0):
    return await asyncio.wait_for(gen.__anext__(), timeout)


@pytest.mark.asyncio
async def test_kde_push_wakes_the_focus_watcher() -> None:
    cache = DeckdFocusCache()
    backend = KdeFocusBackend(cache=cache, bus_factory=_no_bus)
    watch = backend.watch_active_app(interval_s=60.0)
    assert (await _next(watch)).identity == "unknown"
    cache.update(json.dumps({"app_id": None, "wm_class": "kate", "title": "a.txt", "pid": 3}))
    assert (await _next(watch)).wm_class == "kate"
    cache.update(json.dumps({"app_id": None, "wm_class": "kate", "title": "b.txt", "pid": 3}))
    assert (await _next(watch)).title == "b.txt"


@pytest.mark.asyncio
async def test_kde_push_wakes_the_windows_watcher() -> None:
    cache = DeckdFocusCache()
    backend = KdeFocusBackend(cache=cache, bus_factory=_no_bus)
    watch = backend.watch_windows(interval_s=60.0)
    assert await _next(watch) == []
    cache.update_windows(json.dumps([{"window_id": "1", "wm_class": "kate"}]))
    assert [w.window_id for w in await _next(watch)] == ["1"]


@pytest.mark.asyncio
async def test_kde_rejected_push_does_not_wake_the_watcher() -> None:
    cache = DeckdFocusCache()
    backend = KdeFocusBackend(cache=cache, bus_factory=_no_bus)
    watch = backend.watch_active_app(interval_s=60.0)
    await _next(watch)
    with pytest.raises(json.JSONDecodeError):
        cache.update("not-json")
    with pytest.raises(asyncio.TimeoutError):
        await _next(watch, timeout=0.1)


# raise_window / raise_app are overridden to enqueue for the KWin script.
def test_kde_backend_capabilities_reach_gnome_parity() -> None:
    caps = KdeFocusBackend().capabilities()
    assert caps == frozenset(
        {"watch_active_app", "watch_windows", "raise_window", "raise_app"}
    )
    # The GNOME session-state pair is deliberately not inherited: its
    # org.gnome.ScreenSaver probe doesn't exist on KDE, and a capability with no
    # observer could strand the client in a lock view it can't clear.
    gnome_caps = GnomeShellFocusBackend().capabilities()
    assert caps <= gnome_caps
    assert gnome_caps - caps == {"session_lock", "session_blank"}


@pytest.mark.asyncio
async def test_kde_backend_raise_window_enqueues_id_present_in_snapshot() -> None:
    cache = DeckdFocusCache()
    cache.update_windows(
        json.dumps([{"window_id": "42", "wm_class": "dolphin"}])
    )
    backend = KdeFocusBackend(cache=cache)
    await backend.raise_window("42")
    assert json.loads(cache.drain_pending_raises()) == ["42"]


@pytest.mark.asyncio
async def test_kde_backend_raise_window_retired_id_raises_failed_without_enqueue() -> None:
    """Enqueuing nothing keeps the KWin script from chasing a dead window."""
    from deckd.platform import RaiseWindowFailed

    cache = DeckdFocusCache()
    cache.update_windows(json.dumps([{"window_id": "42", "wm_class": "dolphin"}]))
    backend = KdeFocusBackend(cache=cache)
    with pytest.raises(RaiseWindowFailed):
        await backend.raise_window("99")
    assert json.loads(cache.drain_pending_raises()) == []


@pytest.mark.asyncio
async def test_kde_backend_raise_app_enqueues_matching_window() -> None:
    cache = DeckdFocusCache()
    cache.update_windows(
        json.dumps(
            [
                {"window_id": "1", "wm_class": "konsole"},
                {"window_id": "2", "wm_class": "firefox", "sandboxed_app_id": "org.mozilla.firefox"},
            ]
        )
    )
    backend = KdeFocusBackend(cache=cache)
    assert await backend.raise_app("konsole") is True
    assert json.loads(cache.drain_pending_raises()) == ["1"]
    assert await backend.raise_app("org.mozilla.firefox") is True
    assert json.loads(cache.drain_pending_raises()) == ["2"]


@pytest.mark.asyncio
async def test_kde_backend_raise_app_no_match_returns_false_without_enqueue() -> None:
    cache = DeckdFocusCache()
    cache.update_windows(json.dumps([{"window_id": "1", "wm_class": "konsole"}]))
    backend = KdeFocusBackend(cache=cache)
    assert await backend.raise_app("inkscape") is False
    assert json.loads(cache.drain_pending_raises()) == []


@pytest.mark.asyncio
async def test_kde_backend_raise_window_and_app_do_not_shell_out(monkeypatch) -> None:
    """There is no daemon-side ``RaiseWindow`` method on KDE to call."""
    async def boom(*args: str) -> str:
        raise AssertionError(f"raise must not shell out on KDE: {args!r}")

    monkeypatch.setattr(plat, "_run", boom)
    cache = DeckdFocusCache()
    cache.update_windows(json.dumps([{"window_id": "1", "wm_class": "kate"}]))
    backend = KdeFocusBackend(cache=cache)
    await backend.raise_window("1")
    await backend.raise_app("kate")


@pytest.mark.asyncio
async def test_kde_backend_is_a_platform_backend_for_dispatch_compat() -> None:
    assert isinstance(KdeFocusBackend(), PlatformBackend)
    assert issubclass(KdeFocusBackend, GnomeShellFocusBackend)
    assert KdeFocusBackend.start is not PlatformBackend.start
    assert KdeFocusBackend.stop is not PlatformBackend.stop
    assert KdeFocusBackend.get_active_app is not GnomeShellFocusBackend.get_active_app


class FakeKdeBus:

    def __init__(
        self,
        *,
        fail_connect: bool = False,
        fail_request_name: bool = False,
    ) -> None:
        self.connected = False
        self.disconnected = False
        self.exported: list[tuple[str, object]] = []
        self.requested_names: list[tuple[str, int]] = []
        self.released_names: list[str] = []
        self._fail_connect = fail_connect
        self._fail_request = fail_request_name

    async def connect(self) -> "FakeKdeBus":
        if self._fail_connect:
            raise OSError("no session bus available")
        self.connected = True
        return self

    def export(self, path: str, interface: object) -> None:
        self.exported.append((path, interface))

    async def request_name(self, name: str, flags: int = 0) -> int:
        self.requested_names.append((name, flags))
        if self._fail_request:
            raise RuntimeError("name already owned by another process")
        return 1  # DBUS_REQUEST_NAME_REPLY_PRIMARY_OWNER

    async def release_name(self, name: str) -> int:
        self.released_names.append(name)
        return 1

    def disconnect(self) -> None:
        self.disconnected = True


@pytest.mark.asyncio
async def test_kde_backend_start_owns_bus_name_and_exports_service() -> None:
    bus = FakeKdeBus()
    backend = KdeFocusBackend(bus_factory=lambda: bus)
    await backend.start()

    assert backend._started is True
    assert bus.connected is True
    assert len(bus.exported) == 1
    path, exported = bus.exported[0]
    assert path == "/org/deckd/Focus"
    assert exported is backend._service.interface
    from dbus_fast import NameFlag

    assert bus.requested_names == [("org.deckd.Focus", NameFlag.REPLACE_EXISTING)]


@pytest.mark.asyncio
async def test_kde_backend_start_is_idempotent() -> None:
    bus = FakeKdeBus()
    backend = KdeFocusBackend(bus_factory=lambda: bus)
    await backend.start()
    await backend.start()
    assert len(bus.exported) == 1
    assert len(bus.requested_names) == 1


@pytest.mark.asyncio
async def test_kde_backend_start_failure_raises_focus_unavailable_with_install_hint() -> None:
    backend = KdeFocusBackend(bus_factory=lambda: FakeKdeBus(fail_connect=True))
    with pytest.raises(FocusBackendUnavailable) as excinfo:
        await backend.start()
    assert "org.deckd.Focus" in str(excinfo.value)
    assert excinfo.value.hint
    assert "install-focus-kwin" in excinfo.value.hint


@pytest.mark.asyncio
async def test_kde_backend_start_failure_on_request_name_raises_focus_unavailable() -> None:
    backend = KdeFocusBackend(bus_factory=lambda: FakeKdeBus(fail_request_name=True))
    with pytest.raises(FocusBackendUnavailable):
        await backend.start()


@pytest.mark.asyncio
async def test_kde_backend_stop_releases_name_and_disconnects() -> None:
    bus = FakeKdeBus()
    backend = KdeFocusBackend(bus_factory=lambda: bus)
    await backend.start()
    await backend.stop()
    assert bus.disconnected is True
    assert bus.released_names == ["org.deckd.Focus"]


@pytest.mark.asyncio
async def test_kde_backend_stop_is_safe_when_never_started() -> None:
    backend = KdeFocusBackend(bus_factory=lambda: FakeKdeBus())
    await backend.stop()


@pytest.mark.asyncio
async def test_kde_backend_start_logs_install_hint_on_success(caplog) -> None:
    """The daemon owns org.deckd.Focus itself, so a missing KWin script never
    fails a bus call; the hint is logged proactively so the user still sees
    the remedy."""
    import logging

    bus = FakeKdeBus()
    backend = KdeFocusBackend(bus_factory=lambda: bus)
    with caplog.at_level(logging.INFO, logger="deckd.platform_kde"):
        await backend.start()
    hint_records = [r for r in caplog.records if "install-focus-kwin" in r.getMessage()]
    assert hint_records, "expected the install-focus-kwin hint to be logged on start"
    assert hint_records[0].levelno == logging.INFO


def _reset_module_env(monkeypatch) -> None:
    # darwin short-circuits to the macOS backend before the env is read.
    monkeypatch.setattr(plat.sys, "platform", "linux")
    for var in ("XDG_SESSION_TYPE", "XDG_CURRENT_DESKTOP"):
        monkeypatch.delenv(var, raising=False)


def test_default_backend_picks_kde_on_kde_wayland(monkeypatch) -> None:
    _reset_module_env(monkeypatch)
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    backend = plat.default_backend()
    assert isinstance(backend, KdeFocusBackend)


def test_default_backend_picks_x11_on_kde_x11(monkeypatch) -> None:
    """KWin scripts are only needed on Wayland, where clients can't see each other."""
    _reset_module_env(monkeypatch)
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    backend = plat.default_backend()
    assert isinstance(backend, X11FocusBackend)


def test_default_backend_falls_through_to_gnome_when_kde_but_not_wayland(
    monkeypatch,
) -> None:
    """The KWin-script host needs Wayland; an unset session type (headless dev box)
    keeps the GNOME default."""
    _reset_module_env(monkeypatch)
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    backend = plat.default_backend()
    assert isinstance(backend, GnomeShellFocusBackend)


def test_default_backend_picks_kde_when_xdg_current_desktop_has_multiple_entries(
    monkeypatch,
) -> None:
    """``XDG_CURRENT_DESKTOP`` is colon-separated by spec."""
    _reset_module_env(monkeypatch)
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "GNOME:KDE")
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    backend = plat.default_backend()
    assert isinstance(backend, KdeFocusBackend)


def test_default_backend_kde_dispatch_is_case_insensitive(monkeypatch) -> None:
    _reset_module_env(monkeypatch)
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "kde")
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    backend = plat.default_backend()
    assert isinstance(backend, KdeFocusBackend)