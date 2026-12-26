from __future__ import annotations

import asyncio
import logging
import os
import shutil
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Literal

from .decks import Action, Macro, MacroStep, Widget

if TYPE_CHECKING:
    from dbus_fast import BusType as BusTypeT
    from dbus_fast.aio import MessageBus

    from .input import KeySink

log = logging.getLogger("deckd.actions")


class ActionFailed(Exception):
    """An action that could not do its job. A press logs it and carries on; a
    macro step fails on it, so the macro can stop."""


@dataclass
class ActionContext:
    current_app: str
    key_sink: "KeySink | None" = None
    dbus_bus_factory: "Callable[[BusTypeT], MessageBus] | None" = None
    focus_backend: Any = None


@dataclass(frozen=True)
class ActionKind:
    """One kind of action. ``name`` is its YAML key and the primitive recorded
    when it runs. ``run`` gets the key's value, the whole action for any
    options, and raises :class:`ActionFailed` when it couldn't run."""

    name: str
    run: Callable[[Any, Action, ActionContext], Awaitable[None]]
    command_text: Callable[[Any, Action], str | None] = lambda value, _action: value
    field: str | None = None

    def value(self, action: Action) -> Any:
        return getattr(action, self.field or self.name)


# Order is precedence: an action that sets several keys runs the first.
ACTION_KINDS: dict[str, ActionKind] = {
    kind.name: kind
    for kind in (
        ActionKind("shell", lambda command, _a, _ctx: _run_shell(command)),
        ActionKind(
            "terminal",
            lambda target, _a, _ctx: run_terminal(target),
            command_text=lambda _value, _a: None,
        ),
        ActionKind("key", lambda combo, _a, ctx: _dispatch_key(combo, ctx)),
        ActionKind("dbus", lambda call, _a, ctx: _dispatch_dbus(call, ctx)),
        ActionKind("applescript", lambda script, _a, _ctx: _dispatch_applescript(script)),
        ActionKind(
            "raise", lambda identity, _a, ctx: _dispatch_raise(identity, ctx), field="raise_"
        ),
        ActionKind("url", lambda url, _a, _ctx: _dispatch_url(url)),
        ActionKind(
            "text",
            lambda text, action, ctx: _dispatch_text(text, action, ctx),
            command_text=lambda text, action: f"[{action.text_mode or 'simulate'}] {text[:40]}",
        ),
    )
}

# A step has only a value, so a kind run from a macro sees default options.
_STEP_OPTIONS = Action()


def action_kind(action: Action | None) -> ActionKind | None:
    if action is None:
        return None
    return next((k for k in ACTION_KINDS.values() if k.value(action) is not None), None)


def action_label(action: Action | None, macro: Macro | None = None) -> tuple[str, str | None]:
    """``(primitive, command_text)`` recorded for a press of this action or macro."""
    if macro is not None:
        return "macro", f"{len(macro.steps)} steps"
    kind = action_kind(action)
    if action is None or kind is None:
        return "press", None
    return kind.name, kind.command_text(kind.value(action), action)


async def execute(
    widget: Widget,
    ctx: ActionContext,
) -> MacroOutcome | None:
    if widget.macro is not None:
        return await execute_macro(widget.macro, ctx)
    action = widget.action
    if action is None:
        log.debug("widget %s has no action; ignoring", widget.id)
        return None
    kind = action_kind(action)
    if kind is None:
        log.warning("widget %s action has no recognised primitive: %s", widget.id, action)
        return None
    try:
        await kind.run(kind.value(action), action, ctx)
    except ActionFailed as exc:
        log.warning("[%s] %s (widget=%s)", kind.name, exc, widget.id)
    return None


TERMINAL_CANDIDATES = ("foot", "kitty", "gnome-terminal", "konsole", "alacritty")


def _resolve_terminal() -> str | None:
    env = os.environ.get("TERMINAL")
    if env and shutil.which(env):
        return env
    for cand in TERMINAL_CANDIDATES:
        if shutil.which(cand):
            return cand
    return None


async def run_terminal(target: bool = True) -> None:
    """Only ``terminal: true`` is meaningful; a specific program is a ``shell:`` action."""
    if target is not True:
        return
    cmd = _resolve_terminal()
    if cmd is None:
        raise ActionFailed("no terminal emulator found; set $TERMINAL")
    await _run_shell(cmd)


