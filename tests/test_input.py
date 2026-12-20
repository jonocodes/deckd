"""Tests for ``deckd.input`` helpers.

Focused on ``name_from_keycode`` -- the reverse lookup the macOS sink
uses to translate the wire's keycode list back to names for AppleScript.
A regression in this table (e.g. ``leftbrace`` winning over ``[``)
silently breaks ``super+[`` / ``super+]`` shortcuts, so we pin the
canonical form here.
"""
from __future__ import annotations

import logging

import pytest

from deckd.input import (
    LoggingKeySink,
    LoggingScrollSink,
    name_from_keycode,
    parse_key_combo,
    text_to_combos,
    uinput_health_issue,
)


# ---------------------------------------------------------------------------
# Single-char aliases win over the longer evdev names
# ---------------------------------------------------------------------------


def test_name_from_keycode_prefers_single_char_alias() -> None:
    """``[`` and ``]`` / ``-`` / ``=`` map to the same code as their
    long evdev names; the single-char form must win so the macOS sink
    can emit ``keystroke "["`` instead of failing the HID-code lookup.
    """
    assert name_from_keycode(26) == "["
    assert name_from_keycode(27) == "]"
    assert name_from_keycode(12) == "-"
    assert name_from_keycode(13) == "="


def test_name_from_keycode_returns_long_name_when_no_single_char() -> None:
    """For keys without a single-char alias (arrows, function keys, etc.),
    the long evdev name is what callers get."""
    assert name_from_keycode(103) == "up"
    assert name_from_keycode(108) == "down"
    assert name_from_keycode(105) == "left"
    assert name_from_keycode(106) == "right"
    assert name_from_keycode(59) == "f1"
    assert name_from_keycode(88) == "f12"


def test_name_from_keycode_handles_modifiers() -> None:
    """Modifiers are also reverse-lookupable -- the macOS sink translates
    them to AppleScript ``command down`` / ``control down`` / etc."""
    assert name_from_keycode(29) == "ctrl"
    assert name_from_keycode(42) == "shift"
    assert name_from_keycode(56) == "alt"
    assert name_from_keycode(125) in {"super", "meta"}


def test_name_from_keycode_returns_none_for_unknown() -> None:
    """Codes outside the table return None -- the sink treats that as
    "skip this key" rather than crashing."""
    assert name_from_keycode(999) is None
    assert name_from_keycode(-1) is None


def test_name_from_keycode_handles_letters_and_digits() -> None:
    """The common-printable cases are single chars already; this is just
    a sanity check that they round-trip."""
    assert name_from_keycode(20) == "t"
    assert name_from_keycode(30) == "a"
    assert name_from_keycode(11) == "0"
    assert name_from_keycode(2) == "1"


# ---------------------------------------------------------------------------
# text_to_combos (kbd mode, issue #23). Expected keycodes are from the
# kernel header (linux/input-event-codes.h), independent of _SINGLE_KEY_MAP.
# ---------------------------------------------------------------------------

KEY_LEFTSHIFT = 42


def test_text_to_combos_lowercase_and_digits_unshifted() -> None:
    assert text_to_combos("ab") == [[30], [48]]  # KEY_A, KEY_B
    assert text_to_combos("z") == [[44]]  # KEY_Z
    assert text_to_combos("10") == [[2], [11]]  # KEY_1, KEY_0
    assert text_to_combos("-") == [[12]]  # KEY_MINUS
    assert text_to_combos("/") == [[53]]  # KEY_SLASH


def test_text_to_combos_capitals_add_shift() -> None:
    assert text_to_combos("A") == [[KEY_LEFTSHIFT, 30]]
    assert text_to_combos("Z") == [[KEY_LEFTSHIFT, 44]]


def test_text_to_combos_shifted_symbols_us_layout() -> None:
    assert text_to_combos("!") == [[KEY_LEFTSHIFT, 2]]  # Shift+KEY_1
    assert text_to_combos("@") == [[KEY_LEFTSHIFT, 3]]  # Shift+KEY_2
    assert text_to_combos("_") == [[KEY_LEFTSHIFT, 12]]  # Shift+KEY_MINUS
    assert text_to_combos("?") == [[KEY_LEFTSHIFT, 53]]  # Shift+KEY_SLASH


def test_text_to_combos_space_and_full_printable_run() -> None:
    assert text_to_combos(" ") == [[57]]  # KEY_SPACE
    assert text_to_combos("a b") == [[30], [57], [48]]
    assert text_to_combos("Hi!") == [
        [KEY_LEFTSHIFT, 35],  # H
        [23],  # i
        [KEY_LEFTSHIFT, 2],  # !
    ]


def test_text_to_combos_drops_unknown_characters() -> None:
    assert text_to_combos("aéb") == [[30], [48]]
    assert text_to_combos("a🎉b") == [[30], [48]]
    assert text_to_combos("a\nb") == [[30], [48]]


def test_text_to_combos_empty_string() -> None:
    assert text_to_combos("") == []


# ---------------------------------------------------------------------------
# Sink selection (deckd.__main__._build_sinks)
# ---------------------------------------------------------------------------


