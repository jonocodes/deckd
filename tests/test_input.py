from __future__ import annotations

import logging

import pytest

from deckd.input import (
    ALL_REGISTERED_KEYCODES,
    LoggingKeySink,
    LoggingScrollSink,
    name_from_keycode,
    parse_key_combo,
    text_to_combos,
    unknown_key_tokens,
    untypeable,
    use_keymap,
)
from deckd.keymap import US_KEYMAP, Keymap


def test_name_from_keycode_prefers_single_char_alias() -> None:
    """The macOS sink emits ``keystroke "["``; the long evdev name fails its
    HID-code lookup, silently breaking ``super+[`` shortcuts."""
    assert name_from_keycode(26) == "["
    assert name_from_keycode(27) == "]"
    assert name_from_keycode(12) == "-"
    assert name_from_keycode(13) == "="


def test_name_from_keycode_returns_long_name_when_no_single_char() -> None:
    assert name_from_keycode(103) == "up"
    assert name_from_keycode(108) == "down"
    assert name_from_keycode(105) == "left"
    assert name_from_keycode(106) == "right"
    assert name_from_keycode(59) == "f1"
    assert name_from_keycode(88) == "f12"


def test_name_from_keycode_handles_modifiers() -> None:
    assert name_from_keycode(29) == "ctrl"
    assert name_from_keycode(42) == "shift"
    assert name_from_keycode(56) == "alt"
    assert name_from_keycode(125) in {"super", "meta"}


def test_name_from_keycode_returns_none_for_unknown() -> None:
    assert name_from_keycode(999) is None
    assert name_from_keycode(-1) is None


def test_name_from_keycode_handles_letters_and_digits() -> None:
    assert name_from_keycode(20) == "t"
    assert name_from_keycode(30) == "a"
    assert name_from_keycode(11) == "0"
    assert name_from_keycode(2) == "1"


# Expected keycodes come from linux/input-event-codes.h, independent of
# _SINGLE_KEY_MAP.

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


def test_build_sinks_fake_input_forces_logging_sinks_on_any_platform(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """On darwin the e2e suite's ``scripts/no-evdev`` shadowing has no effect,
    so without this the daemon types real keystrokes into the desktop."""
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


def test_sink_failure_hint_names_the_fix_for_uinput_access() -> None:
    """Packaged installs have no checkout to read, so the warning itself
    names the fix."""
    import deckd.__main__ as main_mod

    hint = main_mod._sink_failure_hint(PermissionError(13, "Permission denied"))
    assert "install-system-integration" in hint

    hint = main_mod._sink_failure_hint(FileNotFoundError(2, "No such file"))
    assert "kernel module" in hint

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


def test_primary_is_ctrl_on_linux(as_linux: None) -> None:
    assert parse_key_combo("primary+z") == parse_key_combo("ctrl+z")
    assert parse_key_combo("primary+shift+e") == parse_key_combo("ctrl+shift+e")


def test_primary_is_cmd_on_macos(as_macos: None) -> None:
    assert parse_key_combo("primary+z") == parse_key_combo("super+z")
    assert parse_key_combo("primary+shift+e") == parse_key_combo("super+shift+e")


def test_primary_is_case_insensitive(as_linux: None) -> None:
    assert parse_key_combo("Primary+Z") == parse_key_combo("ctrl+z")


# A slice of French AZERTY and of Russian, enough to see which key a token names.
_AZERTY = Keymap("fr", {
    "a": (16,), "q": (30,), "z": (17,), "w": (44,), "é": (3,), "&": (2,),
    "1": (KEY_LEFTSHIFT, 2), "@": (100, 11), "A": (KEY_LEFTSHIFT, 16),
})
_CYRILLIC = Keymap("ru", {"я": (44,), "1": (2,)})


def test_combo_letter_names_the_key_that_types_it() -> None:
    assert parse_key_combo("ctrl+a", _AZERTY) == [29, 16]
    assert parse_key_combo("ctrl+z", _AZERTY) == [29, 17]


def test_combo_digits_stay_on_the_number_row() -> None:
    assert parse_key_combo("ctrl+1", _AZERTY) == [29, 2]


def test_combo_symbol_brings_its_level_modifier() -> None:
    assert parse_key_combo("ctrl+@", _AZERTY) == [29, 100, 11]


def test_combo_does_not_repeat_a_modifier_the_character_needs() -> None:
    assert parse_key_combo("shift+@") == [KEY_LEFTSHIFT, 3]


def test_combo_letter_missing_from_layout_uses_its_us_position() -> None:
    assert parse_key_combo("ctrl+z", _CYRILLIC) == [29, 44]


def test_combo_named_keys_ignore_the_layout() -> None:
    assert parse_key_combo("alt+f4", _AZERTY) == [56, 62]
    assert parse_key_combo("ctrl+minus", _AZERTY) == [29, 12]


def test_combo_resolves_through_the_installed_keymap() -> None:
    use_keymap(lambda: _AZERTY)
    assert parse_key_combo("ctrl+a") == [29, 16]
    assert unknown_key_tokens("ctrl+é") == []
    use_keymap(lambda: US_KEYMAP)
    assert unknown_key_tokens("ctrl+é") == ["é"]


def test_text_types_through_the_layout() -> None:
    assert text_to_combos("aé1", _AZERTY) == [[16], [3], [KEY_LEFTSHIFT, 2]]


def test_untypeable_lists_characters_the_layout_lacks() -> None:
    assert untypeable("az!é", _AZERTY) == "!"
    assert untypeable("line\nbreak") == "\n"


def test_uinput_registers_every_key_a_layout_can_use() -> None:
    """The kernel drops events for keycodes the device didn't declare."""
    from deckd.keymap import LAYOUT_KEYCODES

    assert {86, 100} <= LAYOUT_KEYCODES <= set(ALL_REGISTERED_KEYCODES)
    assert 116 not in ALL_REGISTERED_KEYCODES  # KEY_POWER
