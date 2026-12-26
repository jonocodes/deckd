from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Callable, Sequence
from typing import Protocol

from .keymap import LAYOUT_KEYCODES, US_CHAR_KEYCODES, US_KEYMAP, Keymap

log = logging.getLogger("deckd.input")


class PermissionDenied(Exception):
    """The OS refused a synthetic input event for want of a permission.

    Lets the server tell the requesting client at once instead of the press
    vanishing into a log. ``issue_id`` matches the backend's
    :class:`~deckd.protocol.HealthIssue` for the same cause.
    """

    def __init__(self, issue_id: str, message: str) -> None:
        super().__init__(message)
        self.issue_id = issue_id
        self.message = message


class ScrollSink(Protocol):
    def emit_scroll(self, delta: int) -> None:
        """One ``REL_WHEEL_HI_RES`` delta (1/120 of a detent)."""

    def close(self) -> None:
        """Release any OS resources held by the sink."""


class KeySink(Protocol):
    def emit_key(self, keycodes: list[int]) -> None:
        """Press and release evdev keycodes as one combo."""

    def emit_pointer(self, dx: int, dy: int) -> None:
        """Relative pointer motion."""

    def emit_click(self, button: str, pressed: bool) -> None:
        """``button`` is ``"left"``, ``"right"`` or ``"middle"``."""

    def type_text(self, text: str) -> None:
        """Type ``text``, dropping (and logging) what :meth:`untypeable` reports."""

    def untypeable(self, text: str) -> str:
        """The characters of ``text`` that :meth:`type_text` would drop."""
        ...

    def close(self) -> None:
        """Release any OS resources held by the sink."""


MODIFIER_MAP: dict[str, int] = {
    "ctrl":  29,  # KEY_LEFTCTRL
    "shift": 42,  # KEY_LEFTSHIFT
    "alt":    56,  # KEY_LEFTALT
    "super": 125,  # KEY_LEFTMETA
    "meta":  125,  # KEY_LEFTMETA  (alias)
}

_NAMED_KEY_MAP: dict[str, int] = {
    "f1": 59, "f2": 60, "f3": 61, "f4": 62, "f5": 63, "f6": 64,
    "f7": 65, "f8": 66, "f9": 67, "f10": 68, "f11": 87, "f12": 88,
    "esc": 1, "escape": 1,
    "tab": 15,
    "enter": 28, "return": 28,
    "space": 57,
    "backspace": 14,
    "delete": 111, "del": 111,
    "insert": 110, "ins": 110,
    "home": 102,
    "end": 107,
    "pageup": 104, "pgup": 104,
    "pagedown": 109, "pgdn": 109,
    "up": 103,
    "down": 108,
    "left": 105,
    "right": 106,
    "minus": 12,
    "equal": 13,
    "leftbrace": 26,
    "rightbrace": 27,
    "semicolon": 39,
    "apostrophe": 40,
    "grave": 41,
    "backslash": 43,
    "comma": 51,
    "dot": 52,
    "slash": 53,
    "capslock": 58,
    "print": 99, "sysrq": 99,
    "scrolllock": 70,
    "pause": 119,
}

_SINGLE_KEY_MAP: dict[str, int] = {
    **{ch: kc for ch, kc in US_CHAR_KEYCODES.items() if ch != " "},
    **_NAMED_KEY_MAP,
}

ALL_REGISTERED_KEYCODES: list[int] = sorted(
    LAYOUT_KEYCODES | set(MODIFIER_MAP.values()) | set(_SINGLE_KEY_MAP.values())
)

_keymap_provider: Callable[[], Keymap] = lambda: US_KEYMAP


def use_keymap(provider: Callable[[], Keymap]) -> None:
    """Install the source of the desktop's current layout. Until then (and
    always on macOS, whose sink types characters itself) keys and text
    resolve through the US layout."""
    global _keymap_provider
    _keymap_provider = provider


def keymap_provider() -> Callable[[], Keymap]:
    return _keymap_provider


def primary_modifier() -> str:
    """Like GTK's ``<Primary>``: Cmd on macOS, Ctrl elsewhere, so one deck's
    ``primary+z`` undoes on both. Read at call time so tests can pin
    ``sys.platform``."""
    return "super" if sys.platform == "darwin" else "ctrl"


def key_names() -> dict[str, list[str]]:
    """For ``GET /keys``: one list for the editor and the parser, so they can't drift."""
    return {"modifiers": ["primary", *MODIFIER_MAP], "keys": list(_SINGLE_KEY_MAP)}


