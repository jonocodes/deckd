"""macOS backend. Capabilities and how each works: docs/PLATFORM-PARITY.md."""

from __future__ import annotations

import asyncio
import ctypes
import functools
import logging
import os
import re
import subprocess
import sys
import threading
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass
from types import ModuleType
from typing import Any

from .macos_app import BUNDLE_ID, GRANT_ACCESSIBILITY_TITLE
from .input import (
    MODIFIER_MAP,
    KeySink,
    PermissionDenied,
    ScrollSink,
    name_from_keycode,
    text_to_combos,
    untypeable,
)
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

ACCESSIBILITY_MISSING = "accessibility_missing"
AUTOMATION_MISSING = "automation_system_events_missing"


def _load_quartz() -> tuple[ModuleType | None, bool]:
    try:
        import Quartz  # type: ignore

        return Quartz, True
    except ImportError:
        return None, False


def _terminal_name() -> str:
    """The app to name in permission instructions (iTerm.app, Code, ...)."""
    # Inside a .app bundle (the DMG install) the parent is launchd, and
    # the TCC grant belongs to the bundle itself, so name that instead.
    bundle, sep, _ = sys.executable.partition(".app/Contents/MacOS/")
    if sep:
        return os.path.basename(bundle) + ".app"
    env = os.environ.get("TERM_PROGRAM", "")
    if env == "iTerm.app":
        return "iTerm.app"
    if env in ("Apple_Terminal", "Terminal"):
        return "Terminal.app"
    if any(k.startswith("VSCODE_") for k in os.environ):
        return "Code (VS Code)"
    try:
        ppid = os.getppid()
        name = subprocess.check_output(
            ["ps", "-o", "comm=", "-p", str(ppid)],
            text=True,
        ).strip()
        if name:
            return name
    except Exception:
        pass
    return env or "your terminal"


def _responsible_app_name() -> str:
    """The app macOS charges this process's permissions to: TCC grants
    follow the *responsible* process, ``deckd.app`` when packaged, else
    the terminal that launched the daemon."""
    if getattr(sys, "frozen", False):
        return "deckd.app"
    return _terminal_name()


def _log_input_monitoring_hint(prefix: str) -> None:
    log.info(
        "%s macOS 15+ may require Input Monitoring permission for %s "
        "(System Settings > Privacy & Security > Input Monitoring)",
        prefix,
        _responsible_app_name(),
    )


def _accessibility_missing_issue(app: str, bundle_id: str | None) -> HealthIssue:
    """The re-add step is for a stale grant: a change of code identity
    (every ad-hoc rebuild, or the switch to a signed build) leaves deckd
    shown as on while the grant no longer applies. macOS 26's Settings
    can't reliably remove that entry, hence ``tccutil`` when the bundle
    id is known.
    """
    if bundle_id is not None:
        # The packaged app can open the pane itself, and its prompt lists
        # the app in it, so there's nothing to find with +.
        open_pane = (
            f"On the Mac, click the deckd icon in the menu bar and choose "
            f"{GRANT_ACCESSIBILITY_TITLE} (or open System Settings → Privacy & "
            "Security → Accessibility)."
        )
        stale = (
            f"Turn on {app}. If it is already listed and on, run "
            f"`tccutil reset Accessibility {bundle_id}` in Terminal, quit and "
            f"reopen {app}, and turn it on again."
        )
    else:
        open_pane = "On the Mac, open System Settings → Privacy & Security → Accessibility."
        stale = (
            f"Turn on {app}. If it is already listed and on, switch it off "
            "and on again, or remove it and add it back with +."
        )
    return HealthIssue(
        id=ACCESSIBILITY_MISSING,
        severity="error",
        title="Accessibility permission missing",
        detail=(
            f"macOS isn't letting {app} control the mouse and keyboard. "
            "Buttons that open apps still work."
        ),
        fix_steps=[
            open_pane,
            stale,
            "This warning clears by itself a few seconds after the grant. If "
            f"buttons still do nothing after that, quit and reopen {app}.",
        ],
        affects=["pointer", "scroll", "key", "raise_window"],
    )


