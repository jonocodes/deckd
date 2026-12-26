"""Print ``org.deckd.Focus.ListWindows()``-shaped JSON from ``xdotool``, so the
wire shape can be exercised without GNOME Shell. xdotool can't see the GTK
application id or sandboxed id, so those are always null.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "daemon"))

from deckd.platform_gnome import _window_info_from_payload  # noqa: E402  (path mutation above)


async def _xdotool_windows() -> list[dict]:
    """No ``xdotool`` yields ``[]``, which the daemon treats as a legitimate
    snapshot, so a missing tool is a no-op rather than a failure."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "xdotool",
            "search",
            "--onlyvisible",
            "--screen",
            "root",
            "",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await proc.communicate()
    except FileNotFoundError:
        return []
    if proc.returncode != 0:
        return []
    ids = [line.strip() for line in stdout.decode().splitlines() if line.strip()]
    entries: list[dict] = []
    for wid in ids:
        wm_class = await _run_xdotool("getwindowclassname", wid) or None
        title = await _run_xdotool("getwindowname", wid) or None
        entries.append(
            {
                "window_id": wid,
                "wm_class": wm_class,
                "gtk_application_id": None,
                "sandboxed_app_id": None,
                "title": title,
                "workspace": 0,
                "minimized": False,
            }
        )
    return entries


async def _run_xdotool(*args: str) -> str:
    try:
        proc = await asyncio.create_subprocess_exec(
            "xdotool",
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await proc.communicate()
    except FileNotFoundError:
        return ""
    if proc.returncode != 0:
        return ""
    return stdout.decode().strip()


async def emit(*, once: bool, interval_s: float) -> None:
    last: list[str] | None = None
    while True:
        entries = await _xdotool_windows()
        # Round-trip through the daemon's parser so unexpected fields
        # surface here rather than as silent drift in the daemon.
        validated = [_window_info_from_payload(e).__dict__ for e in entries]
        rendered = json.dumps(validated)
        if rendered != last:
            print(rendered, flush=True)
            last = rendered
        if once:
            return
        await asyncio.sleep(interval_s)


def main() -> None:
    parser = argparse.ArgumentParser(prog="list_windows_fixture.py")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=float, default=0.1)
    args = parser.parse_args()
    try:
        asyncio.run(emit(once=args.once, interval_s=args.interval))
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()