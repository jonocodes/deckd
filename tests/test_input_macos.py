"""Runs on any platform: Quartz is faked."""
from __future__ import annotations

import logging

import pytest

import deckd.macos_permissions as tcc
from deckd.input import PermissionDenied, parse_key_combo
from deckd.input_macos import MacKeySink, MacScrollSink, _build_keystroke_script


@pytest.mark.parametrize(
    "combo,expected",
    [
        ("t", 'tell application "System Events" to keystroke "t"'),
        ("a", 'tell application "System Events" to keystroke "a"'),
        ("0", 'tell application "System Events" to keystroke "0"'),
        ("=", 'tell application "System Events" to keystroke "="'),
        ("-", 'tell application "System Events" to keystroke "-"'),
        ("[", 'tell application "System Events" to key code 33'),
        ("]", 'tell application "System Events" to key code 30'),
    ],
)
def test_printable_char_emits_keystroke_literal(combo: str, expected: str) -> None:
    assert _build_keystroke_script(parse_key_combo(combo)) == expected


def test_super_modifier_maps_to_command() -> None:
    script = _build_keystroke_script(parse_key_combo("super+t"))
    assert script == (
        'tell application "System Events" to keystroke "t" '
        "using {command down}"
    )


def test_ctrl_maps_to_control() -> None:
    script = _build_keystroke_script(parse_key_combo("ctrl+a"))
    assert 'using {control down}' in script
    assert 'keystroke "a"' in script


def test_alt_maps_to_option() -> None:
    script = _build_keystroke_script(parse_key_combo("alt+Tab"))
    assert 'using {option down}' in script
    assert "key code 48" in script  # Tab


def test_meta_and_super_both_become_command() -> None:
    """``meta`` is an alias for ``super`` on Linux."""
    a = _build_keystroke_script(parse_key_combo("super+a"))
    b = _build_keystroke_script(parse_key_combo("meta+a"))
    assert a == b


def test_multiple_modifiers_combine_in_order() -> None:
    script = _build_keystroke_script(parse_key_combo("ctrl+shift+Right"))
    assert script == (
        'tell application "System Events" to key code 124 '
        "using {control down, shift down}"
    )


def test_super_plus_bracket_uses_key_code() -> None:
    """``keystroke "["`` broke on non-US layouts where ``[`` needs Option."""
    script = _build_keystroke_script(parse_key_combo("super+["))
    assert script == (
        'tell application "System Events" to key code 33 '
        "using {command down}"
    )


def test_function_key_uses_hid_code() -> None:
    assert _build_keystroke_script(parse_key_combo("F1")) == (
        'tell application "System Events" to key code 122'
    )


def test_arrow_uses_hid_code() -> None:
    assert _build_keystroke_script(parse_key_combo("Up")) == (
        'tell application "System Events" to key code 126'
    )


def test_return_uses_hid_code() -> None:
    assert _build_keystroke_script(parse_key_combo("Return")) == (
        'tell application "System Events" to key code 36'
    )


def test_empty_keycodes_returns_none() -> None:
    assert _build_keystroke_script([]) is None


def test_unknown_keycode_returns_none() -> None:
    assert _build_keystroke_script([29, 999]) is None


def test_unknown_main_key_returns_none() -> None:
    assert _build_keystroke_script([20, 9999]) is None


def test_only_modifiers_returns_none() -> None:
    # 29 is left ctrl.
    assert _build_keystroke_script([29, 29]) is None


class _FakeQuartz:

    kCGScrollEventUnitLine = 1
    kCGHIDEventTap = 0

    def __init__(self) -> None:
        self.detents: list[int] = []

    def CGEventCreateScrollWheelEvent(self, _src, _unit, _axes, detents):
        return detents

    def CGEventPost(self, _tap, event) -> None:
        self.detents.append(event)


def _scroll_probe():
    """A real ``MacScrollSink`` (``__init__`` skipped: it probes PyObjC) posting into a fake Quartz."""
    sink = MacScrollSink.__new__(MacScrollSink)
    quartz = _FakeQuartz()
    sink._Quartz = quartz
    sink._available = True
    sink._wheel_remainder = 0
    return sink, quartz.detents, sink.emit_scroll


