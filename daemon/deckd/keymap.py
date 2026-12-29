from __future__ import annotations

import asyncio
import configparser
import ctypes
import ctypes.util
import logging
import os
import re
import shutil
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from .tasks import run_pump

log = logging.getLogger("deckd.keymap")

SHIFT = 42  # KEY_LEFTSHIFT
LEVEL3 = 100  # KEY_RIGHTALT, AltGr on layouts that have a third level
# Missing from ANSI keyboards, so a character it shares with another key is
# typed on that one.
ISO_102ND = 86

# The main block, navigation, the ISO <> key, the JIS keys, Yen and Meta, but
# not KEY_POWER and friends: a uinput device advertising those gets watched
# by logind as a power button.
LAYOUT_KEYCODES: frozenset[int] = frozenset({*range(1, 113), 119, 124, 125})

US_CHAR_KEYCODES: dict[str, int] = {
    "a": 30, "b": 48, "c": 46, "d": 32, "e": 18, "f": 33, "g": 34, "h": 35,
    "i": 23, "j": 36, "k": 37, "l": 38, "m": 50, "n": 49, "o": 24, "p": 25,
    "q": 16, "r": 19, "s": 31, "t": 20, "u": 22, "v": 47, "w": 17, "x": 45,
    "y": 21, "z": 44,
    "0": 11, "1": 2, "2": 3, "3": 4, "4": 5, "5": 6, "6": 7, "7": 8,
    "8": 9, "9": 10,
    "-": 12, "=": 13, "[": 26, "]": 27, ";": 39, "'": 40, "`": 41,
    "\\": 43, ",": 51, ".": 52, "/": 53, " ": 57,
}

_US_SHIFTED: dict[str, str] = {
    "!": "1", "@": "2", "#": "3", "$": "4", "%": "5",
    "^": "6", "&": "7", "*": "8", "(": "9", ")": "0",
    "_": "-", "+": "=", "{": "[", "}": "]", ":": ";",
    '"': "'", "~": "`", "|": "\\", "<": ",", ">": ".", "?": "/",
}


@dataclass(frozen=True)
class Keymap:
    """Which evdev keys type each character under one keyboard layout."""

    name: str
    chars: Mapping[str, tuple[int, ...]] = field(repr=False)

    def combo_for(self, ch: str) -> list[int] | None:
        """Modifier keycodes then the main key, or ``None`` when the layout can't type ``ch``."""
        combo = self.chars.get(ch)
        return list(combo) if combo is not None else None


def _us_chars() -> dict[str, tuple[int, ...]]:
    chars: dict[str, tuple[int, ...]] = {ch: (kc,) for ch, kc in US_CHAR_KEYCODES.items()}
    for ch, kc in US_CHAR_KEYCODES.items():
        if ch.isalpha():
            chars[ch.upper()] = (SHIFT, kc)
    for ch, base in _US_SHIFTED.items():
        chars[ch] = (SHIFT, US_CHAR_KEYCODES[base])
    return chars


US_KEYMAP = Keymap("us", _us_chars())


@dataclass(frozen=True)
class LayoutSpec:
    layout: str
    variant: str = ""
    options: str = ""

    @classmethod
    def parse(cls, text: str) -> "LayoutSpec":
        """``de``, ``de(nodeadkeys)`` (XKB's own notation) or ``de+nodeadkeys`` (GNOME's)."""
        text = text.strip()
        if m := re.fullmatch(r"([^()+\s]+)\(([^()]*)\)", text):
            return cls(m[1], m[2])
        layout, _, variant = text.partition("+")
        return cls(layout, variant)

    @property
    def is_plain_us(self) -> bool:
        return self.layout == "us" and not self.variant

    def __str__(self) -> str:
        return f"{self.layout}({self.variant})" if self.variant else self.layout


class KeymapUnavailable(Exception):
    """libxkbcommon is missing or can't compile the layout."""


class _RuleNames(ctypes.Structure):
    _fields_ = [(n, ctypes.c_char_p) for n in ("rules", "model", "layout", "variant", "options")]