def _automation_missing_issue(app: str, bundle_id: str | None) -> HealthIssue:
    """Automation entries can't be added with + in Settings: macOS lists
    an app only after it has asked once. So the fix is to reset the
    decision and let the focus poller's next System Events call prompt.
    """
    if bundle_id is not None:
        missing = (
            f"If {app} isn't listed, or System Events is already on, run "
            f"`tccutil reset AppleEvents {bundle_id}` in Terminal, then click "
            "OK when macOS asks to let it control System Events."
        )
    else:
        missing = (
            f"If {app} isn't listed, quit and reopen it, then click OK when "
            "macOS asks to let it control System Events."
        )
    return HealthIssue(
        id=AUTOMATION_MISSING,
        severity="error",
        title="Automation permission missing",
        detail=(
            f"macOS isn't letting {app} control System Events, so key "
            "buttons do nothing and the deck may not follow the app in front."
        ),
        fix_steps=[
            "On the Mac, open System Settings → Privacy & Security → Automation.",
            f"Under {app}, turn on System Events.",
            missing,
            "This warning clears by itself a few seconds after the grant.",
        ],
        affects=["key", "focus"],
    )


# AppleScript error numbers that mean "a TCC grant is missing", keyed to
# the health issue that explains the fix. -1743 is errAEEventNotPermitted
# (Automation of System Events denied); 1002 is System Events refusing
# ``keystroke`` / ``key code`` because osascript's responsible app lacks
# Accessibility.
_PERMISSION_ERRORS: dict[int, str] = {
    -1743: AUTOMATION_MISSING,
    1002: ACCESSIBILITY_MISSING,
}

# osascript prints ``<range>: execution error: <text> (<number>)``. The
# message text is localised, so classify by the trailing number only.
_OSA_ERROR_NUMBER = re.compile(r"execution error: .*\((-?\d+)\)\s*$")


def classify_osascript_error(stderr: str) -> str | None:
    """Map osascript stderr to a health-issue id, or ``None`` if unrelated."""
    for line in stderr.splitlines():
        match = _OSA_ERROR_NUMBER.search(line)
        if match is not None:
            return _PERMISSION_ERRORS.get(int(match.group(1)))
    return None


class PermissionLedger:
    """What osascript calls have shown about the two System Events grants.

    The proactive checks (``AXIsProcessTrusted``, ``AEDeterminePermission-
    ToAutomateTarget``) can be unavailable or disagree with what osascript
    actually gets, so every System Events call reports here too. A denial
    is held until a later call proves the grant: a focus query proves
    Automation; a keystroke proves both. Locked because the health poller
    reads it from a worker thread.
    """

    def __init__(self) -> None:
        self._denied: set[str] = set()
        self._lock = threading.Lock()

    def observe(self, returncode: int, stderr: str, *, keystroke: bool) -> str | None:
        if returncode == 0:
            self.record_success(keystroke=keystroke)
            return None
        return self.record_failure(stderr)

    def record_failure(self, stderr: str) -> str | None:
        """Only a permission refusal counts; any other failure says nothing
        about the grants."""
        issue = classify_osascript_error(stderr)
        if issue is None:
            return None
        with self._lock:
            self._denied.add(issue)
            if issue == ACCESSIBILITY_MISSING:
                # System Events answered, so the Apple event got through.
                self._denied.discard(AUTOMATION_MISSING)
        return issue

    def record_success(self, *, keystroke: bool) -> None:
        with self._lock:
            self._denied.discard(AUTOMATION_MISSING)
            if keystroke:
                self._denied.discard(ACCESSIBILITY_MISSING)

    def denied(self) -> frozenset[str]:
        with self._lock:
            return frozenset(self._denied)


# The process-wide ledger: the key sink and focus backend are built
# separately (``__main__`` / ``default_backend``) but must share it.
PERMISSIONS = PermissionLedger()