def _split_combo(key_string: str, keymap: Keymap | None = None) -> tuple[list[int], list[str]]:
    """Keycodes (main key last) and the tokens that matched nothing. A letter
    or symbol is the key that types it in the current layout, else its US
    position; digits and named keys are positional (ADR-0017)."""
    tokens = [t.strip().lower() for t in key_string.split("+")]
    *modifiers, main = tokens
    keycodes: list[int] = []
    unknown: list[str] = []
    for mod in modifiers:
        code = MODIFIER_MAP.get(primary_modifier() if mod == "primary" else mod)
        if code is None:
            unknown.append(mod)
        else:
            keycodes.append(code)
    if main == "primary":
        main = primary_modifier()
    combo = _main_key_combo(main, keymap or _keymap_provider())
    if combo is None:
        unknown.append(main)
    else:
        *held, key = combo
        keycodes.extend(kc for kc in held if kc not in keycodes)
        keycodes.append(key)
    return keycodes, unknown


def _main_key_combo(token: str, keymap: Keymap) -> list[int] | None:
    if token in MODIFIER_MAP:
        return [MODIFIER_MAP[token]]
    if len(token) == 1 and not token.isdigit():
        combo = keymap.combo_for(token)
        if combo is not None:
            return combo
        return US_KEYMAP.combo_for(token)
    code = _SINGLE_KEY_MAP.get(token)
    return [code] if code is not None else None


def unknown_key_tokens(key_string: str) -> list[str]:
    """A press drops these silently; the editor's "Try it" refuses them instead."""
    return _split_combo(key_string)[1]


def parse_key_combo(key_string: str, keymap: Keymap | None = None) -> list[int]:
    """``"ctrl+t"`` -> evdev keycodes, main key last. Unknown tokens are
    logged and dropped."""
    keycodes, unknown = _split_combo(key_string, keymap)
    for token in unknown:
        log.warning("[key parse] unknown key %r in %r", token, key_string)
    return keycodes


def text_to_combos(text: str, keymap: Keymap | None = None) -> list[list[int]]:
    keymap = keymap or _keymap_provider()
    combos: list[list[int]] = []
    for ch in text:
        combo = keymap.combo_for(ch)
        if combo is None:
            log.warning("[text parse] no key types %r in layout %s; dropping", ch, keymap.name)
        else:
            combos.append(combo)
    return combos


def untypeable(text: str, keymap: Keymap | None = None) -> str:
    keymap = keymap or _keymap_provider()
    return "".join(ch for ch in text if keymap.combo_for(ch) is None)


class KeymapTyping:
    """``type_text`` for a sink that injects keycodes: each character becomes
    the keys that type it in the current layout."""

    def emit_key(self, keycodes: list[int]) -> None:
        raise NotImplementedError

    def type_text(self, text: str) -> None:
        for combo in text_to_combos(text):
            self.emit_key(combo)

    def untypeable(self, text: str) -> str:
        return untypeable(text)


def name_from_keycode(keycode: int) -> str | None:
    """Name for an evdev keycode, preferring the single-character alias
    (``[`` over ``leftbrace``) because AppleScript's ``keystroke`` takes
    printable literals directly."""
    candidates = _NAMES_BY_KEYCODE.get(keycode)
    if not candidates:
        return None
    for name in candidates:
        if len(name) == 1:
            return name
    return candidates[0]


_NAMES_BY_KEYCODE: dict[int, list[str]] = {}
for _name, _kc in (
    *MODIFIER_MAP.items(),
    *_SINGLE_KEY_MAP.items(),
):
    _NAMES_BY_KEYCODE.setdefault(_kc, []).append(_name)


class LoggingScrollSink:
    def emit_scroll(self, delta: int) -> None:
        log.info("[scroll log] REL_WHEEL_HI_RES=%s", delta)

    def close(self) -> None:
        pass


class LoggingKeySink(KeymapTyping):
    def emit_key(self, keycodes: list[int]) -> None:
        log.info("[key log] keycodes=%s", keycodes)

    def emit_pointer(self, dx: int, dy: int) -> None:
        log.info("[pointer log] dx=%s dy=%s", dx, dy)

    def emit_click(self, button: str, pressed: bool) -> None:
        log.info("[click log] button=%s pressed=%s", button, pressed)

    def close(self) -> None:
        pass


