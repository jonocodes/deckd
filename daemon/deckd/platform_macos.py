"""macOS backend. Capabilities and how each works: docs/PLATFORM-PARITY.md."""

from __future__ import annotations

import asyncio
import ctypes
import functools
import logging
import sys
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass
from types import ModuleType
from typing import Any

from . import macos_permissions as tcc
from .macos_app import BUNDLE_ID
from .decks import identity_matches
from .platform import (
    AppInfo,
    PlatformBackend,
    RaiseWindowFailed,
    SessionState,
    WindowInfo,
    _run,
)
from .protocol import HealthIssue

log = logging.getLogger("deckd.platform_macos")


def _load_quartz() -> tuple[ModuleType | None, bool]:
    try:
        import Quartz  # type: ignore

        return Quartz, True
    except ImportError:
        return None, False


# ``|||`` is unlikely enough in a process name to split on.
_FOCUS_SCRIPT = """
tell application "System Events"
  set frontProc to first process whose frontmost is true
  set procName to name of frontProc
  try
    set winTitle to name of front window of frontProc
  on error
    set winTitle to ""
  end try
  return procName & "|||" & winTitle
end tell
"""


class MacFocusBackend(PlatformBackend):

    def __init__(
        self,
        *,
        ledger: tcc.PermissionLedger | None = None,
        keystroke_probe: Callable[[], tuple[int, str]] | None = None,
    ) -> None:
        self._ledger = ledger if ledger is not None else tcc.PERMISSIONS
        self._keystroke_probe = keystroke_probe or tcc.probe_keystroke

    async def get_active_app(self) -> AppInfo:
        try:
            out = await _run("osascript", "-e", _FOCUS_SCRIPT)
        except RuntimeError as exc:
            self._ledger.record_failure(str(exc))
            raise
        self._ledger.record_success(keystroke=False)
        proc_name, _, title = out.partition("|||")
        return AppInfo(
            app_id=proc_name.strip() or None,
            wm_class=None,
            title=title.strip() or None,
        )

    # Resolved once: ``responsible_app_name`` shells out to ``ps`` and the
    # health poller asks every few seconds.
    _app_name: str | None = None

    def capabilities(self) -> frozenset[str]:
        return frozenset(
            {
                "watch_active_app",
                "watch_windows",
                "raise_window",
                "session_lock",
                "session_blank",
                "raise_app",
            }
        )

    def health_issues(self) -> list[HealthIssue]:
        """A grant is missing when its proactive check says so or an
        osascript call was refused for it. A held refusal is re-probed each
        poll (only then, so a healthy host never pays for the probe)."""
        if self._ledger.denied():
            returncode, stderr = self._keystroke_probe()
            self._ledger.observe(returncode, stderr, keystroke=True)
        held = self._ledger.denied()
        accessibility = tcc.ACCESSIBILITY_MISSING in held or tcc.ax_trusted() is False
        automation = tcc.AUTOMATION_MISSING in held or tcc.automation_permission() is False
        if not (accessibility or automation):
            return []
        if self._app_name is None:
            self._app_name = tcc.responsible_app_name()
        bundle_id = BUNDLE_ID if getattr(sys, "frozen", False) else None
        issues: list[HealthIssue] = []
        if accessibility:
            issues.append(tcc.accessibility_missing_issue(self._app_name, bundle_id))
        if automation:
            issues.append(tcc.automation_missing_issue(self._app_name, bundle_id))
        return issues

    async def watch_windows(
        self, *, interval_s: float = 0.1
    ) -> AsyncIterator[Sequence[WindowInfo]]:
        """Poll on-screen app windows, front-to-back: the closest macOS
        has to the Linux backends' most-recently-used order."""
        last: Sequence[WindowInfo] | None = None
        while True:
            try:
                snapshot = await self._list_windows_once()
            except Exception as exc:
                log.debug("macOS watch_windows: %s", exc)
                snapshot = []
            if snapshot != last:
                last = snapshot
                yield snapshot
            await asyncio.sleep(interval_s)

    async def _list_windows_once(self) -> list[WindowInfo]:
        quartz = self._quartz()
        options = _cg_window_list_options(quartz)
        payloads = quartz.CGWindowListCopyWindowInfo(
            options, quartz.kCGNullWindowID
        ) or []
        return _user_windows_from_cg_payloads(payloads, _running_app_lookup())

    async def raise_window(self, window_id: str) -> None:
        try:
            quartz = self._quartz()
            target = int(window_id)
            options = _cg_window_list_options(quartz)
            payloads = quartz.CGWindowListCopyWindowInfo(
                options, quartz.kCGNullWindowID
            ) or []
            payload = next(
                (
                    item
                    for item in payloads
                    if _is_standard_cg_window(item)
                    and item.get("kCGWindowNumber") == target
                ),
                None,
            )
            if payload is None:
                raise RaiseWindowFailed(window_id)

            pid = payload.get("kCGWindowOwnerPID")
            if not isinstance(pid, int):
                raise RaiseWindowFailed(window_id)

            appkit, accessibility = _load_raise_apis()
            app = appkit.NSRunningApplication.runningApplicationWithProcessIdentifier_(
                pid
            )
            if app is None or not app.activateWithOptions_(
                appkit.NSApplicationActivateIgnoringOtherApps
            ):
                raise RaiseWindowFailed(window_id)

            ax_app = accessibility.AXUIElementCreateApplication(pid)
            error, windows = accessibility.AXUIElementCopyAttributeValue(
                ax_app, accessibility.kAXWindowsAttribute, None
            )
            if error != accessibility.kAXErrorSuccess or windows is None:
                raise RaiseWindowFailed(window_id)
            window = _pick_ax_window(
                list(windows),
                target,
                payload,
                describe=functools.partial(_ax_window_frame, accessibility),
                window_id=_ax_window_id,
            )
            if window is not None and accessibility.AXUIElementPerformAction(
                window, accessibility.kAXRaiseAction
            ) == accessibility.kAXErrorSuccess:
                return
            raise RaiseWindowFailed(window_id)
        except Exception as exc:
            log.debug("macOS raise_window(%s): %s", window_id, exc)
            if isinstance(exc, RaiseWindowFailed):
                raise
            raise RaiseWindowFailed(window_id) from exc

    async def watch_session_state(
        self, *, interval_s: float = 2.0
    ) -> AsyncIterator[SessionState]:
        """Poll the session's lock + display-sleep state; yield on change.

        Polled because the push alternative (``com.apple.screenIsLocked``)
        needs a live ``CFRunLoop``, which costs more to bridge into asyncio
        than a 2 s poll saves. A failed read (e.g. started over ssh) yields
        nothing, so the client is never stranded in a lock view.
        """
        last: SessionState | None = None
        warned = False
        while True:
            try:
                state: SessionState | None = await asyncio.to_thread(
                    _read_session_state, self._quartz()
                )
            except Exception as exc:
                if not warned:
                    warned = True
                    log.warning(
                        "macOS session-state read failed (%s); lock/sleep "
                        "awareness is off until it succeeds", exc,
                    )
                else:
                    log.debug("macOS watch_session_state: %s", exc)
                state = None
            if state is not None and state != last:
                last = state
                yield state
            await asyncio.sleep(interval_s)

    async def raise_app(self, identity: str) -> bool:
        """Activate the running app ``identity`` names (the ``raise:`` action).

        Unlike :meth:`raise_window` this needs no Accessibility grant: the
        app comes forward with its own front window, so one whose windows
        are all minimized comes forward with none showing.
        """
        appkit = _load_appkit()
        _refresh_running_applications(appkit)
        app = _find_running_app(
            appkit.NSWorkspace.sharedWorkspace().runningApplications() or [],
            identity,
            regular_policy=appkit.NSApplicationActivationPolicyRegular,
        )
        if app is None:
            return False
        if app.isHidden():
            app.unhide()
        if not app.activateWithOptions_(appkit.NSApplicationActivateIgnoringOtherApps):
            raise RaiseAppDeclined(identity)
        return True

    @staticmethod
    def _quartz() -> Any:
        quartz, available = _load_quartz()
        if not available or quartz is None:
            raise RuntimeError("PyObjC Quartz is required for macOS window enumeration")
        return quartz