_KEYSTROKE_PROBE = 'tell application "System Events" to keystroke ""'


def _probe_keystroke() -> tuple[int, str]:
    """An empty keystroke exercises both grants without typing anything."""
    try:
        proc = subprocess.run(
            ["osascript", "-e", _KEYSTROKE_PROBE],
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return -1, f"osascript keystroke probe: {exc}"
    return proc.returncode, proc.stderr or ""


def _blocked_message(issue_id: str) -> str:
    app = _responsible_app_name()
    if issue_id == AUTOMATION_MISSING:
        return (
            f"Key press blocked: {app} needs Automation permission to "
            "control System Events."
        )
    return f"Key press blocked: {app} needs Accessibility permission."


_SYSTEM_EVENTS_BUNDLE_ID = "com.apple.systemevents"
_AE_NO_ERR = 0
_AE_EVENT_NOT_PERMITTED = -1743  # errAEEventNotPermitted


def _fourcc(code: str) -> int:
    return int.from_bytes(code.encode("ascii"), "big")


class _AEDesc(ctypes.Structure):
    _fields_ = [("descriptorType", ctypes.c_uint32), ("dataHandle", ctypes.c_void_p)]


@functools.cache
def _core_services() -> ctypes.CDLL:
    lib = ctypes.CDLL("/System/Library/Frameworks/CoreServices.framework/CoreServices")
    lib.AECreateDesc.argtypes = [
        ctypes.c_uint32, ctypes.c_void_p, ctypes.c_long, ctypes.POINTER(_AEDesc)
    ]
    lib.AECreateDesc.restype = ctypes.c_int16
    lib.AEDeterminePermissionToAutomateTarget.argtypes = [
        ctypes.POINTER(_AEDesc), ctypes.c_uint32, ctypes.c_uint32, ctypes.c_bool
    ]
    lib.AEDeterminePermissionToAutomateTarget.restype = ctypes.c_int32
    lib.AEDisposeDesc.argtypes = [ctypes.POINTER(_AEDesc)]
    lib.AEDisposeDesc.restype = ctypes.c_int16
    return lib


def _automation_status(status: int) -> bool | None:
    """Only ``noErr`` and ``errAEEventNotPermitted`` are answers. Not asked
    yet (-1744) isn't a denial: the first System Events call will prompt.
    """
    if status == _AE_NO_ERR:
        return True
    if status == _AE_EVENT_NOT_PERMITTED:
        return False
    return None


def _automation_permission() -> bool | None:
    """May this process send Apple events to System Events? Never prompts.

    Plain ctypes because PyObjC doesn't wrap the ``AEAddressDesc`` the
    call needs. It can block briefly; call it off the event loop.
    """
    if sys.platform != "darwin":
        return None
    try:
        lib = _core_services()
        target = _SYSTEM_EVENTS_BUNDLE_ID.encode("ascii")
        desc = _AEDesc()
        if lib.AECreateDesc(_fourcc("bund"), target, len(target), ctypes.byref(desc)) != 0:
            return None
        try:
            status = lib.AEDeterminePermissionToAutomateTarget(
                ctypes.byref(desc), _fourcc("****"), _fourcc("****"), False
            )
        finally:
            lib.AEDisposeDesc(ctypes.byref(desc))
    except Exception as exc:  # a broken probe means "unknown", never a crash
        log.debug("Automation probe failed: %s", exc)
        return None
    return _automation_status(status)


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
        ledger: PermissionLedger | None = None,
        keystroke_probe: Callable[[], tuple[int, str]] | None = None,
    ) -> None:
        self._ledger = ledger if ledger is not None else PERMISSIONS
        self._keystroke_probe = keystroke_probe or _probe_keystroke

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

    # Resolved once: ``_terminal_name`` shells out to ``ps`` and the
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
        accessibility = ACCESSIBILITY_MISSING in held or _ax_trusted() is False
        automation = AUTOMATION_MISSING in held or _automation_permission() is False
        if not (accessibility or automation):
            return []
        if self._app_name is None:
            self._app_name = _responsible_app_name()
        bundle_id = BUNDLE_ID if getattr(sys, "frozen", False) else None
        issues: list[HealthIssue] = []
        if accessibility:
            issues.append(_accessibility_missing_issue(self._app_name, bundle_id))
        if automation:
            issues.append(_automation_missing_issue(self._app_name, bundle_id))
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


