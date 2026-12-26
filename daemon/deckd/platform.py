from __future__ import annotations

import asyncio
import logging
import os
import sys
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # Type-only: ``protocol`` -> ``decks`` -> ``platform`` would cycle at
    # import time, and the base implementation never builds one.
    from .protocol import HealthIssue

log = logging.getLogger("deckd.platform")


# Substrings, not exact names, so ``org.mozilla.firefox``, ``firefox-esr``
# and ``Navigator`` (Firefox's X11 wm_class) all count.
_BROWSER_MARKERS = (
    "firefox",
    "navigator",  # Firefox's X11 wm_class
    "mozilla",
    "librewolf",
    "waterfox",
    "zen",
    "chrome",
    "chromium",
    "brave",
    "edge",
    "vivaldi",
    "opera",
    "safari",
    "epiphany",  # GNOME Web
)


@dataclass(frozen=True)
class AppInfo:
    app_id: str | None
    wm_class: str | None
    title: str | None = None
    pid: int | None = None

    @property
    def identity(self) -> str:
        return self.app_id or self.wm_class or "unknown"

    @property
    def is_browser(self) -> bool:
        """Best-effort: it only gates the web-app badge, never deck
        resolution, so a miss costs a badge, not a wrong deck."""
        hay = f"{self.app_id or ''} {self.wm_class or ''}".casefold()
        return any(marker in hay for marker in _BROWSER_MARKERS)


@dataclass(frozen=True)
class WindowInfo:
    """One open window, enumerated by a platform backend.

    ``window_id`` is the platform's own window id, stringified: stable for
    the window's lifetime and opaque to the daemon and the client.
    """

    window_id: str
    wm_class: str | None
    gtk_application_id: str | None
    sandboxed_app_id: str | None
    title: str | None
    workspace: int | None
    minimized: bool
    app_name: str | None = None
    # Lets a now-playing row find its player's window by the MPRIS bus
    # owner's pid.
    pid: int | None = None


@dataclass(frozen=True)
class SessionState:
    """Session screen state, split in two on purpose.

    A single ``locked`` driven by ``org.gnome.ScreenSaver.GetActive`` would
    be wrong: that goes true for a blank that hasn't locked yet, and stays
    true forever when Automatic Screen Lock is off, so gating input on it
    would forfeit "wake my desktop from my phone".

    - ``locked`` — credentials are required. Drives the daemon-side refusal.
    - ``blanked`` — the screen is off. Drives only the client UI; input stays
      enabled so the first press wakes the screen.
    """

    locked: bool = False
    blanked: bool = False


# Each opt-in capability flag and the method a backend overrides to provide
# it. ``watch_active_app`` is not opt-in: every backend has it.
CAPABILITY_METHODS: dict[str, str] = {
    "watch_windows": "watch_windows",
    "raise_window": "raise_window",
    "raise_app": "raise_app",
    "session_lock": "watch_session_state",
    "session_blank": "watch_session_state",
}

CAPABILITIES: frozenset[str] = frozenset({"watch_active_app", *CAPABILITY_METHODS})