# Literal key names (not the PyObjC constants) so the pure mapper runs
# without Quartz. ``kCGSessionOnConsoleKey``'s *value* carries the extra
# "S" -- that is the key the dictionary actually uses.
_CG_SCREEN_IS_LOCKED = "CGSSessionScreenIsLocked"
_CG_ON_CONSOLE = "kCGSSessionOnConsoleKey"

_MAX_DISPLAYS = 32


def _session_state_from_cg(
    session: Mapping[str, Any], displays_asleep: Sequence[bool]
) -> SessionState:
    """``CGSessionCopyCurrentDictionary`` + per-display sleep flags.

    - ``locked`` also when ``kCGSSessionOnConsoleKey`` is explicitly false:
      fast user switching put someone else at the console, so the command
      gate must hold. A missing key never locks.
    - ``blanked`` needs every display asleep; no displays (headless) is
      not blanked. A screensaver over an awake display isn't detected.
    """
    locked = bool(session.get(_CG_SCREEN_IS_LOCKED, False))
    on_console = session.get(_CG_ON_CONSOLE)
    if on_console is not None and not bool(on_console):
        locked = True
    blanked = bool(displays_asleep) and all(displays_asleep)
    return SessionState(locked=locked, blanked=blanked)


def _read_session_state(quartz: Any) -> SessionState:
    """Blocking; call via :func:`asyncio.to_thread`."""
    session = quartz.CGSessionCopyCurrentDictionary()
    if session is None:
        # No window-server session (ssh, launchd daemon context).
        raise RuntimeError("CGSessionCopyCurrentDictionary returned None")
    err, displays, count = quartz.CGGetOnlineDisplayList(_MAX_DISPLAYS, None, None)
    if err != 0:
        raise RuntimeError(f"CGGetOnlineDisplayList failed: {err}")
    asleep = [bool(quartz.CGDisplayIsAsleep(d)) for d in list(displays or ())[:count]]
    return _session_state_from_cg(session, asleep)