@pytest.mark.parametrize("sign", [1, -1])
def test_scroll_accumulates_symmetrically_in_both_directions(sign) -> None:
    """120 hi-res units make one detent. Floor division made ``-4 // 120 == -1``, so one
    downward unit emitted a whole detent and the +116 remainder swallowed the next gesture."""
    _, emitted, emit = _scroll_probe()
    for _ in range(10):
        emit(sign * 4)
    assert emitted == [], f"40 units should not reach a detent, got {emitted}"

    for _ in range(20):
        emit(sign * 4)
    assert emitted == [sign], f"120 units should be exactly one detent, got {emitted}"


def test_scroll_remainder_carries_across_direction_changes() -> None:
    sink, emitted, emit = _scroll_probe()
    emit(120)
    emit(-120)
    assert emitted == [1, -1]
    assert sink._wheel_remainder == 0


def test_scroll_momentum_travel_is_under_one_detent() -> None:
    """Documents why momentum is invisible on macOS today.

    A flick's whole travel is ``velocity / 6`` hi-res units (66 for a fast one), under
    the 120 a line detent costs, so ``kCGScrollEventUnitLine`` rounds momentum away.
    Pixel-unit events would fix it, but that's a feel decision, not a rounding fix.
    """
    velocity, travel = 400.0, 0.0
    while abs(velocity) >= 20:  # ScrollController's momentum_cutoff
        travel += velocity / 60
        velocity *= 0.9
    assert travel < MacScrollSink.DETENT, (
        f"momentum travel {travel:.0f} units now exceeds one detent "
        f"({MacScrollSink.DETENT}) — #143 may be fixed; revisit this test"
    )


def test_ax_trust_warning_names_the_silent_failure(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    """An untrusted process tree drops every Quartz event silently."""
    monkeypatch.setattr(tcc, "_ax_trusted", lambda: False)
    with caplog.at_level(logging.WARNING, logger="deckd.input_macos"):
        MacKeySink._check_ax_trust()

    assert any("Accessibility is not granted" in r.message for r in caplog.records)


@pytest.mark.parametrize("trusted", [True, None])
def test_ax_trust_warning_silent_when_trusted_or_unknown(
    trusted, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    """``None`` means "can't tell" (no PyObjC / not macOS), so a Linux checkout stays quiet."""
    monkeypatch.setattr(tcc, "_ax_trusted", lambda: trusted)
    with caplog.at_level(logging.WARNING, logger="deckd.input_macos"):
        MacKeySink._check_ax_trust()

    assert not caplog.records


class _FakeKeyboardQuartz:
    kCGHIDEventTap = 0

    def __init__(self) -> None:
        self.posted: list[tuple[bool, int, str, int]] = []

    def CGEventCreateKeyboardEvent(self, _src, keycode, down):
        return {"down": down, "keycode": keycode}

    def CGEventSetFlags(self, event, flags) -> None:
        event["flags"] = flags

    def CGEventKeyboardSetUnicodeString(self, event, length, text) -> None:
        event["length"], event["text"] = length, text

    def CGEventPost(self, _tap, event) -> None:
        self.posted.append((event["down"], event["length"], event["text"], event["flags"]))


def _typing_sink(monkeypatch: pytest.MonkeyPatch, *, trusted: bool | None = True):
    monkeypatch.setattr(tcc, "_ax_trusted", lambda: trusted)
    sink = MacKeySink.__new__(MacKeySink)
    quartz = _FakeKeyboardQuartz()
    sink._Q, sink._has_quartz = quartz, True
    return sink, quartz.posted


def test_mac_types_each_character_as_its_unicode_string(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Mac's layout never sees a keycode, so ``@`` stays ``@`` on a German Mac."""
    sink, posted = _typing_sink(monkeypatch)
    sink.type_text("@é🎉")
    assert posted == [
        (True, 1, "@", 0), (False, 1, "@", 0),
        (True, 1, "é", 0), (False, 1, "é", 0),
        (True, 2, "🎉", 0), (False, 2, "🎉", 0),
    ]


def test_mac_can_type_anything_printable(monkeypatch: pytest.MonkeyPatch) -> None:
    sink, _ = _typing_sink(monkeypatch)
    assert sink.untypeable("ß€🎉 x") == ""
    assert sink.untypeable("a\nb") == "\n"


def test_mac_typing_without_accessibility_is_refused_not_silently_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sink, posted = _typing_sink(monkeypatch, trusted=False)
    with pytest.raises(PermissionDenied) as exc:
        sink.type_text("hi")
    assert exc.value.issue_id == tcc.ACCESSIBILITY_MISSING
    assert posted == []
