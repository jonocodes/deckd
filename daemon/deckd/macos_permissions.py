"""The macOS privacy (TCC) grants deckd needs, Accessibility and
Automation of System Events, shared by the focus backend, the input sinks
and AppleScript actions."""

from __future__ import annotations

import ctypes
import functools
import logging
import os
import re
import subprocess
import sys
import threading

from .macos_app import GRANT_ACCESSIBILITY_TITLE
from .protocol import HealthIssue

__all__ = [
    "ACCESSIBILITY_MISSING",
    "AUTOMATION_MISSING",
    "PERMISSIONS",
    "PermissionLedger",
    "accessibility_missing_issue",
    "automation_missing_issue",
    "automation_permission",
    "ax_trusted",
    "blocked_message",
    "classify_osascript_error",
    "log_input_monitoring_hint",
    "probe_keystroke",
    "request_accessibility",
    "responsible_app_name",
]

log = logging.getLogger("deckd.macos_permissions")

ACCESSIBILITY_MISSING = "accessibility_missing"
AUTOMATION_MISSING = "automation_system_events_missing"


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


def responsible_app_name() -> str:
    """The app macOS charges this process's permissions to: TCC grants
    follow the *responsible* process, ``deckd.app`` when packaged, else
    the terminal that launched the daemon."""
    if getattr(sys, "frozen", False):
        return "deckd.app"
    return _terminal_name()


def log_input_monitoring_hint(prefix: str) -> None:
    log.info(
        "%s macOS 15+ may require Input Monitoring permission for %s "
        "(System Settings > Privacy & Security > Input Monitoring)",
        prefix,
        responsible_app_name(),
    )


def accessibility_missing_issue(app: str, bundle_id: str | None) -> HealthIssue:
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


def automation_missing_issue(app: str, bundle_id: str | None) -> HealthIssue:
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


def probe_keystroke() -> tuple[int, str]:
    """An empty keystroke exercises both grants without typing anything."""
    try:
        proc = subprocess.run(
            ["osascript", "-e", _KEYSTROKE_PROBE],
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return -1, f"osascript keystroke probe: {exc}"
    return proc.returncode, proc.stderr or ""


def blocked_message(issue_id: str) -> str:
    app = responsible_app_name()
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


def automation_permission() -> bool | None:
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


def ax_trusted() -> bool | None:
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
    """Like :func:`ax_trusted`, but prompt when untrusted.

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
