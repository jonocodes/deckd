"""The ``applescript:`` action: run an AppleScript on macOS.

macOS's counterpart to ``dbus:``: where a Linux deck calls an app's D-Bus
method, a Mac deck asks the app through AppleScript
(``tell application "Music" to playpause``).

The script goes to ``osascript`` as ``-e`` arguments, one per line, never
through a shell, so quotes in the script need no escaping. Unlike ``shell:``
this waits for the result, under a timeout, so a refusal can reach the
client: macOS answers an Apple event it won't allow with ``-1743`` (the
Automation grant for that target app is off) or, for System Events
keystrokes, ``1002`` (Accessibility). Those become :class:`PermissionDenied`
and the server toasts the presser, as for a refused key press (#196). Any
other failure is the script's own business and is only logged.
"""
from __future__ import annotations

import asyncio
import logging
import re

from .input import PermissionDenied

log = logging.getLogger("deckd.applescript")

# Long enough for an app that has to launch first; short enough that a hung
# app (or an unanswered consent prompt) doesn't hold the press for minutes,
# which is AppleScript's own default Apple-event timeout.
OSASCRIPT_TIMEOUT_S = 10.0

# ``action_error.issue_id`` for a script refused Automation of an app other
# than System Events. There is no health issue (and so no banner) behind it:
# deckd can't recheck a grant for an arbitrary app without sending it an
# Apple event, so the toast itself says where to fix it.
AUTOMATION_APP_MISSING = "automation_app_missing"

_SYSTEM_EVENTS = "System Events"

# ``Not authorized to send Apple events to Music. (-1743)``. English only;
# the script's own ``tell`` is the fallback.
_REFUSED_TARGET = re.compile(r"send Apple events to (.+?)\.\s*\(-1743\)")
_TELL_TARGET = re.compile(r'\btell\s+(?:application|app)\s+"([^"]+)"', re.IGNORECASE)


class AppleScriptFailed(RuntimeError):
    """osascript failed or timed out for a reason other than a permission."""


def osascript_argv(script: str) -> list[str]:
    """``osascript`` argv for ``script``: one ``-e`` per line.

    osascript joins its ``-e`` arguments with newlines, so a YAML block
    string runs as written. A trailing newline (YAML's ``|`` keeps one) is
    dropped; blank lines inside the script are kept so osascript's error
    ranges line up with the deck file.
    """
    argv = ["osascript"]
    for line in script.rstrip("\n").split("\n"):
        argv += ["-e", line]
    return argv


def _refused_target(script: str, stderr: str) -> str | None:
    """The app a ``-1743`` refusal was for, or ``None`` if it can't be told."""
    match = _REFUSED_TARGET.search(stderr)
    if match is not None:
        return match.group(1)
    targets = {m.group(1) for m in _TELL_TARGET.finditer(script)}
    if len(targets) == 1:
        return targets.pop()
    return None


def _permission_refusal(script: str, stderr: str) -> PermissionDenied | None:
    """Map a failed run to :class:`PermissionDenied`, or ``None`` if unrelated.

    Refusals that are about System Events (Automation of it, or its
    keystrokes needing Accessibility) are the same grants deckd's own keys
    and focus use, so they go into the shared ledger and raise the banner.
    Automation of any other app only toasts.
    """
    from . import platform_macos as mac

    issue = mac.classify_osascript_error(stderr)
    if issue is None:
        return None
    app = mac._responsible_app_name()
    if issue == mac.ACCESSIBILITY_MISSING:
        mac.PERMISSIONS.record_failure(stderr)
        return PermissionDenied(
            issue, f"AppleScript blocked: {app} needs Accessibility permission."
        )
    target = _refused_target(script, stderr)
    if target == _SYSTEM_EVENTS:
        mac.PERMISSIONS.record_failure(stderr)
        return PermissionDenied(
            mac.AUTOMATION_MISSING,
            f"AppleScript blocked: {app} needs Automation permission to "
            f"control {_SYSTEM_EVENTS}.",
        )
    what = target if target is not None else "the app the script talks to"
    return PermissionDenied(
        AUTOMATION_APP_MISSING,
        f"AppleScript blocked: {app} needs Automation permission to control "
        f"{what}. Turn it on in System Settings → Privacy & Security → "
        "Automation.",
    )


async def run_applescript(script: str, *, timeout: float | None = None) -> str:
    """Run ``script`` with osascript and return its stdout, stripped.

    Raises :class:`PermissionDenied` when macOS refused it for want of a
    grant, and :class:`AppleScriptFailed` for any other non-zero exit or a
    timeout (osascript is killed). Cancelling the caller kills it too.
    """
    if timeout is None:
        timeout = OSASCRIPT_TIMEOUT_S
    first_line = script.strip().split("\n", 1)[0]
    log.info("[applescript] %s", first_line)
    try:
        proc = await asyncio.create_subprocess_exec(
            *osascript_argv(script),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        raise AppleScriptFailed(f"could not start osascript: {exc}") from exc
    try:
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        await _kill(proc)
        raise AppleScriptFailed(
            f"osascript timed out after {timeout:g}s and was stopped (the app "
            "may be busy, or macOS may be waiting on a permission prompt: "
            "answer it and press again)"
        ) from None
    except BaseException:
        await _kill(proc)
        raise
    stdout = out_b.decode("utf-8", errors="replace").strip()
    stderr = err_b.decode("utf-8", errors="replace").strip()
    if stdout:
        log.debug("[applescript] stdout: %s", stdout)
    if stderr:
        log.debug("[applescript] stderr: %s", stderr)
    if proc.returncode:
        refusal = _permission_refusal(script, stderr)
        if refusal is not None:
            log.warning("[applescript] refused (%s): %s", refusal.issue_id, stderr)
            raise refusal
        raise AppleScriptFailed(f"osascript exited {proc.returncode}: {stderr}")
    return stdout


async def _kill(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        await proc.wait()