def _ax_trusted() -> bool | None:
    """``None`` when the API isn't importable: unknown, not untrusted."""
    try:
        import ApplicationServices  # type: ignore[import-not-found]
    except ImportError:
        return None
    # PyObjC's stubs don't declare the AX namespace; it exists at runtime.
    return bool(ApplicationServices.AXIsProcessTrusted())  # pyright: ignore[reportAttributeAccessIssue]


# ``kAXTrustedCheckOptionPrompt``'s value, for a PyObjC that doesn't export it.
_AX_PROMPT_OPTION = "AXTrustedCheckOptionPrompt"


def request_accessibility() -> bool | None:
    """Like :func:`_ax_trusted`, but prompt when untrusted.

    The prompt also adds the app to the Accessibility list, switched off,
    so the user only flips the switch instead of finding the app with +.
    """
    try:
        import ApplicationServices  # type: ignore[import-not-found]
    except ImportError:
        return None
    key = getattr(ApplicationServices, "kAXTrustedCheckOptionPrompt", _AX_PROMPT_OPTION)
    return bool(
        ApplicationServices.AXIsProcessTrustedWithOptions({key: True})  # pyright: ignore[reportAttributeAccessIssue]
    )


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


_MOD_CLAUSE: dict[str, str] = {
    "ctrl": "control",
    "shift": "shift",
    "alt": "option",
    "super": "command",
    "meta": "command",
}

# macOS virtual key codes for ``key code``. Other printable keys go as
# ``keystroke "x"``, which is layout-correct; the brackets go by key code
# so they always hit the same physical key.
_MAC_KEY_CODE: dict[str, int] = {
    "esc": 53, "escape": 53,
    "tab": 48,
    "enter": 36, "return": 36,
    "space": 49,
    "backspace": 51,
    "delete": 117, "del": 117,
    "home": 115,
    "end": 119,
    "pageup": 116, "pgup": 116,
    "pagedown": 121, "pgdn": 121,
    "up": 126,
    "down": 125,
    "left": 123,
    "right": 124,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97,
    "f7": 98, "f8": 100, "f9": 101, "f10": 109, "f11": 103, "f12": 111,
    "capslock": 57,
    "[": 33,
    "]": 30,
}


def _build_keystroke_script(keycodes: Sequence[int]) -> str | None:
    """``None`` when the combo can't be expressed in AppleScript."""
    if not keycodes:
        return None

    mods: list[str] = []
    main_name: str | None = None
    for kc in keycodes:
        name = name_from_keycode(kc)
        if name is None:
            log.warning("[mac key] unknown evdev keycode %s", kc)
            return None
        if name in MODIFIER_MAP:
            clause = _MOD_CLAUSE.get(name)
            if clause is None:
                return None
            mods.append(clause)
        else:
            main_name = name

    if main_name is None:
        log.warning("[mac key] no main key in combo %s", keycodes)
        return None

    mod_clause = ""
    if mods:
        mod_clause = " using {" + ", ".join(f"{m} down" for m in mods) + "}"

    if len(main_name) == 1 and main_name.isprintable() and main_name not in _MAC_KEY_CODE:
        return f'tell application "System Events" to keystroke "{main_name}"{mod_clause}'

    mac_code = _MAC_KEY_CODE.get(main_name)
    if mac_code is None:
        log.warning("[mac key] no macOS mapping for key %r", main_name)
        return None
    return f'tell application "System Events" to key code {mac_code}{mod_clause}'


