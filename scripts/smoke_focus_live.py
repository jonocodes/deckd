#!/usr/bin/env python3
"""Live-bus GNOME focus smoke test: the real ``GnomeShellFocusBackend``
against the installed extension. The daemon-side tests run against a fake
extension, so only this catches extension drift (a method on the wrong
object once made ``ListWindows`` silently return ``[]``). Skips and exits 0
when ``org.deckd.Focus`` isn't on the session bus.
"""
from __future__ import annotations

import asyncio

from deckd.platform import AppInfo, RaiseWindowFailed, WindowInfo
from deckd.platform_gnome import GnomeShellFocusBackend

BOGUS_WINDOW_ID = "deckd-smoke-bogus-window-id"


async def _focus_name_owned(backend: GnomeShellFocusBackend) -> bool:
    """A missing dbus-fast, an unreachable bus and an uninstalled extension
    all collapse to the same "skip" answer."""
    try:
        (owned,) = await backend._session.call(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "NameHasOwner",
            "s",
            (GnomeShellFocusBackend.BUS_NAME,),
        )
    except Exception:
        return False
    return owned is True


async def _run_checks(backend: GnomeShellFocusBackend) -> list[str]:
    failures: list[str] = []

    # The parse itself is the contract check: a renamed key or a non-JSON
    # reply raises here.
    active = await backend.get_active_app()
    print(f"GetActiveWindow -> {active}")
    if not isinstance(active, AppInfo):
        failures.append(f"GetActiveWindow returned {type(active).__name__}, not AppInfo")

    # A session with windows open (this terminal counts) must enumerate at
    # least one; empty here was the wrong-receiver bug.
    windows = await backend._list_windows_once()
    print(f"ListWindows -> {len(windows)} window(s)")
    if not windows:
        failures.append(
            "ListWindows returned []; on a session with windows open this is "
            "the e166242 receiver bug (open at least one normal window and retry)"
        )
    for i, win in enumerate(windows):
        if not isinstance(win, WindowInfo):
            failures.append(f"ListWindows[{i}] is {type(win).__name__}, not WindowInfo")
        elif not win.window_id:
            failures.append(f"ListWindows[{i}] has an empty window_id ({win!r})")

    pushes = await backend._probe_extension_pushes()
    print(f"{GnomeShellFocusBackend.WINDOWS_SIGNAL} declared -> {pushes}")
    if not pushes:
        failures.append(
            f"the installed extension doesn't declare {GnomeShellFocusBackend.WINDOWS_SIGNAL}, "
            "so the daemon falls back to polling it; reinstall it "
            "(`just install-focus-extension`) and log out/in"
        )

    # A bogus id must be declined, not silently accepted.
    try:
        await backend.raise_window(BOGUS_WINDOW_ID)
    except RaiseWindowFailed as exc:
        print(f"RaiseWindow({BOGUS_WINDOW_ID!r}) -> declined (RaiseWindowFailed: {exc.window_id!r}) ✓")
    else:
        failures.append(
            f"RaiseWindow({BOGUS_WINDOW_ID!r}) returned true for a bogus id "
            "(expected false / RaiseWindowFailed)"
        )

    return failures


async def _main() -> int:
    backend = GnomeShellFocusBackend()
    try:
        return await _smoke(backend)
    finally:
        await backend.stop()


async def _smoke(backend: GnomeShellFocusBackend) -> int:
    if not await _focus_name_owned(backend):
        print(
            f"SKIP: {GnomeShellFocusBackend.BUS_NAME} is not owned on the session "
            "bus. Run on a GNOME session with the deckd-focus@local extension "
            "enabled (`just install-focus-extension`)."
        )
        return 0

    failures = await _run_checks(backend)
    if failures:
        for f in failures:
            print(f"FAIL: {f}")
        return 1
    print("PASS: live org.deckd.Focus answered GetActiveWindow / ListWindows / "
          "RaiseWindow with well-formed responses")
    return 0


def main() -> None:
    raise SystemExit(asyncio.run(_main()))


if __name__ == "__main__":
    main()