class UinputSink(KeymapTyping):
    def __init__(self) -> None:
        try:
            # evdev is the Linux-only [uinput] extra; a macOS checkout
            # legitimately has no such module (MacKeySink is used instead),
            # so the missing import is expected there, not a type error.
            from evdev import UInput, ecodes  # pyright: ignore[reportMissingImports]
        except ImportError as exc:
            raise RuntimeError(
                "evdev is not installed; install deckd with the uinput extra"
            ) from exc

        class WriteOnlyUInput(UInput):
            def _find_device(self, fd: int) -> None:  # type: ignore[override]
                return None

        self._ecodes = ecodes
        self._mouse_buttons: dict[str, int] = {
            "left": ecodes.BTN_LEFT,
            "right": ecodes.BTN_RIGHT,
            "middle": ecodes.BTN_MIDDLE,
        }
        capabilities: dict[int, Sequence[int]] = {
            ecodes.EV_REL: [
                ecodes.REL_WHEEL,
                ecodes.REL_WHEEL_HI_RES,
                ecodes.REL_X,
                ecodes.REL_Y,
            ],
            ecodes.EV_KEY: (
                ALL_REGISTERED_KEYCODES + list(self._mouse_buttons.values())
            ),
        }
        self._device = WriteOnlyUInput(capabilities, name="deckd")
        self._wheel_remainder = 0
        log.info("created write-only uinput device at %s", self._device.devnode)

    def emit_scroll(self, delta: int) -> None:
        if delta == 0:
            return
        self._device.write(self._ecodes.EV_REL, self._ecodes.REL_WHEEL_HI_RES, delta)

        self._wheel_remainder += delta
        detents = int(self._wheel_remainder / 120)
        if detents:
            self._wheel_remainder -= detents * 120
            self._device.write(self._ecodes.EV_REL, self._ecodes.REL_WHEEL, detents)
        self._device.syn()
        log.debug("[scroll] REL_WHEEL_HI_RES=%s", delta)

    def emit_key(self, keycodes: list[int]) -> None:
        if not keycodes:
            return
        for kc in keycodes:
            self._device.write(self._ecodes.EV_KEY, kc, 1)
        self._device.syn()
        for kc in reversed(keycodes):
            self._device.write(self._ecodes.EV_KEY, kc, 0)
        self._device.syn()
        log.debug("[key] keycodes=%s", keycodes)

    def emit_pointer(self, dx: int, dy: int) -> None:
        if dx == 0 and dy == 0:
            return
        if dx:
            self._device.write(self._ecodes.EV_REL, self._ecodes.REL_X, dx)
        if dy:
            self._device.write(self._ecodes.EV_REL, self._ecodes.REL_Y, dy)
        self._device.syn()
        log.debug("[pointer] dx=%s dy=%s", dx, dy)

    def emit_click(self, button: str, pressed: bool) -> None:
        code = self._mouse_buttons.get(button)
        if code is None:
            log.warning("[click] unknown button %r", button)
            return
        self._device.write(self._ecodes.EV_KEY, code, 1 if pressed else 0)
        self._device.syn()
        log.debug("[click] button=%s pressed=%s", button, pressed)

    def close(self) -> None:
        self._device.close()


def make_scroll_sink() -> ScrollSink:
    try:
        return UinputSink()
    except Exception as exc:
        log.warning("uinput scroll unavailable; falling back to logging only: %s", exc)
        return LoggingScrollSink()


def make_key_sink() -> KeySink:
    try:
        return UinputSink()
    except Exception as exc:
        log.warning("uinput key unavailable; falling back to logging only: %s", exc)
        return LoggingKeySink()


class ScrollController:
    def __init__(
        self,
        sink: ScrollSink | None = None,
        *,
        momentum_friction: float = 0.90,
        momentum_cutoff: int = 20,
    ) -> None:
        self._sink = sink if sink is not None else make_scroll_sink()
        self._momentum_tasks: dict[str, asyncio.Task[None]] = {}
        self._momentum_friction = momentum_friction
        self._momentum_cutoff = momentum_cutoff
        self._closed = False

    def jog(self, widget_id: str, delta: int) -> None:
        if self._closed:
            return
        self._cancel_momentum(widget_id)
        self._sink.emit_scroll(delta)

    def jog_end(self, widget_id: str, velocity: int) -> None:
        if self._closed:
            return
        self._cancel_momentum(widget_id)
        if abs(velocity) < self._momentum_cutoff:
            return
        self._momentum_tasks[widget_id] = asyncio.create_task(
            self._run_momentum(widget_id, velocity)
        )

    async def _run_momentum(self, widget_id: str, velocity: int) -> None:
        frame_s = 1 / 60
        remainder = 0.0
        try:
            while abs(velocity) >= self._momentum_cutoff:
                await asyncio.sleep(frame_s)
                delta = velocity * frame_s + remainder
                whole = int(delta)
                remainder = delta - whole
                if whole:
                    self._sink.emit_scroll(whole)
                velocity = int(velocity * self._momentum_friction)
        finally:
            self._momentum_tasks.pop(widget_id, None)

    def _cancel_momentum(self, widget_id: str) -> None:
        task = self._momentum_tasks.pop(widget_id, None)
        if task is not None:
            task.cancel()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        tasks = list(self._momentum_tasks.values())
        self._momentum_tasks.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._sink.close()