class RaiseAppDeclined(RuntimeError):
    """A running app matched but macOS refused to activate it."""

    def __init__(self, identity: str) -> None:
        super().__init__(f"macOS declined to activate the app matching {identity!r}")
        self.identity = identity


def _load_appkit() -> ModuleType:
    import AppKit  # type: ignore[import-not-found]

    return AppKit


def _refresh_running_applications(appkit: Any) -> None:
    """Let ``NSWorkspace.runningApplications`` catch up with reality.

    AppKit only updates that list while the *main* run loop runs. The CLI
    daemon runs asyncio on the main thread and never spins one, so without
    a pump the list is frozen at first use (a newly launched app stays
    invisible). Off the main thread (the menu-bar app) AppKit already
    drives the run loop, and it isn't ours to drive.
    """
    if not appkit.NSThread.isMainThread():
        return
    appkit.NSRunLoop.mainRunLoop().runMode_beforeDate_(
        appkit.NSDefaultRunLoopMode, appkit.NSDate.distantPast()
    )


def _running_app_identities(app: Any) -> tuple[str | None, ...]:
    executable = app.executableURL()
    return (
        _str_or_none(app.localizedName()),
        _str_or_none(app.bundleIdentifier()),
        _str_or_none(executable.lastPathComponent()) if executable is not None else None,
    )


def _str_or_none(value: Any) -> str | None:
    return str(value) if value else None


def _find_running_app(apps: Any, identity: str, *, regular_policy: int) -> Any | None:
    """Only regular (Dock) apps, so a helper or agent process never wins."""
    for app in apps:
        if app.activationPolicy() != regular_policy or app.isTerminated():
            continue
        if identity_matches((identity,), _running_app_identities(app)):
            return app
    return None


def _load_raise_apis() -> tuple[ModuleType, ModuleType]:
    import AppKit  # type: ignore[import-not-found]
    import ApplicationServices  # type: ignore[import-not-found]

    return AppKit, ApplicationServices


# ``(title, (x, y, width, height))``; either may be unknown.
_WindowFrame = tuple[str | None, tuple[float, float, float, float] | None]

_APPLICATION_SERVICES_PATH = (
    "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
)


