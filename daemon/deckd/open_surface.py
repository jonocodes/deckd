"""Open the control surface in the browser when the AppImage is launched from the GUI.

deckd has no window, so a launch from an app menu would otherwise look like
nothing happened.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable, Mapping

__all__ = [
    "NO_OPEN_FLAG",
    "OPEN_FLAG",
    "browser_env",
    "launch_or_attach",
    "open_url",
    "open_when_ready",
    "probe",
    "resolve_open",
    "surface_url",
]

OPEN_FLAG = "--open"
NO_OPEN_FLAG = "--no-open"

# Bind specs that make the daemon reachable from this machine's own browser.
_V4_LOCAL = {"127.0.0.1", "0.0.0.0", "localhost"}
_V6_LOCAL = {"::1", "::"}


def resolve_open(
    extra: list[str],
    *,
    stdin_isatty: bool,
    environ: Mapping[str, str],
) -> tuple[bool, list[str]]:
    explicit: bool | None = None
    rest: list[str] = []
    for arg in extra:
        if arg == OPEN_FLAG:
            explicit = True
        elif arg == NO_OPEN_FLAG:
            explicit = False
        else:
            rest.append(arg)
    if "-h" in rest or "--help" in rest:
        return False, rest
    if explicit is not None:
        return explicit, rest
    has_display = bool(environ.get("WAYLAND_DISPLAY") or environ.get("DISPLAY"))
    return (not stdin_isatty and has_display), rest


def surface_url(argv: list[str]) -> str | None:
    from .__main__ import parse_args

    args = parse_args(argv)
    if args.port == 0:
        return None
    binds = args.bind
    if binds is None or any(b in _V4_LOCAL for b in binds):
        return f"http://127.0.0.1:{args.port}/"
    if any(b in _V6_LOCAL for b in binds):
        return f"http://[::1]:{args.port}/"
    return None


def probe(url: str, timeout: float = 1.0) -> bool:
    """Checks the body's shape so an unrelated server on the port isn't mistaken for deckd."""
    try:
        with urllib.request.urlopen(f"{url}health", timeout=timeout) as resp:
            body = json.loads(resp.read())
    except (OSError, ValueError):
        return False
    return isinstance(body, dict) and body.get("ok") is True and "hostname" in body


def browser_env(environ: Mapping[str, str], *, frozen: bool) -> dict[str, str]:
    """A browser inheriting PyInstaller's ``LD_LIBRARY_PATH`` loads the bundle's
    libssl/libstdc++ and crashes, so restore the caller's saved value."""
    env = dict(environ)
    if not frozen:
        return env
    orig = env.pop("LD_LIBRARY_PATH_ORIG", None)
    if orig:
        env["LD_LIBRARY_PATH"] = orig
    else:
        env.pop("LD_LIBRARY_PATH", None)
    return env


def open_url(
    url: str,
    *,
    environ: Mapping[str, str] | None = None,
    frozen: bool | None = None,
    popen: Callable[..., object] = subprocess.Popen,
) -> bool:
    env = browser_env(
        os.environ if environ is None else environ,
        frozen=bool(getattr(sys, "frozen", False)) if frozen is None else frozen,
    )
    try:
        popen(
            ["xdg-open", url],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        print(f"deckd: could not run xdg-open; open {url} in a browser", file=sys.stderr)
        return False
    return True


def open_when_ready(
    url: str,
    *,
    is_up: Callable[[str], bool] = probe,
    opener: Callable[[str], bool] = open_url,
    timeout: float = 30.0,
    interval: float = 0.25,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> bool:
    deadline = clock() + timeout
    while True:
        if is_up(url):
            return opener(url)
        if clock() >= deadline:
            return False
        sleep(interval)


def launch_or_attach(
    url: str,
    *,
    is_up: Callable[[str], bool] = probe,
    opener: Callable[[str], bool] = open_url,
    spawn: Callable[[Callable[[], object]], None],
) -> bool:
    """True means "done, exit now": a daemon already running just gets the
    browser, so a second click never fights over the port."""
    if is_up(url):
        print(f"deckd is already running at {url}; opening it", file=sys.stderr)
        opener(url)
        return True
    spawn(lambda: open_when_ready(url, is_up=is_up, opener=opener))
    return False
