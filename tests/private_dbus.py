"""A throwaway ``dbus-daemon`` for tests that need a real bus."""
from __future__ import annotations

import asyncio
import shutil
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import cast

import pytest

requires_dbus_daemon = pytest.mark.skipif(
    shutil.which("dbus-daemon") is None, reason="dbus-daemon not on PATH"
)

_BUS_CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <listen>unix:dir={dir}</listen>
  <auth>EXTERNAL</auth>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>
"""


@asynccontextmanager
async def private_bus() -> AsyncIterator[str]:
    """Yield the address of a fresh bus, torn down on exit."""
    # A short dir: macOS caps unix socket paths at 104 bytes, and pytest's
    # tmp_path under /private/var/folders is already most of that.
    sock_dir = Path(tempfile.mkdtemp(prefix="deckd-bus-", dir="/tmp"))
    config = sock_dir / "bus.conf"
    config.write_text(_BUS_CONFIG.format(dir=sock_dir))
    proc = await asyncio.create_subprocess_exec(
        cast(str, shutil.which("dbus-daemon")),
        f"--config-file={config}",
        "--nofork",
        "--print-address=1",
        stdout=asyncio.subprocess.PIPE,
    )
    assert proc.stdout is not None
    try:
        line = await asyncio.wait_for(proc.stdout.readline(), 10)
        yield line.decode().strip()
    finally:
        if proc.returncode is None:
            proc.terminate()
        await proc.wait()
        shutil.rmtree(sock_dir, ignore_errors=True)