class MacKeySink(KeySink):
    """Keys via osascript; pointer, click and drag via Quartz CGEvents,
    which (unlike cliclick) can hold a button down across moves for the
    trackpad's tap-and-a-half drag."""

    def __init__(self, *, ledger: PermissionLedger | None = None) -> None:
        self._ledger = ledger if ledger is not None else PERMISSIONS
        self._Q, self._has_quartz = _load_quartz()
        if not self._has_quartz:
            log.warning(
                "[mac key] PyObjC Quartz not available; "
                "trackpad pointer / clicks will log only "
                "(install the macos extra: just setup-macos)"
            )
        else:
            _log_input_monitoring_hint("[mac key]")
        self._dragging_left = False
        self._check_system_events()
        self._check_ax_trust()

    def _check_system_events(self) -> None:
        """Probe both System Events grants at startup, so the warning and
        the client's banner come before the first press, not after it.
        macOS 14+ may deny keystrokes even for an app listed as granted
        (a re-add often fixes it)."""
        returncode, stderr = _probe_keystroke()
        issue = self._ledger.observe(returncode, stderr, keystroke=True)
        if returncode == 0:
            return
        reason = stderr.strip() or f"exit code {returncode}"
        grant = "Automation > System Events" if issue == AUTOMATION_MISSING else "Accessibility"
        log.warning(
            "[mac key] osascript keystroke probe failed: %s\n"
            "  Grant %s to %s in System Settings > Privacy & Security.\n"
            "  If already listed, remove it, re-add it, then restart the app.",
            reason,
            grant,
            _responsible_app_name(),
        )

    @staticmethod
    def _check_ax_trust() -> None:
        """Without Accessibility, keys and focus can still work while every
        Quartz event is dropped with no error, so say so at startup."""
        if _ax_trusted() is not False:
            return
        log.warning(
            "[mac key] Accessibility is not granted to %s — Quartz pointer / "
            "click / drag / scroll events will be silently dropped and "
            "raise_window will fail (kAXErrorAPIDisabled).\n"
            "  Grant it in System Settings > Privacy & Security > "
            "Accessibility, then restart that app.",
            _responsible_app_name(),
        )

    def emit_key(self, keycodes: list[int]) -> None:
        script = _build_keystroke_script(keycodes)
        if script is None:
            return
        proc = subprocess.Popen(
            ["osascript", "-e", script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        _, err = proc.communicate()
        err = err or ""
        issue = self._ledger.observe(proc.returncode or 0, err, keystroke=True)
        if issue is not None:
            # Raise so the client gets a toast instead of the press vanishing.
            log.warning("[mac key] osascript refused (%s): %s", issue, err.strip())
            raise PermissionDenied(issue, _blocked_message(issue))
        if err:
            log.warning("[mac key] osascript stderr: %s", err.strip())
        else:
            log.debug("[mac key] %s", script)

    def type_text(self, text: str) -> None:
        """Each character is posted as the Unicode string it is, so the
        Mac's own layout never gets a say and accents and emoji type too."""
        Q = self._Q
        if not self._has_quartz or Q is None:
            for combo in text_to_combos(text):
                self.emit_key(combo)
            return
        if _ax_trusted() is False:
            raise PermissionDenied(ACCESSIBILITY_MISSING, _blocked_message(ACCESSIBILITY_MISSING))
        for ch in text:
            if not ch.isprintable():
                log.warning("[mac text] dropping unprintable %r", ch)
                continue
            utf16_units = len(ch.encode("utf-16-le")) // 2
            for down in (True, False):
                event = Q.CGEventCreateKeyboardEvent(None, 0, down)
                # Clear the modifiers a real keyboard is holding, or Cmd
                # turns the character into a shortcut.
                Q.CGEventSetFlags(event, 0)
                Q.CGEventKeyboardSetUnicodeString(event, utf16_units, ch)
                Q.CGEventPost(Q.kCGHIDEventTap, event)
        log.debug("[mac text] %d chars", len(text))

    def untypeable(self, text: str) -> str:
        if not self._has_quartz:
            return untypeable(text)
        return "".join(ch for ch in text if not ch.isprintable())

    def emit_pointer(self, dx: int, dy: int) -> None:
        if not self._has_quartz:
            log.info("[mac pointer log] dx=%s dy=%s (no Quartz)", dx, dy)
            return
        if dx == 0 and dy == 0:
            return
        Q = self._Q
        if Q is None:
            return
        # Moves during a held left button must be ``LeftMouseDragged`` or
        # selections and windows don't drag.
        event_type = Q.kCGEventLeftMouseDragged if self._dragging_left else Q.kCGEventMouseMoved
        # Post at an absolute ``current + delta``: Quartz reads a (0, 0)
        # position as "warp to the corner" and ignores the delta fields.
        # Quartz's Y grows downward, like the wire's dy.
        current = _cursor_pos(Q)
        new_pos = Q.CGPoint(current.x + dx, current.y + dy)
        event = Q.CGEventCreateMouseEvent(
            None, event_type, new_pos, Q.kCGMouseButtonLeft
        )
        Q.CGEventPost(Q.kCGHIDEventTap, event)
        log.debug("[mac pointer] dx=%s dy=%s -> (%.1f, %.1f)", dx, dy, new_pos.x, new_pos.y)

    def emit_click(self, button: str, pressed: bool) -> None:
        if not self._has_quartz:
            log.info("[mac click log] button=%s pressed=%s (no Quartz)", button, pressed)
            return
        Q = self._Q
        if Q is None:
            return
        if button == "left":
            down_type, up_type = Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp
            button_code = Q.kCGMouseButtonLeft
        elif button == "right":
            down_type, up_type = Q.kCGEventRightMouseDown, Q.kCGEventRightMouseUp
            button_code = Q.kCGMouseButtonRight
        else:
            log.warning("[mac click] unknown button %r", button)
            return
        event_type = down_type if pressed else up_type
        # The current position, not (0, 0), which would warp the cursor.
        current = _cursor_pos(Q)
        event = Q.CGEventCreateMouseEvent(None, event_type, current, button_code)
        Q.CGEventPost(Q.kCGHIDEventTap, event)
        if button == "left":
            self._dragging_left = pressed
        log.debug("[mac click] button=%s pressed=%s", button, pressed)

    def close(self) -> None:
        pass


def _cursor_pos(Q: ModuleType):
    return Q.CGEventGetLocation(Q.CGEventCreate(None))


class MacScrollSink(ScrollSink):
    """Wheel events via Quartz (AppleScript can't scroll). The wire's
    hi-res deltas (1/120 detent) accumulate into one line event per detent."""

    DETENT = 120

    def __init__(self) -> None:
        self._Quartz, self._available = _load_quartz()
        if self._available:
            log.info("[mac scroll] Quartz loaded; wheel events will be injected")
            _log_input_monitoring_hint("[mac scroll]")
        else:
            log.warning(
                "[mac scroll] PyObjC Quartz not available; "
                "jogstrip will log only "
                "(install the macos extra: just setup-macos)"
            )
        self._wheel_remainder = 0

    def emit_scroll(self, delta: int) -> None:
        if delta == 0:
            return
        if not self._available:
            log.info("[mac scroll log] delta=%s (no Quartz)", delta)
            return
        self._wheel_remainder += delta
        # Truncate toward zero, not floor: ``-4 // 120`` is ``-1``, which
        # fires a detent on the first downward tick and skews the remainder.
        detents = int(self._wheel_remainder / self.DETENT)
        if detents == 0:
            return
        self._wheel_remainder -= int(detents) * self.DETENT
        Q = self._Quartz
        if Q is None:
            return
        event = Q.CGEventCreateScrollWheelEvent(
            None,
            Q.kCGScrollEventUnitLine,
            1,  # one wheel axis (vertical)
            int(detents),
        )
        Q.CGEventPost(Q.kCGHIDEventTap, event)
        log.debug("[mac scroll] line events=%s (delta=%s)", int(detents), delta)

    def close(self) -> None:
        pass