class PlatformBackend:
    # Latest error of an ongoing focus-query failure streak, None when the
    # last poll succeeded. Maintained by :meth:`watch_active_app`.
    _focus_query_error: str | None = None

    def capabilities(self) -> frozenset[str]:
        """Capability flags the server reads once at startup.

        Derived, never declared: a backend has an opt-in capability exactly
        when it overrides the method in :data:`CAPABILITY_METHODS`, so it
        can't advertise a surface whose method would raise
        :class:`UnimplementedCapability`. A missing flag means the matching
        wire frames are never produced, so the client shows that surface's
        empty state.
        """
        cls = type(self)
        return frozenset({"watch_active_app"}) | {
            capability
            for capability, method in CAPABILITY_METHODS.items()
            if getattr(cls, method) is not getattr(PlatformBackend, method)
        }

    def health_issues(self) -> "list[HealthIssue]":
        """OS-level problems that make input silently fail.

        Polled every few seconds, so it must be cheap and must re-probe on
        every call: a permission granted while the daemon runs has to clear
        the issue without a restart.
        """
        return []

    async def start(self) -> None:
        """Acquire long-lived resources needed before the first
        ``get_active_app`` call."""

    async def stop(self) -> None:
        """Release whatever ``start`` acquired."""

    async def watch_session_state(
        self, *, interval_s: float = 2.0
    ) -> AsyncIterator[SessionState]:
        """Yield a :class:`SessionState` on every locked/blanked transition.

        Only a backend that can really observe lock state may override this
        (overriding advertises ``session_lock`` and ``session_blank``): the
        client's lock view is driven by the ``state`` frames, so a backend
        without them never strands the client in a lock view it can't clear.
        """
        raise UnimplementedCapability(
            "this backend does not implement watch_session_state",
            capability="session_lock",
        )
        yield  # type: ignore[unreachable]  # make this an async generator for override compat

    async def get_active_app(self) -> AppInfo:
        raise NotImplementedError

    async def watch_active_app(self, *, interval_s: float = 0.1) -> AsyncIterator[AppInfo]:
        # Query errors (extension not yet owning the bus name at login,
        # gnome-shell restart, a bus timeout) must not escape: an
        # exception here ends the generator and with it the server's
        # focus task, silently pinning every client to the default deck.
        # Log the first failure of a streak, wait it out, and resume.
        # The streak's latest error is kept on ``_focus_query_error`` so
        # ``/diag`` can report a watcher that is alive but not working.
        last: AppInfo | None = None
        while True:
            try:
                current = await self.get_active_app()
            except Exception as exc:
                if self._focus_query_error is None:
                    log.warning("focus query failed (will keep retrying): %s", exc)
                self._focus_query_error = str(exc) or type(exc).__name__
                await self._await_focus_change(interval_s, failing=True)
                continue
            if self._focus_query_error is not None:
                log.info("focus query recovered")
                self._focus_query_error = None
            if current != last:
                last = current
                yield current
            await self._await_focus_change(interval_s, failing=False)

    async def _await_focus_change(self, interval_s: float, *, failing: bool) -> None:
        """Return when the focus may have changed. A backend that is told
        about changes overrides this to wait for the notification."""
        await asyncio.sleep(interval_s)

    async def watch_windows(
        self, *, interval_s: float = 0.1
    ) -> AsyncIterator[Sequence[WindowInfo]]:
        """Enumerate every open window, polling at ``interval_s``.

        Each snapshot is most-recently-used first: the focused window, then
        the rest by last use (GNOME: ``get_user_time()``, as Mutter's own
        alt-tab list; KDE: stacking order, topmost first; macOS:
        front-to-back). Callers that take the first matching window
        (``raise_app``, the now-playing raise) rely on it.
        """
        raise UnimplementedCapability(
            "this backend does not implement watch_windows",
            capability="watch_windows",
        )
        yield  # type: ignore[unreachable]  # make this an async generator for override compat

    async def raise_window(self, window_id: str) -> None:
        """Raise (focus) the window a :meth:`watch_windows` snapshot named.

        Fire-and-forget: a stale id or a bus failure reaches the server as
        a diagnostic ``raise_failed`` event, never the user as an error.
        """
        raise UnimplementedCapability(
            "this backend does not implement raise_window",
            capability="raise_window",
        )

    async def raise_app(self, identity: str) -> bool:
        raise UnimplementedCapability(
            "this backend does not implement raise_app",
            capability="raise_app",
        )


class RaiseWindowFailed(RuntimeError):
    """The window manager declined the raise, almost always because the
    id retired between the snapshot and the tap. Distinct from a bus
    failure so the diagnostic can say which."""

    def __init__(self, window_id: str) -> None:
        super().__init__(f"window manager declined to raise window {window_id!r}")
        self.window_id = window_id


class FocusBackendUnavailable(RuntimeError):
    """A focus backend's mechanism (a binary, a D-Bus service) isn't
    usable. ``hint`` tells the user what to install or grant."""

    def __init__(self, message: str, *, hint: str = "") -> None:
        super().__init__(message)
        self.hint = hint


class UnimplementedCapability(RuntimeError):
    """The backend has no way to provide an opt-in capability (e.g. X11
    has no window enumeration).

    Raised only by :class:`PlatformBackend`'s own stubs, which callers
    never reach: they check :meth:`PlatformBackend.capabilities` first.
    Unlike :class:`FocusBackendUnavailable` there is nothing for the user
    to install, so it carries no hint.
    """

    def __init__(self, message: str, *, capability: str = "") -> None:
        super().__init__(message)
        self.capability = capability


def default_backend() -> PlatformBackend:
    if sys.platform == "darwin":
        from .platform_macos import MacFocusBackend

        return MacFocusBackend()
    if os.environ.get("XDG_SESSION_TYPE") == "x11":
        from .platform_x11 import X11FocusBackend

        return X11FocusBackend()
    if _is_kde_wayland_session():
        from .platform_kde import KdeFocusBackend

        return KdeFocusBackend()
    from .platform_gnome import GnomeShellFocusBackend

    return GnomeShellFocusBackend()


def _is_kde_wayland_session() -> bool:
    """KDE on X11 is left to the xdotool backend. ``XDG_CURRENT_DESKTOP``
    is a colon-separated list whose case varies by distro."""
    if os.environ.get("XDG_SESSION_TYPE") != "wayland":
        return False
    desktops = os.environ.get("XDG_CURRENT_DESKTOP", "")
    return "KDE" in {part.upper() for part in desktops.split(":") if part}


async def _run(*args: str) -> str:
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    if proc.returncode != 0:
        message = stderr.decode().strip() or stdout.decode().strip()
        raise RuntimeError(f"{' '.join(args)} failed: {message}")
    return stdout.decode().strip()