async def _dispatch_raise(identity: str, ctx: ActionContext) -> None:
    backend = ctx.focus_backend
    if backend is None or "raise_app" not in backend.capabilities():
        raise ActionFailed(f"this focus backend can't raise apps (identity={identity!r})")
    try:
        raised = await backend.raise_app(identity)
    except Exception as exc:
        raise ActionFailed(f"raising {identity!r} failed: {exc}") from exc
    if not raised:
        raise ActionFailed(f"no running window matched {identity!r}")


async def _run_shell(command: str) -> None:
    """Fire-and-forget so a press returns at once; its own session lets the child
    outlive the daemon. The exit status is never seen."""
    log.info("[shell] %s", command)
    try:
        await asyncio.create_subprocess_shell(
            command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        raise ActionFailed(f"failed to start {command!r}: {exc}") from exc


async def _dispatch_key(key_string: str, ctx: ActionContext) -> None:
    from .input import parse_key_combo

    keycodes = parse_key_combo(key_string)
    if not keycodes:
        raise ActionFailed(f"{key_string!r} parsed to an empty keycode list")

    sink = ctx.key_sink
    if sink is not None:
        sink.emit_key(keycodes)
        log.info("[key] keycodes=%s", keycodes)
    else:
        log.info("[key log] keycodes=%s (no sink wired)", keycodes)


SYSTEM_BUS_INTERFACE_PREFIXES = (
    "org.freedesktop.login1.",
    "org.freedesktop.systemd1.",
    "org.freedesktop.timedate1.",
    "org.freedesktop.locale1.",
    "org.freedesktop.machine1.",
    "org.freedesktop.hostname1.",
    "org.freedesktop.import1.",
    "org.freedesktop.portable1.",
    "org.freedesktop.resolve1.",
)


@dataclass(frozen=True)
class ParsedDbusCall:
    destination: str
    path: str
    interface: str
    method: str
    args: list[str]
    bus_type: "BusTypeT"


def _infer_bus_type(interface: str) -> "BusTypeT":
    from dbus_fast import BusType

    if any(interface.startswith(p) for p in SYSTEM_BUS_INTERFACE_PREFIXES):
        return BusType.SYSTEM
    return BusType.SESSION


def _parse_dbus_action(value: str) -> ParsedDbusCall:
    """``"service:path org.Interface.Method args…"`` or ``"org.Interface.Method args…"``.

    Without ``service:path`` the destination is left empty for
    :func:`_call_dbus` to find on the bus.
    """
    tokens = value.split()
    if not tokens:
        raise ValueError("dbus action value is empty")

    destination = path = ""
    if ":" in tokens[0]:
        # Split on ":/" so a unique name like ":1.42:/org/x" keeps its colon.
        destination, sep, rest = tokens[0].partition(":/")
        if not destination or not sep:
            raise ValueError(f"dbus action {value!r}: prefix must be 'service:/path'")
        path = "/" + rest
        tokens = tokens[1:]
    if not tokens:
        raise ValueError(f"dbus action {value!r} has no method tokens")

    method_token, args = tokens[0], tokens[1:]
    interface, _, method = method_token.rpartition(".")
    if "." not in interface or not method:
        raise ValueError(
            f"dbus action {value!r}: method token {method_token!r} is not a "
            f"fully-qualified 'org.Interface.Method'"
        )

    return ParsedDbusCall(
        destination=destination,
        path=path,
        interface=interface,
        method=method,
        args=args,
        bus_type=_infer_bus_type(interface),
    )


async def _owner_of(bus: Any, interface: str) -> str:
    """The longest dotted prefix of ``interface`` that is a name on the bus.

    No fixed rule works: logind's bus name is its interface minus
    ``.Manager``, Notifications' is the whole interface.
    """
    from dbus_fast import Message, MessageType

    names: set[str] = set()
    for member in ("ListNames", "ListActivatableNames"):
        reply = await bus.call(
            Message(
                destination="org.freedesktop.DBus",
                path="/org/freedesktop/DBus",
                interface="org.freedesktop.DBus",
                member=member,
            )
        )
        if reply is not None and reply.message_type == MessageType.METHOD_RETURN:
            names.update(reply.body[0])
    parts = interface.split(".")
    for n in range(len(parts), 1, -1):
        candidate = ".".join(parts[:n])
        if candidate in names:
            return candidate
    raise ValueError(
        f"no bus name owns a prefix of {interface}; "
        f"write it as 'service:path {interface}.Method'"
    )


_DBUS_INT_TYPES = frozenset("ynqiuxt")


def _coerce_dbus_arg(signature: str, raw: str) -> Any:
    if signature == "b":
        low = raw.lower()
        if low in ("true", "1", "yes"):
            return True
        if low in ("false", "0", "no"):
            return False
    elif signature in _DBUS_INT_TYPES:
        try:
            return int(raw, 0)
        except ValueError:
            pass
    elif signature == "d":
        try:
            return float(raw)
        except ValueError:
            pass
    elif signature in ("s", "o", "g"):
        return raw
    else:
        raise ValueError(f"argument {raw!r}: D-Bus type {signature!r} can't be written in a deck")
    raise ValueError(f"argument {raw!r} is not a valid D-Bus {signature!r}")


async def _typed_args(
    bus: Any, destination: str, path: str, parsed: ParsedDbusCall
) -> tuple[str, list[Any]]:
    """dbus-fast marshals by signature and silently drops a body without one,
    so the method's signature is read from introspection."""
    if not parsed.args:
        return "", []
    in_args: list[str] | None = None
    try:
        node = await bus.introspect(destination, path)
    except Exception as exc:
        log.debug("[dbus] introspecting %s%s failed: %s", destination, path, exc)
        node = None
    if node is not None:
        for iface in node.interfaces:
            if iface.name != parsed.interface:
                continue
            for m in iface.methods:
                if m.name == parsed.method:
                    in_args = [a.signature for a in m.in_args]
    if in_args is None:
        # Without introspection, strings are the only guess that can't misread a value.
        in_args = ["s"] * len(parsed.args)
    if len(in_args) != len(parsed.args):
        raise ValueError(
            f"{parsed.interface}.{parsed.method} takes {len(in_args)} args "
            f"({''.join(in_args)}), got {len(parsed.args)}"
        )
    body = [_coerce_dbus_arg(sig, raw) for sig, raw in zip(in_args, parsed.args)]
    return "".join(in_args), body


async def _call_dbus(bus: Any, parsed: ParsedDbusCall) -> tuple[str, str, Any]:
    """Returns ``(destination, path, reply)``."""
    from dbus_fast import Message

    destination, path = parsed.destination, parsed.path
    if not destination:
        destination = await _owner_of(bus, parsed.interface)
        path = "/" + destination.replace(".", "/")
    signature, body = await _typed_args(bus, destination, path, parsed)
    reply = await bus.call(
        Message(
            destination=destination,
            path=path,
            interface=parsed.interface,
            member=parsed.method,
            signature=signature,
            body=body,
        )
    )
    return destination, path, reply


async def _dispatch_dbus(value: str, ctx: ActionContext) -> None:
    factory = ctx.dbus_bus_factory
    if factory is None:
        raise ActionFailed("no D-Bus bus factory wired")
    try:
        parsed = _parse_dbus_action(value)
    except ValueError as exc:
        raise ActionFailed(str(exc)) from exc
    except ImportError as exc:
        # ``dbus-fast`` is an optional extra; without it a stray ``dbus:`` button just logs.
        raise ActionFailed(f"dbus-fast not installed: {exc}") from exc

    bus = None
    try:
        bus = factory(parsed.bus_type)
        await bus.connect()
        destination, path, reply = await _call_dbus(bus, parsed)
        from dbus_fast import MessageType

        if reply is not None and reply.message_type == MessageType.ERROR:
            raise ActionFailed(
                f"{parsed.interface}.{parsed.method} on {destination} returned error: {reply.body}"
            )
        log.info(
            "[dbus] %s.%s on %s@%s args=%s",
            parsed.interface,
            parsed.method,
            destination,
            path,
            parsed.args,
        )
    except ActionFailed:
        raise
    except Exception as exc:
        raise ActionFailed(f"{parsed.interface}.{parsed.method} failed: {exc}") from exc
    finally:
        if bus is not None:
            try:
                bus.disconnect()
            except Exception as exc:
                log.debug("[dbus] disconnect error: %s", exc)


async def _dispatch_applescript(script: str) -> None:
    """Off macOS it fails rather than refusing the deck, so a shared deck still
    loads on Linux. ``PermissionDenied`` propagates so the server can toast the presser."""
    if sys.platform != "darwin":
        raise ActionFailed("only runs on macOS")
    from .applescript import AppleScriptFailed, run_applescript

    try:
        await run_applescript(script)
    except AppleScriptFailed as exc:
        raise ActionFailed(str(exc)) from exc


_URL_OPENERS_LINUX: list[tuple[str, ...]] = [
    ("xdg-open",),
    ("gio", "open"),
]
_URL_OPENERS_MACOS: list[tuple[str, ...]] = [
    ("open",),
]


def _resolve_url_opener() -> tuple[str, ...] | None:
    import sys

    candidates = _URL_OPENERS_MACOS if sys.platform == "darwin" else _URL_OPENERS_LINUX
    for cmd in candidates:
        if shutil.which(cmd[0]):
            return cmd
    return None


async def _dispatch_url(url: str) -> None:
    cmd = _resolve_url_opener()
    if cmd is None:
        log.warning("[url] no URL opener found; install xdg-utils or libglib2-bin")
        return
    log.info("[url] %s %s", cmd[0], url)
    try:
        await asyncio.create_subprocess_exec(
            *cmd, url,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        log.error("[url] failed to start %r %r: %s", cmd, url, exc)


def _clipboard_read_args(tool: str) -> list[str]:
    import sys

    if sys.platform == "darwin":
        return [tool]
    if "xclip" in tool:
        return [tool, "-o", "-selection", "clipboard"]
    if "xsel" in tool:
        return [tool, "-b"]
    return [tool]


def _clipboard_write_args(tool: str) -> list[str]:
    import sys

    if sys.platform == "darwin":
        return [tool]
    if "xclip" in tool:
        return [tool, "-selection", "clipboard"]
    if "xsel" in tool:
        return [tool, "-b"]
    return [tool]


def _detect_clipboard_tools() -> tuple[str | None, str | None]:
    import sys

    if sys.platform == "darwin":
        return ("pbcopy", "pbpaste")
    copy_tool = shutil.which("wl-copy")
    paste_tool = None
    if copy_tool is not None:
        paste_tool = shutil.which("wl-paste")
    else:
        copy_tool = shutil.which("xclip")
        paste_tool = shutil.which("xclip")
        if copy_tool is None:
            copy_tool = shutil.which("xsel")
            paste_tool = shutil.which("xsel")
    return (copy_tool, paste_tool)


def _text_needs_paste_fallback(text: str, forced_mode: str | None) -> bool:
    if forced_mode == "simulate":
        return False
    if forced_mode == "paste":
        return True
    from .input import text_to_combos

    expected = len(text)
    combos = text_to_combos(text)
    if len(combos) < expected:
        return True
    return False


async def _dispatch_text(text: str, action: Action, ctx: ActionContext) -> None:
    mode = action.text_mode or "simulate"
    needs_fallback = _text_needs_paste_fallback(text, action.text_mode)
    if needs_fallback and mode == "simulate":
        log.warning("[text] string contains characters not mappable to keycodes; "
                     "falling back to paste mode")
        mode = "paste"

    if mode == "simulate":
        await _text_simulate(text, ctx)
    else:
        await _text_paste(text, ctx, action.restore_clipboard, action.restore_clipboard_delay_ms)


async def _text_simulate(text: str, ctx: ActionContext) -> None:
    from .input import text_to_combos

    combos = text_to_combos(text)
    sink = ctx.key_sink
    if sink is None:
        log.info("[text log] text=%r (no sink wired)", text)
        return
    for combo in combos:
        sink.emit_key(combo)
    log.info("[text simulate] %d chars", len(combos))


async def _text_paste(text: str, ctx: ActionContext, restore_clipboard: bool,
                       restore_delay_ms: int = 1000) -> None:
    copy_tool, paste_tool = _detect_clipboard_tools()
    if copy_tool is None:
        log.warning("[text paste] no clipboard tool found; falling back to simulate")
        await _text_simulate(text, ctx)
        return

    previous: str | None = None
    if restore_clipboard and paste_tool is not None:
        try:
            proc = await asyncio.create_subprocess_exec(
                *_clipboard_read_args(paste_tool),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            if proc.stdout is not None:
                stdout, _ = await proc.communicate()
                previous = stdout.decode("utf-8", errors="replace")
        except Exception as exc:
            log.warning("[text paste] failed to read clipboard: %s", exc)

    try:
        proc = await asyncio.create_subprocess_exec(
            *_clipboard_write_args(copy_tool),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        if proc.stdin is not None:
            proc.stdin.write(text.encode("utf-8"))
            await proc.stdin.drain()
            proc.stdin.close()
            await proc.wait()
    except Exception as exc:
        log.warning("[text paste] failed to write clipboard: %s", exc)
        return

    from .input import PermissionDenied

    sink = ctx.key_sink
    if sink is not None:
        from .input import parse_key_combo

        # Cmd+V on macOS, Ctrl+V elsewhere.
        paste = parse_key_combo("primary+v")
        try:
            sink.emit_key(paste)
        except PermissionDenied:
            # Nothing was pasted, so restore the clipboard now, without the delay.
            await _restore_clipboard(previous, copy_tool, restore_clipboard, paste_tool, 0)
            raise
        log.info("[text paste] pasted %d chars via primary+v", len(text))
    else:
        log.info("[text paste log] text=%r (no sink wired)", text)

    await _restore_clipboard(previous, copy_tool, restore_clipboard, paste_tool, restore_delay_ms)


async def _restore_clipboard(
    previous: str | None,
    copy_tool: str,
    restore_clipboard: bool,
    paste_tool: str | None,
    delay_ms: int,
) -> None:
    if restore_clipboard and previous is not None and paste_tool is not None:
        if delay_ms:
            await asyncio.sleep(delay_ms / 1000.0)
        try:
            proc = await asyncio.create_subprocess_exec(
                *_clipboard_write_args(copy_tool),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                start_new_session=True,
            )
            if proc.stdin is not None:
                proc.stdin.write(previous.encode("utf-8"))
                await proc.stdin.drain()
                proc.stdin.close()
                await proc.wait()
        except Exception as exc:
            log.warning("[text paste] failed to restore clipboard: %s", exc)


@dataclass(frozen=True)
class MacroOutcome:
    outcome: Literal["ok", "failed-at-step"]
    failed_step: int | None = None
    error: str | None = None


async def execute_macro(macro: Macro, ctx: ActionContext) -> MacroOutcome:
    from .input import PermissionDenied

    steps = macro.steps
    for i, step in enumerate(steps):
        try:
            await _run_step(step, ctx)
        except PermissionDenied:
            # Every later key step would be refused too, even with
            # ``continue_on_error``, so stop and let the server toast it.
            raise
        except Exception as exc:
            err = str(exc) if isinstance(exc, ActionFailed) else f"{type(exc).__name__}: {exc}"
            log.warning("macro step %d failed: %s", i, err)
            if macro.continue_on_error:
                continue
            return MacroOutcome("failed-at-step", i, err)
    return MacroOutcome("ok")


async def _run_step(step: MacroStep, ctx: ActionContext) -> None:
    """A step is an action kind run with its value, or a ``delay``, which only
    makes sense between steps."""
    if step.type == "delay":
        await _delay(step.value)
        return
    kind = ACTION_KINDS.get(step.type)
    if kind is None:
        raise ValueError(f"unknown macro step type: {step.type!r}")
    await kind.run(step.value, _STEP_OPTIONS, ctx)


async def _delay(value: str) -> None:
    try:
        ms = int(value)
    except ValueError:
        raise ActionFailed(
            f"invalid delay value: {value!r}, expected milliseconds as integer"
        ) from None
    if ms < 0:
        raise ActionFailed(f"delay must be non-negative, got {ms}")
    await asyncio.sleep(ms / 1000)