@functools.cache
def _ax_get_window_fn() -> Any:
    """The private ``_AXUIElementGetWindow``, or ``None`` if missing.

    The public AX API can't map an AX window to its ``CGWindowID``; this
    private call is the de-facto way (yabai, AltTab and Hammerspoon use
    it). Cached, so a macOS without it costs one lookup, not one per raise.
    """
    try:
        lib = ctypes.cdll.LoadLibrary(_APPLICATION_SERVICES_PATH)
        fn = lib._AXUIElementGetWindow
    except (OSError, AttributeError) as exc:
        log.debug("_AXUIElementGetWindow unavailable: %s", exc)
        return None
    fn.restype = ctypes.c_int32
    fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    return fn


def _ax_window_id(window: Any) -> int | None:
    fn = _ax_get_window_fn()
    if fn is None:
        return None
    try:
        import objc  # type: ignore[import-not-found]

        out = ctypes.c_uint32(0)
        ref = objc.pyobjc_id(window)  # pyright: ignore[reportAttributeAccessIssue]
        error = fn(ctypes.c_void_p(ref), ctypes.byref(out))
    except Exception as exc:  # noqa: BLE001 - any failure means "unknown"
        log.debug("_AXUIElementGetWindow failed: %s", exc)
        return None
    return int(out.value) if error == 0 else None


def _ax_window_frame(accessibility: Any, window: Any) -> _WindowFrame:
    def attribute(name: Any) -> Any:
        error, value = accessibility.AXUIElementCopyAttributeValue(window, name, None)
        return value if error == accessibility.kAXErrorSuccess else None

    title = attribute(accessibility.kAXTitleAttribute)
    position = attribute(accessibility.kAXPositionAttribute)
    size = attribute(accessibility.kAXSizeAttribute)
    bounds = None
    if position is not None and size is not None:
        ok_p, point = accessibility.AXValueGetValue(
            position, accessibility.kAXValueCGPointType, None
        )
        ok_s, extent = accessibility.AXValueGetValue(
            size, accessibility.kAXValueCGSizeType, None
        )
        if ok_p and ok_s:
            bounds = (point.x, point.y, extent.width, extent.height)
    return (title if isinstance(title, str) else None), bounds


def _cg_window_frame(payload: dict[str, Any]) -> _WindowFrame:
    title = payload.get("kCGWindowName")
    raw = payload.get("kCGWindowBounds") or {}
    try:
        bounds = (
            float(raw["X"]),
            float(raw["Y"]),
            float(raw["Width"]),
            float(raw["Height"]),
        )
    except (KeyError, TypeError, ValueError):
        bounds = None
    return (title if isinstance(title, str) and title else None), bounds


def _frames_match(ax: _WindowFrame, cg: _WindowFrame) -> bool:
    """``kCGWindowName`` is withheld without Screen Recording consent, so a
    missing CG title doesn't veto a bounds match."""
    ax_title, ax_bounds = ax
    cg_title, cg_bounds = cg
    if ax_bounds is None or cg_bounds is None:
        return False
    if any(abs(a - c) > 1 for a, c in zip(ax_bounds, cg_bounds)):
        return False
    return cg_title is None or ax_title == cg_title


def _pick_ax_window(
    windows: Sequence[Any],
    target: int,
    payload: dict[str, Any],
    *,
    describe: Callable[[Any], _WindowFrame],
    window_id: Callable[[Any], int | None],
) -> Any | None:
    """The AX window among ``windows`` that is CG window ``target``.

    Without a window id (the private symbol missing or failing), fall back
    to the app's only window, else the one whose title and frame match.
    """
    unknown = []
    for window in windows:
        number = window_id(window)
        if number == target:
            return window
        if number is None:
            unknown.append(window)
    if not unknown:
        return None
    if len(windows) == 1:
        return windows[0]
    cg = _cg_window_frame(payload)
    matches = [window for window in unknown if _frames_match(describe(window), cg)]
    return matches[0] if len(matches) == 1 else None


def _is_standard_cg_window(payload: dict[str, Any]) -> bool:
    return (
        payload.get("kCGWindowLayer") == 0
        and isinstance(payload.get("kCGWindowNumber"), int)
        and isinstance(payload.get("kCGWindowOwnerPID"), int)
        and payload["kCGWindowOwnerPID"] > 0
    )


