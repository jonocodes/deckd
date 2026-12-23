"""``dbus:`` actions against a real, private ``dbus-daemon``.

The fake bus in conftest records whatever ``Message`` it is handed, so it
can't tell whether the destination exists or whether the body survives
marshalling. These tests export services on a throwaway bus and check
what actually arrives.
"""
from __future__ import annotations

import asyncio
import logging
import shutil
import tempfile
from pathlib import Path
from typing import Any, AsyncIterator, cast

import pytest

from conftest import requires_dbus

from deckd.actions import ActionContext, execute as run_action, execute_macro
from deckd.decks import Action, Macro, MacroStep, Widget

pytestmark = [
    requires_dbus,
    pytest.mark.skipif(shutil.which("dbus-daemon") is None, reason="dbus-daemon not on PATH"),
]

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


@pytest.fixture
async def bus_address() -> AsyncIterator[str]:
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
    line = await asyncio.wait_for(proc.stdout.readline(), 10)
    try:
        yield line.decode().strip()
    finally:
        proc.terminate()
        await proc.wait()
        shutil.rmtree(sock_dir, ignore_errors=True)


def _make_services() -> tuple[Any, Any, list[tuple]]:
    from dbus_fast.service import ServiceInterface, method

    calls: list[tuple] = []

    # Shaped like logind: the bus name is the interface minus its last segment.
    class Manager(ServiceInterface):
        def __init__(self) -> None:
            super().__init__("org.deckdtest.login1.Manager")

        @method()
        def Suspend(self, interactive: "b"):  # pyright: ignore[reportUndefinedVariable]
            calls.append(("Suspend", interactive))

        @method()
        def SetVolume(self, level: "u", label: "s"):  # pyright: ignore[reportUndefinedVariable]
            calls.append(("SetVolume", level, label))

    # Shaped like org.freedesktop.Notifications: bus name == interface.
    class Notifications(ServiceInterface):
        def __init__(self) -> None:
            super().__init__("org.deckdtest.Notifications")

        @method()
        def Ping(self):
            calls.append(("Ping",))

    return Manager(), Notifications(), calls


@pytest.fixture
async def services(bus_address: str) -> AsyncIterator[list[tuple]]:
    from dbus_fast.aio import MessageBus

    manager, notifications, calls = _make_services()
    a = await MessageBus(bus_address=bus_address).connect()
    a.export("/org/deckdtest/login1", manager)
    await a.request_name("org.deckdtest.login1")
    b = await MessageBus(bus_address=bus_address).connect()
    b.export("/org/deckdtest/Notifications", notifications)
    await b.request_name("org.deckdtest.Notifications")
    try:
        yield calls
    finally:
        a.disconnect()
        b.disconnect()


def _ctx(bus_address: str) -> ActionContext:
    from dbus_fast.aio import MessageBus

    return ActionContext(
        send_deck=lambda: asyncio.sleep(0),
        get_current_deck=cast(Any, lambda: None),
        current_app="default",
        key_sink=None,
        dbus_bus_factory=cast(Any, lambda _bus_type: MessageBus(bus_address=bus_address)),
    )


async def _press(value: str, bus_address: str) -> None:
    widget = Widget(id="b", kind="button", action=Action(dbus=value))
    await run_action(widget, _ctx(bus_address))


async def _settle(calls: list[tuple], n: int) -> None:
    for _ in range(50):
        if len(calls) >= n:
            return
        await asyncio.sleep(0.02)


async def test_destination_is_the_longest_owned_prefix(services, bus_address) -> None:
    await _press("org.deckdtest.login1.Manager.Suspend false", bus_address)
    await _settle(services, 1)
    assert services == [("Suspend", False)]


async def test_destination_can_be_the_whole_interface(services, bus_address) -> None:
    await _press("org.deckdtest.Notifications.Ping", bus_address)
    await _settle(services, 1)
    assert services == [("Ping",)]


async def test_args_are_typed_from_the_method_signature(services, bus_address) -> None:
    await _press(
        "org.deckdtest.login1:/org/deckdtest/login1 "
        "org.deckdtest.login1.Manager.SetVolume 40 kitchen",
        bus_address,
    )
    await _settle(services, 1)
    assert services == [("SetVolume", 40, "kitchen")]


async def test_untypeable_arg_is_logged_not_sent(
    services, bus_address, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="deckd.actions"):
        await _press("org.deckdtest.login1.Manager.Suspend maybe", bus_address)
    await asyncio.sleep(0.1)
    assert services == []
    assert any("maybe" in r.getMessage() for r in caplog.records)


async def test_unowned_interface_names_the_explicit_form(
    services, bus_address, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="deckd.actions"):
        await _press("org.nobody.Thing.Do", bus_address)
    assert any("service:path" in r.getMessage() for r in caplog.records)


async def test_macro_step_resolves_and_types_the_same_way(services, bus_address) -> None:
    macro = Macro(
        steps=[MacroStep(type="dbus", value="org.deckdtest.login1.Manager.Suspend true")]
    )
    outcome = await execute_macro(macro, _ctx(bus_address))
    await _settle(services, 1)
    assert outcome.outcome == "ok"
    assert services == [("Suspend", True)]
