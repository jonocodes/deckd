"""The ``applescript:`` action, macOS's counterpart to ``dbus:``.

Unlike ``shell:`` it waits for the result, so a permission refusal (-1743
Automation, 1002 Accessibility) reaches the presser as a toast. Any other
failure is the script's own business and is only logged.
"""
from __future__ import annotations

import asyncio
import logging
import re

from .input import PermissionDenied

log = logging.getLogger("deckd.applescript")

# Long enough for an app to launch first; far shorter than AppleScript's own
# minutes-long Apple-event timeout, which a hung app or unanswered prompt hits.
OSASCRIPT_TIMEOUT_S = 10.0

# No health issue (so no banner) behind this one: deckd can't recheck an
# arbitrary app's grant without sending it an Apple event.
AUTOMATION_APP_MISSING = "automation_app_missing"

_SYSTEM_EVENTS = "System Events"

# ``Not authorized to send Apple events to Music. (-1743)``. English only;
# the script's own ``tell`` is the fallback.
_REFUSED_TARGET = re.compile(r"send Apple events to (.+?)\.\s*\(-1743\)")
_TELL_TARGET = re.compile(r'\btell\s+(?:application|app)\s+"([^"]+)"', re.IGNORECASE)


class AppleScriptFailed(RuntimeError):
    """osascript failed or timed out for a reason other than a permission."""


def osascript_argv(script: str) -> list[str]:
    """Blank lines are kept so osascript's error ranges line up with the deck file."""
    argv = ["osascript"]
    for line in script.rstrip("\n").split("\n"):
        argv += ["-e", line]
    return argv


def _refused_target(script: str, stderr: str) -> str | None:
    match = _REFUSED_TARGET.search(stderr)
    if match is not None:
        return match.group(1)
    targets = {m.group(1) for m in _TELL_TARGET.finditer(script)}
    if len(targets) == 1:
        return targets.pop()
    return None


def _permission_refusal(script: str, stderr: str) -> PermissionDenied | None:
    """System Events refusals are the grants deckd's own keys and focus use, so
    they feed the shared ledger (and banner); other apps only toast."""
    from . import macos_permissions as tcc

    issue = tcc.classify_osascript_error(stderr)
    if issue is None:
        return None
    app = tcc._responsible_app_name()
    if issue == tcc.ACCESSIBILITY_MISSING:
        tcc.PERMISSIONS.record_failure(stderr)
        return PermissionDenied(
            issue, f"AppleScript blocked: {app} needs Accessibility permission."
        )
    target = _refused_target(script, stderr)
    if target == _SYSTEM_EVENTS:
        tcc.PERMISSIONS.record_failure(stderr)
        return PermissionDenied(
            tcc.AUTOMATION_MISSING,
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
