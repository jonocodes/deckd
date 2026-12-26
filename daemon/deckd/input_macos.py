"""macOS input sinks: keys via osascript, pointer and scroll via Quartz."""

from __future__ import annotations

import logging
import subprocess
from collections.abc import Sequence
from types import ModuleType

from . import macos_permissions as tcc
from .input import (
    MODIFIER_MAP,
    KeySink,
    PermissionDenied,
    ScrollSink,
    name_from_keycode,
    text_to_combos,
    untypeable,
)
from .platform_macos import _load_quartz

log = logging.getLogger("deckd.input_macos")


_MOD_CLAUSE: dict[str, str] = {
    "ctrl": "control",
    "shift": "shift",
    "alt": "option",
    "super": "command",
    "meta": "command",
}

# macOS virtual key codes for ``key code``. Other printable keys go as
# ``keystroke "x"``, which is layout-correct; the brackets go by key code
# so they always hit the same physical key.
_MAC_KEY_CODE: dict[str, int] = {
    "esc": 53, "escape": 53,
    "tab": 48,
    "enter": 36, "return": 36,
    "space": 49,
    "backspace": 51,
    "delete": 117, "del": 117,
    "home": 115,
    "end": 119,
    "pageup": 116, "pgup": 116,
    "pagedown": 121, "pgdn": 121,
    "up": 126,
    "down": 125,
    "left": 123,
    "right": 124,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97,
    "f7": 98, "f8": 100, "f9": 101, "f10": 109, "f11": 103, "f12": 111,
    "capslock": 57,
    "[": 33,
    "]": 30,
}


def _build_keystroke_script(keycodes: Sequence[int]) -> str | None:
    """``None`` when the combo can't be expressed in AppleScript."""
    if not keycodes:
        return None

    mods: list[str] = []
    main_name: str | None = None
    for kc in keycodes:
        name = name_from_keycode(kc)
        if name is None:
            log.warning("[mac key] unknown evdev keycode %s", kc)
            return None
        if name in MODIFIER_MAP:
            clause = _MOD_CLAUSE.get(name)
            if clause is None:
                return None
            mods.append(clause)
        else:
            main_name = name

    if main_name is None:
        log.warning("[mac key] no main key in combo %s", keycodes)
        return None

    mod_clause = ""
    if mods:
        mod_clause = " using {" + ", ".join(f"{m} down" for m in mods) + "}"

    if len(main_name) == 1 and main_name.isprintable() and main_name not in _MAC_KEY_CODE:
        return f'tell application "System Events" to keystroke "{main_name}"{mod_clause}'

    mac_code = _MAC_KEY_CODE.get(main_name)
    if mac_code is None:
        log.warning("[mac key] no macOS mapping for key %r", main_name)
        return None
    return f'tell application "System Events" to key code {mac_code}{mod_clause}'