_KEY_DOWN = 1
_XK_SHIFT_L = 0xFFE1
_XK_ISO_LEVEL3_SHIFT = 0xFE03
_XK_KEYPAD = range(0xFF80, 0xFFBE)


def _load_libxkbcommon() -> ctypes.CDLL:
    candidates = [
        os.environ.get("DECKD_LIBXKBCOMMON"),
        ctypes.util.find_library("xkbcommon"),
        "libxkbcommon.so.0",
    ]
    errors: list[str] = []
    for name in filter(None, candidates):
        try:
            lib = ctypes.CDLL(name)
        except OSError as exc:
            errors.append(str(exc))
            continue
        _declare(lib)
        return lib
    raise KeymapUnavailable("libxkbcommon not found" + (f" ({errors[-1]})" if errors else ""))


def _declare(lib: ctypes.CDLL) -> None:
    vp, u32 = ctypes.c_void_p, ctypes.c_uint32
    signatures: dict[str, tuple[list, object]] = {
        "xkb_context_new": ([ctypes.c_int], vp),
        "xkb_context_unref": ([vp], None),
        "xkb_keymap_new_from_names": ([vp, ctypes.POINTER(_RuleNames), ctypes.c_int], vp),
        "xkb_keymap_unref": ([vp], None),
        "xkb_keymap_min_keycode": ([vp], u32),
        "xkb_keymap_max_keycode": ([vp], u32),
        "xkb_state_new": ([vp], vp),
        "xkb_state_unref": ([vp], None),
        "xkb_state_update_key": ([vp, u32, ctypes.c_int], ctypes.c_int),
        "xkb_state_key_get_one_sym": ([vp, u32], u32),
        "xkb_state_key_get_utf32": ([vp, u32], u32),
    }
    for name, (argtypes, restype) in signatures.items():
        fn = getattr(lib, name)
        fn.argtypes = argtypes
        fn.restype = restype


def compile_xkb(spec: LayoutSpec) -> Keymap:
    """Ask libxkbcommon what every key types with no modifier, Shift, AltGr
    and Shift+AltGr held, the same question the compositor answers for
    our injected keys."""
    lib = _load_libxkbcommon()
    ctx = lib.xkb_context_new(0)
    if not ctx:
        raise KeymapUnavailable("xkb_context_new failed")
    try:
        names = _RuleNames(
            b"evdev", b"pc105", spec.layout.encode(), spec.variant.encode(),
            spec.options.encode() or None,
        )
        keymap = lib.xkb_keymap_new_from_names(ctx, ctypes.byref(names), 0)
        if not keymap:
            raise KeymapUnavailable(f"libxkbcommon could not compile layout {spec}")
        try:
            return Keymap(str(spec), _chars_from_xkb(lib, keymap))
        finally:
            lib.xkb_keymap_unref(keymap)
    finally:
        lib.xkb_context_unref(ctx)


def _chars_from_xkb(lib: ctypes.CDLL, keymap: int) -> dict[str, tuple[int, ...]]:
    xkb_keycodes = [
        kc for kc in range(lib.xkb_keymap_min_keycode(keymap), lib.xkb_keymap_max_keycode(keymap) + 1)
        if kc - 8 in LAYOUT_KEYCODES
    ]
    plain_syms = _syms_with(lib, keymap, (), xkb_keycodes)
    shift = _evdev_for_sym(plain_syms, _XK_SHIFT_L, prefer=SHIFT)
    level3 = _evdev_for_sym(plain_syms, _XK_ISO_LEVEL3_SHIFT, prefer=LEVEL3)
    typing_keys = [kc for kc in xkb_keycodes if plain_syms[kc] not in _XK_KEYPAD]

    held_sets: list[tuple[int, ...]] = [()]
    if shift is not None:
        held_sets.append((shift,))
    if level3 is not None:
        held_sets.append((level3,))
        if shift is not None:
            held_sets.append((shift, level3))

    best: dict[str, tuple[tuple[bool, int, int], tuple[int, ...]]] = {}
    for held in held_sets:
        state = _state_holding(lib, keymap, held)
        try:
            for kc in typing_keys:
                code = lib.xkb_state_key_get_utf32(state, kc)
                ch = chr(code) if code else ""
                if not ch.isprintable() or not ch:
                    continue
                rank = (kc - 8 == ISO_102ND, len(held), kc)
                if ch not in best or rank < best[ch][0]:
                    best[ch] = (rank, (*held, kc - 8))
        finally:
            lib.xkb_state_unref(state)
    return {ch: combo for ch, (_, combo) in best.items()}