# NSApplicationActivationPolicy values, spelled out so this imports off macOS.
_POLICY_REGULAR = 0
_POLICY_ACCESSORY = 1

# Only consulted when the owning app can't be looked up; otherwise the
# activation-policy rule in ``_is_user_app_window`` drops these anyway.
_SYSTEM_OWNER_DENYLIST: frozenset[str] = frozenset(
    {
        "universalAccessAuthWarn",  # TCC "Accessibility Access" prompt
        "UserNotificationCenter",
        "loginwindow",
        "CoreServicesUIAgent",
        "SecurityAgent",
        "coreautha",
        "Control Center",
        "Notification Center",
        "Window Server",
        "Dock",
        "SystemUIServer",
        "Spotlight",
    }
)


@dataclass(frozen=True)
class _OwnerApp:
    policy: int
    bundle_id: str | None = None
    bundle_path: str | None = None

    @property
    def is_system(self) -> bool:
        return bool(
            (self.bundle_path and self.bundle_path.startswith("/System/"))
            or (self.bundle_id and self.bundle_id.startswith("com.apple."))
        )


OwnerLookup = Callable[[int], "_OwnerApp | None"]


def _is_user_app_window(payload: dict[str, Any], lookup: OwnerLookup) -> bool:
    """Is this a window the switcher should list?

    Accessory (no Dock icon) apps are listed unless they ship with macOS:
    system agents such as the TCC prompt are accessory apps under
    ``/System/``, but so is a third-party app with its Dock icon hidden
    (TickTick's menu-bar mode), which must stay.
    """
    if not _is_standard_cg_window(payload):
        return False
    owner = payload.get("kCGWindowOwnerName")
    app = lookup(payload["kCGWindowOwnerPID"])
    if app is None:
        return owner not in _SYSTEM_OWNER_DENYLIST
    if app.policy == _POLICY_REGULAR:
        return True
    if app.policy == _POLICY_ACCESSORY:
        return not app.is_system
    return False


def _user_windows_from_cg_payloads(
    payloads: Sequence[dict[str, Any]], lookup: OwnerLookup
) -> list[WindowInfo]:
    cached: dict[int, _OwnerApp | None] = {}

    def memo(pid: int) -> _OwnerApp | None:
        if pid not in cached:
            cached[pid] = lookup(pid)
        return cached[pid]

    return [
        _window_info_from_cg_payload(payload)
        for payload in payloads
        if _is_user_app_window(payload, memo)
    ]


def _running_app_lookup() -> OwnerLookup:
    try:
        import AppKit  # type: ignore[import-not-found]
    except ImportError:
        return lambda _pid: None

    def lookup(pid: int) -> _OwnerApp | None:
        try:
            app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)  # pyright: ignore[reportAttributeAccessIssue]
            if app is None:
                return None
            url = app.bundleURL()
            path = url.path() if url is not None else None
            bundle_id = app.bundleIdentifier()
            return _OwnerApp(
                policy=int(app.activationPolicy()),
                bundle_id=str(bundle_id) if bundle_id else None,
                bundle_path=str(path) if path else None,
            )
        except Exception as exc:  # pragma: no cover - defensive, PyObjC only
            log.debug("NSRunningApplication lookup for pid %s: %s", pid, exc)
            return None

    return lookup


def _cg_window_list_options(quartz: Any) -> int:
    return (
        quartz.kCGWindowListOptionOnScreenOnly
        | quartz.kCGWindowListExcludeDesktopElements
    )


def _window_info_from_cg_payload(payload: dict[str, Any]) -> WindowInfo:
    owner = payload.get("kCGWindowOwnerName")
    title = payload.get("kCGWindowName")
    pid = payload.get("kCGWindowOwnerPID")
    return WindowInfo(
        window_id=str(payload["kCGWindowNumber"]),
        wm_class=owner if isinstance(owner, str) else None,
        app_name=owner if isinstance(owner, str) else None,
        gtk_application_id=None,
        sandboxed_app_id=None,
        title=title if isinstance(title, str) and title else None,
        workspace=None,
        minimized=False,
        pid=pid if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 else None,
    )