def test_build_sinks_fake_input_forces_logging_sinks_on_any_platform(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``DECKD_FAKE_INPUT`` wins over the platform branch — including
    darwin, where the e2e suite's Linux trick (shadowing ``evdev`` via
    ``PYTHONPATH=scripts/no-evdev``) has no effect and the daemon would
    otherwise type real keystrokes into the developer's desktop."""
    import deckd.__main__ as main_mod

    monkeypatch.setenv("DECKD_FAKE_INPUT", "1")
    for platform in ("darwin", "linux"):
        monkeypatch.setattr(main_mod.sys, "platform", platform)
        sink, scroll_sink, key_sink = main_mod._build_sinks()
        assert sink is None
        assert isinstance(scroll_sink, LoggingScrollSink)
        assert isinstance(key_sink, LoggingKeySink)


def test_build_sinks_falls_back_to_logging_when_platform_sink_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unavailable platform sink degrades to logging rather than
    killing the daemon (no uinput node, no PyObjC, …)."""
    import deckd.__main__ as main_mod

    monkeypatch.delenv("DECKD_FAKE_INPUT", raising=False)
    monkeypatch.setattr(main_mod.sys, "platform", "linux")

    def boom() -> None:
        raise RuntimeError("no uinput here")

    monkeypatch.setattr(main_mod, "UinputSink", boom)
    sink, scroll_sink, key_sink = main_mod._build_sinks()
    assert sink is None
    assert isinstance(scroll_sink, LoggingScrollSink)
    assert isinstance(key_sink, LoggingKeySink)


def test_build_sinks_preserves_uinput_failure_for_health_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import deckd.__main__ as main_mod

    monkeypatch.delenv("DECKD_FAKE_INPUT", raising=False)
    monkeypatch.setattr(main_mod.sys, "platform", "linux")
    error = PermissionError(13, "Permission denied")

    def boom() -> None:
        raise error

    monkeypatch.setattr(main_mod, "UinputSink", boom)
    _sink, _scroll_sink, key_sink = main_mod._build_sinks()

    assert isinstance(key_sink, LoggingKeySink)
    assert key_sink.error is error


def test_uinput_health_issue_distinguishes_missing_evdev(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys

    monkeypatch.setattr(sys, "platform", "linux")
    try:
        raise ImportError("No module named 'evdev'")
    except ImportError as exc:
        error = RuntimeError("evdev is not installed; install deckd with the uinput extra")
        error.__cause__ = exc

    issue = uinput_health_issue(LoggingKeySink(error))

    assert issue is not None
    assert issue.title == "Linux input support is not installed"
    assert "python-evdev" in issue.detail
    assert ".[dev,uinput,dbus]" in " ".join(issue.fix_steps)


def test_uinput_health_issue_distinguishes_missing_device(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys

    monkeypatch.setattr(sys, "platform", "linux")
    error = FileNotFoundError(2, "No such file or directory", "/dev/uinput")

    issue = uinput_health_issue(LoggingKeySink(error))

    assert issue is not None
    assert issue.title == "Linux uinput device unavailable"
    assert "sudo modprobe uinput" in " ".join(issue.fix_steps)


def test_uinput_health_issue_ignores_fake_or_non_linux_sinks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys

    monkeypatch.setattr(sys, "platform", "linux")
    assert uinput_health_issue(LoggingKeySink()) is None

    monkeypatch.setattr(sys, "platform", "darwin")
    assert uinput_health_issue(LoggingKeySink(PermissionError(13, "Denied"))) is None


def test_sink_failure_hint_names_the_fix_for_uinput_access() -> None:
    """#173: the packaged user has no checkout to read, so the warning says
    what to do about a locked-down /dev/uinput."""
    import deckd.__main__ as main_mod

    hint = main_mod._sink_failure_hint(PermissionError(13, "Permission denied"))
    assert "install-system-integration" in hint

    hint = main_mod._sink_failure_hint(FileNotFoundError(2, "No such file"))
    assert "kernel module" in hint

    # Anything else: the bare exception is enough.
    assert main_mod._sink_failure_hint(RuntimeError("no uinput here")) == ""


def test_build_sinks_warning_carries_the_hint(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import deckd.__main__ as main_mod

    monkeypatch.delenv("DECKD_FAKE_INPUT", raising=False)
    monkeypatch.setattr(main_mod.sys, "platform", "linux")

    def boom() -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(main_mod, "UinputSink", boom)
    with caplog.at_level(logging.WARNING, logger="deckd"):
        main_mod._build_sinks()
    assert "install-system-integration" in caplog.text


# ---------------------------------------------------------------------------
# ``primary`` modifier (#251): Ctrl on Linux, Cmd on macOS
# ---------------------------------------------------------------------------


def test_primary_is_ctrl_on_linux(as_linux: None) -> None:
    assert parse_key_combo("primary+z") == parse_key_combo("ctrl+z")
    assert parse_key_combo("primary+shift+e") == parse_key_combo("ctrl+shift+e")


def test_primary_is_cmd_on_macos(as_macos: None) -> None:
    assert parse_key_combo("primary+z") == parse_key_combo("super+z")
    assert parse_key_combo("primary+shift+e") == parse_key_combo("super+shift+e")


def test_primary_is_case_insensitive(as_linux: None) -> None:
    assert parse_key_combo("Primary+Z") == parse_key_combo("ctrl+z")