def _state_holding(lib: ctypes.CDLL, keymap: int, held: tuple[int, ...]) -> int:
    state = lib.xkb_state_new(keymap)
    if not state:
        raise KeymapUnavailable("xkb_state_new failed")
    for evdev in held:
        lib.xkb_state_update_key(state, evdev + 8, _KEY_DOWN)
    return state


def _syms_with(lib: ctypes.CDLL, keymap: int, held: tuple[int, ...], keycodes: list[int]) -> dict[int, int]:
    state = _state_holding(lib, keymap, held)
    try:
        return {kc: lib.xkb_state_key_get_one_sym(state, kc) for kc in keycodes}
    finally:
        lib.xkb_state_unref(state)


def _evdev_for_sym(syms: dict[int, int], keysym: int, *, prefer: int) -> int | None:
    matches = [kc - 8 for kc, sym in syms.items() if sym == keysym]
    if prefer in matches:
        return prefer
    return matches[0] if matches else None


Runner = Callable[[list[str]], "str | None"]


def run_command(argv: list[str]) -> str | None:
    """stdout, or ``None`` when the tool is missing or fails."""
    if shutil.which(argv[0]) is None:
        return None
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 else None


@dataclass(frozen=True)
class DetectedLayout:
    spec: LayoutSpec
    source: str