class MacKeySink(KeySink):
    """Keys via osascript; pointer, click and drag via Quartz CGEvents,
    which (unlike cliclick) can hold a button down across moves for the
    trackpad's tap-and-a-half drag."""

    def __init__(self, *, ledger: tcc.PermissionLedger | None = None) -> None:
        self._ledger = ledger if ledger is not None else tcc.PERMISSIONS
        self._Q, self._has_quartz = _load_quartz()
        if not self._has_quartz:
            log.warning(
                "[mac key] PyObjC Quartz not available; "
                "trackpad pointer / clicks will log only "
                "(install the macos extra: just setup-macos)"
            )
        else:
            tcc._log_input_monitoring_hint("[mac key]")
        self._dragging_left = False
        self._check_system_events()
        self._check_ax_trust()

    def _check_system_events(self) -> None:
        """Probe both System Events grants at startup, so the warning and
        the client's banner come before the first press, not after it.
        macOS 14+ may deny keystrokes even for an app listed as granted
        (a re-add often fixes it)."""
        returncode, stderr = tcc._probe_keystroke()
        issue = self._ledger.observe(returncode, stderr, keystroke=True)
        if returncode == 0:
            return
        reason = stderr.strip() or f"exit code {returncode}"
        grant = "Automation > System Events" if issue == tcc.AUTOMATION_MISSING else "Accessibility"
        log.warning(
            "[mac key] osascript keystroke probe failed: %s\n"
            "  Grant %s to %s in System Settings > Privacy & Security.\n"
            "  If already listed, remove it, re-add it, then restart the app.",
            reason,
            grant,
            tcc._responsible_app_name(),
        )

    @staticmethod
    def _check_ax_trust() -> None:
        """Without Accessibility, keys and focus can still work while every
        Quartz event is dropped with no error, so say so at startup."""
        if tcc._ax_trusted() is not False:
            return
        log.warning(
            "[mac key] Accessibility is not granted to %s — Quartz pointer / "
            "click / drag / scroll events will be silently dropped and "
            "raise_window will fail (kAXErrorAPIDisabled).\n"
            "  Grant it in System Settings > Privacy & Security > "
            "Accessibility, then restart that app.",
            tcc._responsible_app_name(),
        )

    def emit_key(self, keycodes: list[int]) -> None:
        script = _build_keystroke_script(keycodes)
        if script is None:
            return
        proc = subprocess.Popen(
            ["osascript", "-e", script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        _, err = proc.communicate()
        err = err or ""
        issue = self._ledger.observe(proc.returncode or 0, err, keystroke=True)
        if issue is not None:
            # Raise so the client gets a toast instead of the press vanishing.
            log.warning("[mac key] osascript refused (%s): %s", issue, err.strip())
            raise PermissionDenied(issue, tcc._blocked_message(issue))
        if err:
            log.warning("[mac key] osascript stderr: %s", err.strip())
        else:
            log.debug("[mac key] %s", script)

    def type_text(self, text: str) -> None:
        """Each character is posted as the Unicode string it is, so the
        Mac's own layout never gets a say and accents and emoji type too."""
        Q = self._Q
        if not self._has_quartz or Q is None:
            for combo in text_to_combos(text):
                self.emit_key(combo)
            return
        if tcc._ax_trusted() is False:
            raise PermissionDenied(
                tcc.ACCESSIBILITY_MISSING, tcc._blocked_message(tcc.ACCESSIBILITY_MISSING)
            )
        for ch in text:
            if not ch.isprintable():
                log.warning("[mac text] dropping unprintable %r", ch)
                continue
            utf16_units = len(ch.encode("utf-16-le")) // 2
            for down in (True, False):
                event = Q.CGEventCreateKeyboardEvent(None, 0, down)
                # Clear the modifiers a real keyboard is holding, or Cmd
                # turns the character into a shortcut.
                Q.CGEventSetFlags(event, 0)
                Q.CGEventKeyboardSetUnicodeString(event, utf16_units, ch)
                Q.CGEventPost(Q.kCGHIDEventTap, event)
        log.debug("[mac text] %d chars", len(text))

    def untypeable(self, text: str) -> str:
        if not self._has_quartz:
            return untypeable(text)
        return "".join(ch for ch in text if not ch.isprintable())

    def emit_pointer(self, dx: int, dy: int) -> None:
        if not self._has_quartz:
            log.info("[mac pointer log] dx=%s dy=%s (no Quartz)", dx, dy)
            return
        if dx == 0 and dy == 0:
            return
        Q = self._Q
        if Q is None:
            return
        # Moves during a held left button must be ``LeftMouseDragged`` or
        # selections and windows don't drag.
        event_type = Q.kCGEventLeftMouseDragged if self._dragging_left else Q.kCGEventMouseMoved
        # Post at an absolute ``current + delta``: Quartz reads a (0, 0)
        # position as "warp to the corner" and ignores the delta fields.
        # Quartz's Y grows downward, like the wire's dy.
        current = _cursor_pos(Q)
        new_pos = Q.CGPoint(current.x + dx, current.y + dy)
        event = Q.CGEventCreateMouseEvent(
            None, event_type, new_pos, Q.kCGMouseButtonLeft
        )
        Q.CGEventPost(Q.kCGHIDEventTap, event)
        log.debug("[mac pointer] dx=%s dy=%s -> (%.1f, %.1f)", dx, dy, new_pos.x, new_pos.y)

    def emit_click(self, button: str, pressed: bool) -> None:
        if not self._has_quartz:
            log.info("[mac click log] button=%s pressed=%s (no Quartz)", button, pressed)
            return
        Q = self._Q
        if Q is None:
            return
        if button == "left":
            down_type, up_type = Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp
            button_code = Q.kCGMouseButtonLeft
        elif button == "right":
            down_type, up_type = Q.kCGEventRightMouseDown, Q.kCGEventRightMouseUp
            button_code = Q.kCGMouseButtonRight
        else:
            log.warning("[mac click] unknown button %r", button)
            return
        event_type = down_type if pressed else up_type
        # The current position, not (0, 0), which would warp the cursor.
        current = _cursor_pos(Q)
        event = Q.CGEventCreateMouseEvent(None, event_type, current, button_code)
        Q.CGEventPost(Q.kCGHIDEventTap, event)
        if button == "left":
            self._dragging_left = pressed
        log.debug("[mac click] button=%s pressed=%s", button, pressed)

    def close(self) -> None:
        pass


def _cursor_pos(Q: ModuleType):
    return Q.CGEventGetLocation(Q.CGEventCreate(None))


class MacScrollSink(ScrollSink):
    """Wheel events via Quartz (AppleScript can't scroll). The wire's
    hi-res deltas (1/120 detent) accumulate into one line event per detent."""

    DETENT = 120

    def __init__(self) -> None:
        self._Quartz, self._available = _load_quartz()
        if self._available:
            log.info("[mac scroll] Quartz loaded; wheel events will be injected")
            tcc._log_input_monitoring_hint("[mac scroll]")
        else:
            log.warning(
                "[mac scroll] PyObjC Quartz not available; "
                "jogstrip will log only "
                "(install the macos extra: just setup-macos)"
            )
        self._wheel_remainder = 0

    def emit_scroll(self, delta: int) -> None:
        if delta == 0:
            return
        if not self._available:
            log.info("[mac scroll log] delta=%s (no Quartz)", delta)
            return
        self._wheel_remainder += delta
        # Truncate toward zero, not floor: ``-4 // 120`` is ``-1``, which
        # fires a detent on the first downward tick and skews the remainder.
        detents = int(self._wheel_remainder / self.DETENT)
        if detents == 0:
            return
        self._wheel_remainder -= int(detents) * self.DETENT
        Q = self._Quartz
        if Q is None:
            return
        event = Q.CGEventCreateScrollWheelEvent(
            None,
            Q.kCGScrollEventUnitLine,
            1,  # one wheel axis (vertical)
            int(detents),
        )
        Q.CGEventPost(Q.kCGHIDEventTap, event)
        log.debug("[mac scroll] line events=%s (delta=%s)", int(detents), delta)

    def close(self) -> None:
        pass