def detect_layout(
    env: Mapping[str, str], run: Runner = run_command, config_home: Path | None = None
) -> DetectedLayout | None:
    """The layout the desktop is typing with right now, as far as it says."""
    desktop = env.get("XDG_CURRENT_DESKTOP", "").upper()
    if "GNOME" in desktop and (spec := _gnome_layout(run)):
        return DetectedLayout(spec, "gnome")
    if "KDE" in desktop:
        home = config_home or Path(env.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        if spec := _kde_layout(home / "kxkbrc", run):
            return DetectedLayout(spec, "kde")
    if env.get("DISPLAY") and not env.get("WAYLAND_DISPLAY") and (spec := _setxkbmap_layout(run)):
        return DetectedLayout(spec, "setxkbmap")
    if spec := _localectl_layout(run):
        return DetectedLayout(spec, "localectl")
    return None


def _gnome_layout(run: Runner) -> LayoutSpec | None:
    """The active input source is the most recently used one that is still
    configured, as GNOME Shell picks it: ``mru-sources`` keeps entries for
    sources that have since been removed."""
    def get(key: str) -> str:
        return run(["gsettings", "get", "org.gnome.desktop.input-sources", key]) or ""

    mru = re.findall(r"\('([^']*)', '([^']*)'\)", get("mru-sources"))
    sources = re.findall(r"\('([^']*)', '([^']*)'\)", get("sources"))
    candidates = ([s for s in mru if s in sources] if sources else mru) or sources
    if not candidates:
        return None
    kind, name = candidates[0]
    if kind != "xkb":
        return None
    spec = LayoutSpec.parse(name)
    options = ",".join(re.findall(r"'([^']*)'", get("xkb-options")))
    return LayoutSpec(spec.layout, spec.variant, options)


def _kde_layout(kxkbrc: Path, run: Runner) -> LayoutSpec | None:
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str  # type: ignore[assignment]
    try:
        parser.read_string(kxkbrc.read_text())
    except (OSError, configparser.Error):
        return None
    section = parser["Layout"] if parser.has_section("Layout") else {}
    if section.get("Use", "true").lower() == "false":
        return None
    layouts = [s.strip() for s in section.get("LayoutList", "").split(",")]
    if not layouts or not layouts[0]:
        return None
    variants = [s.strip() for s in section.get("VariantList", "").split(",")]
    index = _kde_layout_index(run)
    if index >= len(layouts):
        index = 0
    variant = variants[index] if index < len(variants) else ""
    return LayoutSpec(layouts[index], variant, section.get("Options", ""))


def _kde_layout_index(run: Runner) -> int:
    out = run([
        "gdbus", "call", "--session", "--dest", "org.kde.keyboard",
        "--object-path", "/Layouts", "--method", "org.kde.KeyboardLayouts.getLayout",
    ])
    m = re.search(r"uint32 (\d+)", out or "")
    return int(m[1]) if m else 0


def _first(value: str) -> str:
    return value.split(",")[0].strip()


def _setxkbmap_layout(run: Runner) -> LayoutSpec | None:
    fields = dict(
        (k.strip(), v.strip())
        for k, _, v in (line.partition(":") for line in (run(["setxkbmap", "-query"]) or "").splitlines())
    )
    if not fields.get("layout"):
        return None
    return LayoutSpec(_first(fields["layout"]), _first(fields.get("variant", "")), fields.get("options", ""))


def _localectl_layout(run: Runner) -> LayoutSpec | None:
    fields = dict(
        (k.strip(), v.strip())
        for k, _, v in (line.partition(":") for line in (run(["localectl", "status"]) or "").splitlines())
    )
    if fields.get("X11 Layout", "n/a") == "n/a":
        return None
    return LayoutSpec(
        _first(fields["X11 Layout"]), _first(fields.get("X11 Variant", "")), fields.get("X11 Options", "")
    )


@dataclass(frozen=True)
class _Current:
    detected: DetectedLayout | None
    keymap: Keymap
    error: str | None = None


class LayoutKeymaps:
    """The keymap for the desktop's current layout. ``run`` re-detects every
    ``ttl_s`` so switching layouts takes effect without a restart; each
    layout is compiled once. Detection shells out and compiling takes a
    while, so both happen there, off the event loop, and a press only reads
    the last result (US until the first detection lands)."""

    def __init__(
        self,
        override: str | None = None,
        *,
        env: Mapping[str, str] | None = None,
        detect: Callable[[Mapping[str, str]], DetectedLayout | None] = detect_layout,
        compile: Callable[[LayoutSpec], Keymap] = compile_xkb,
        ttl_s: float = 2.0,
    ) -> None:
        self._override = DetectedLayout(LayoutSpec.parse(override), "override") if override else None
        self._env = env if env is not None else os.environ
        self._detect = detect
        self._compile = compile
        self._ttl_s = ttl_s
        self._current = _Current(None, US_KEYMAP)
        self._compiled: dict[LayoutSpec, Keymap] = {}
        self._errors: dict[LayoutSpec, str] = {}

    def __call__(self) -> Keymap:
        return self._current.keymap

    async def run(self) -> None:
        if self._override is not None:
            await asyncio.to_thread(self.refresh)
            return
        await run_pump("keyboard layout", lambda: asyncio.to_thread(self.refresh), self._ttl_s)

    def refresh(self) -> None:
        """Detect the layout and compile it if new. Blocking."""
        detected = self._override or self._detect(self._env)
        if detected is None or detected.spec.is_plain_us:
            self._current = _Current(detected, US_KEYMAP)
            return
        spec = detected.spec
        if spec not in self._compiled:
            try:
                self._compiled[spec] = self._compile(spec)
            except KeymapUnavailable as exc:
                self._errors[spec] = str(exc)
                log.warning("keyboard layout %s unavailable (%s); typing as if the layout were US", spec, exc)
                self._compiled[spec] = US_KEYMAP
        self._current = _Current(detected, self._compiled[spec], self._errors.get(spec))

    def describe(self) -> dict[str, str | None]:
        """For ``/diag``: what was detected, from where, and what typing uses."""
        current = self._current
        return {
            "detected": str(current.detected.spec) if current.detected else None,
            "source": current.detected.source if current.detected else None,
            "keymap": current.keymap.name,
            "error": current.error,
        }
