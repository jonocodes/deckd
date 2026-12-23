"""Tests for ``deckd.platform_macos._build_keystroke_script``.

This is the pure-Python translation that turns an evdev keycode list
(modifiers + main key) into a one-line AppleScript. The actual
``osascript`` call is fire-and-forget so we can't integration-test it
cleanly; the string output is what we assert on.

Runs on any platform -- the function doesn't import Quartz / osascript.
"""
from __future__ import annotations

import logging

import pytest

from deckd.input import parse_key_combo
from deckd.platform import WindowInfo
from deckd.platform_macos import (
    MacFocusBackend,
    _build_keystroke_script,
    _is_standard_cg_window,
    _is_user_app_window,
    _OwnerApp,
    _user_windows_from_cg_payloads,
    _window_info_from_cg_payload,
)


# ---------------------------------------------------------------------------
# Printables: keystroke "<char>"
# ---------------------------------------------------------------------------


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
    """Single-character printables go out as ``keystroke "<char>"`` --
    locale-correct, no HID-code lookup needed. This is the path that
    fixed the ``super+[`` shortcut regression."""
    assert _build_keystroke_script(parse_key_combo(combo)) == expected


# ---------------------------------------------------------------------------
# Combos: using {<modifier> down}
# ---------------------------------------------------------------------------


def test_super_modifier_maps_to_command() -> None:
    """``super`` is the Mac "Command" key -- the modifier clause uses
    ``command down``."""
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
    assert "key code 48" in script  # Tab's HID code


def test_meta_and_super_both_become_command() -> None:
    """``meta`` is an alias for ``super`` on Linux; both should yield
    ``command down`` on macOS."""
    a = _build_keystroke_script(parse_key_combo("super+a"))
    b = _build_keystroke_script(parse_key_combo("meta+a"))
    assert a == b


def test_multiple_modifiers_combine_in_order() -> None:
    """Modifiers are emitted in the order they appear in the input --
    the wire protocol always puts them first so the test combo matches
    the canonical order, but the clause should still emit all of them."""
    script = _build_keystroke_script(parse_key_combo("ctrl+shift+Right"))
    assert script == (
        'tell application "System Events" to key code 124 '
        "using {control down, shift down}"
    )


def test_super_plus_bracket_uses_key_code() -> None:
    """``super+[`` now uses ``key code 33`` instead of ``keystroke "["``
    for layout-independent key injection. The keystroke path broke on
    non-US keyboard layouts where ``[`` requires Option."""
    script = _build_keystroke_script(parse_key_combo("super+["))
    assert script == (
        'tell application "System Events" to key code 33 '
        "using {command down}"
    )


# ---------------------------------------------------------------------------
# Non-printables: key code <HID>
# ---------------------------------------------------------------------------


def test_function_key_uses_hid_code() -> None:
    """F1 -> key code 122 (HID usage ID); no modifiers."""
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


# ---------------------------------------------------------------------------
# Failure modes
# ---------------------------------------------------------------------------


def test_empty_keycodes_returns_none() -> None:
    """An empty list (e.g. parsed combo with no known keys) yields
    None -- the sink logs and skips rather than emitting ``key code``
    with nothing."""
    assert _build_keystroke_script([]) is None


def test_unknown_keycode_returns_none() -> None:
    """A keycode not in either forward table is untranslatable; the
    sink logs and skips rather than crashing."""
    assert _build_keystroke_script([29, 999]) is None


def test_unknown_main_key_returns_none() -> None:
    """If the main key isn't printable AND isn't in the HID map, we
    bail out -- we don't want to emit garbage key codes."""
    # ``foo`` is not in MODIFIER_MAP or _SINGLE_KEY_MAP.
    assert _build_keystroke_script([20, 9999]) is None


def test_only_modifiers_returns_none() -> None:
    """A combo that ends up modifier-only (e.g. a parse that lost the
    main key) returns None -- the sink shouldn't emit ``keystroke``
    with no character."""
    # Pass a keycode that's only in MODIFIER_MAP, twice.
    assert _build_keystroke_script([29, 29]) is None


# ---------------------------------------------------------------------------
# Window enumeration
# ---------------------------------------------------------------------------


def test_cg_window_payload_maps_to_window_info() -> None:
    """CGWindowList's standard-window fields map to the shared wire shape."""
    assert _window_info_from_cg_payload(
        {
            "kCGWindowNumber": 42,
            "kCGWindowOwnerPID": 4242,
            "kCGWindowOwnerName": "Firefox",
            "kCGWindowName": "YouTube",
            "kCGWindowLayer": 0,
        }
    ) == WindowInfo(
        window_id="42",
        wm_class="Firefox",
        gtk_application_id=None,
        sandboxed_app_id=None,
        title="YouTube",
        workspace=None,
        minimized=False,
        app_name="Firefox",
        pid=4242,
    )


def test_mac_focus_backend_advertises_window_surfaces() -> None:
    assert MacFocusBackend().capabilities() == frozenset(
        {
            "watch_active_app",
            "watch_windows",
            "raise_window",
            "session_lock",
            "session_blank",
            "raise_app",
        }
    )


# ---------------------------------------------------------------------------
# CGWindowList standard-window filter
# ---------------------------------------------------------------------------


def _cg_window(number, pid, layer=0, owner="App", title="w"):
    return {
        "kCGWindowNumber": number,
        "kCGWindowOwnerPID": pid,
        "kCGWindowOwnerName": owner,
        "kCGWindowName": title,
        "kCGWindowLayer": layer,
    }


def test_is_standard_cg_window_accepts_normal_window() -> None:
    """A layer-0 window owned by a real PID is a user window the
    switcher should list."""
    assert _is_standard_cg_window(_cg_window(42, 4242))


@pytest.mark.parametrize(
    "payload,reason",
    [
        # Desktop / menu-bar / dock overlays live on non-zero layers;
        # filtering them keeps the switcher list to user windows.
        (_cg_window(7, 4242, layer=2147483631), "non-zero layer"),
        # Window numbers must be int (a malformed payload shouldn't crash);
        # CGWindowList always yields ints so a non-int is a corrupt entry.
        ({"kCGWindowLayer": 0, "kCGWindowNumber": "x", "kCGWindowOwnerPID": 4242}, "non-int number"),
        # PID 0 is the kernel (LaunchDM / loginwindow internals); not a
        # user-raisable app, so the gate refuses it.
        ({"kCGWindowLayer": 0, "kCGWindowNumber": 9, "kCGWindowOwnerPID": 0}, "pid 0"),
        # A missing PID entirely is a corrupt entry, not a window to list.
        ({"kCGWindowLayer": 0, "kCGWindowNumber": 9, "kCGWindowOwnerPID": None}, "missing pid"),
    ],
)
def test_is_standard_cg_window_rejects_noise(payload, reason) -> None:
    assert not _is_standard_cg_window(payload)


# ---------------------------------------------------------------------------
# System-agent filter (owner activation policy + denylist fallback)
# ---------------------------------------------------------------------------

# Shapes taken from a live probe (macOS 26.6.2): the TCC prompt and
# TickTick (Dock icon hidden) are both *accessory* apps; only the bundle
# location tells them apart.
_REGULAR = _OwnerApp(0, "org.mozilla.firefox", "/Applications/Firefox.app")
_FINDER = _OwnerApp(0, "com.apple.finder", "/System/Library/CoreServices/Finder.app")
_ACCESSORY_THIRD_PARTY = _OwnerApp(1, "com.TickTick.task.mac", "/Applications/TickTick.app")
_TCC_PROMPT = _OwnerApp(
    1,
    "com.apple.accessibility.universalAccessAuthWarn",
    "/System/Library/PrivateFrameworks/UniversalAccess.framework/Versions/A/"
    "Resources/universalAccessAuthWarn.app",
)
_CRYPTEX_AGENT = _OwnerApp(
    1, "com.example.helper", "/System/Volumes/Preboot/Cryptexes/OS/System/Library/x.xpc"
)
_APPLE_NO_PATH = _OwnerApp(1, "com.apple.WebKit.WebContent", None)
_PROHIBITED = _OwnerApp(2, None, "/usr/sbin/universalaccessd")


def _lookup(table):
    return lambda pid: table.get(pid)


@pytest.mark.parametrize(
    "app,listed",
    [
        (_REGULAR, True),
        (_FINDER, True),  # regular wins even for Apple's own apps
        (_ACCESSORY_THIRD_PARTY, True),
        (_TCC_PROMPT, False),
        (_CRYPTEX_AGENT, False),
        (_APPLE_NO_PATH, False),
        (_PROHIBITED, False),
    ],
)
def test_user_app_window_by_activation_policy(app, listed) -> None:
    payload = _cg_window(1, 100, owner="whatever")
    assert _is_user_app_window(payload, _lookup({100: app})) is listed


@pytest.mark.parametrize(
    "owner",
    [
        "universalAccessAuthWarn",
        "UserNotificationCenter",
        "loginwindow",
        "CoreServicesUIAgent",
        "SecurityAgent",
        "Control Center",
        "Window Server",
        "Dock",
        "Notification Center",
        "coreautha",
    ],
)
def test_denylist_applies_when_lookup_fails(owner) -> None:
    assert not _is_user_app_window(_cg_window(1, 100, owner=owner), _lookup({}))


def test_unknown_owner_listed_when_lookup_fails() -> None:
    """No AppKit answer and not a known system agent: keep the window, so
    a lookup outage never empties the switcher."""
    assert _is_user_app_window(_cg_window(1, 100, owner="Firefox"), _lookup({}))


def test_policy_filter_still_requires_a_standard_window() -> None:
    payload = _cg_window(1, 100, layer=25, owner="Firefox")
    assert not _is_user_app_window(payload, _lookup({100: _REGULAR}))


def test_user_windows_from_payloads_keeps_order_and_drops_agents() -> None:
    """The live regression: the TCC prompt sat on top of the window list."""
    payloads = [
        _cg_window(13957, 5639, owner="universalAccessAuthWarn", title=""),
        _cg_window(9755, 29413, owner="Firefox"),
        _cg_window(13944, 92278, owner="TickTick"),
        _cg_window(77, 20330, layer=8, owner="UserNotificationCenter"),
        _cg_window(579, 92278, owner="TickTick"),
    ]
    calls: list[int] = []
    table = {5639: _TCC_PROMPT, 29413: _REGULAR, 92278: _ACCESSORY_THIRD_PARTY}

    def lookup(pid):
        calls.append(pid)
        return table.get(pid)

    rows = _user_windows_from_cg_payloads(payloads, lookup)
    assert [(r.window_id, r.app_name, r.pid) for r in rows] == [
        ("9755", "Firefox", 29413),
        ("13944", "TickTick", 92278),
        ("579", "TickTick", 92278),
    ]
    # One lookup per owner per snapshot, not per window.
    assert sorted(calls) == [5639, 29413, 92278]


@pytest.mark.parametrize("pid", [None, 0, True, "42"])
def test_window_info_pid_only_when_a_real_pid(pid) -> None:
    payload = {"kCGWindowNumber": 1, "kCGWindowOwnerPID": pid, "kCGWindowOwnerName": "X"}
    assert _window_info_from_cg_payload(payload).pid is None


# ---------------------------------------------------------------------------
# Scroll accumulator (hi-res wire units -> whole wheel detents)
# ---------------------------------------------------------------------------


class _FakeQuartz:
    """Records the detent count of every wheel event the sink posts."""

    kCGScrollEventUnitLine = 1
    kCGHIDEventTap = 0

    def __init__(self) -> None:
        self.detents: list[int] = []

    def CGEventCreateScrollWheelEvent(self, _src, _unit, _axes, detents):
        return detents

    def CGEventPost(self, _tap, event) -> None:
        self.detents.append(event)


def _scroll_probe():
    """A real :class:`MacScrollSink` posting into a fake Quartz.

    ``__init__`` probes for PyObjC and logs, so the instance is built
    without it — but ``emit_scroll`` itself runs unmodified, which is the
    whole point: these tests must fail if the accumulator regresses.
    """
    from deckd.platform_macos import MacScrollSink

    sink = MacScrollSink.__new__(MacScrollSink)
    quartz = _FakeQuartz()
    sink._Quartz = quartz
    sink._available = True
    sink._wheel_remainder = 0
    return sink, quartz.detents, sink.emit_scroll


@pytest.mark.parametrize("sign", [1, -1])
def test_scroll_accumulates_symmetrically_in_both_directions(sign) -> None:
    """Up and down must need the same input to produce a detent.

    The wire sends ``REL_WHEEL_HI_RES`` units; 120 of them make one
    detent. Floor division made this asymmetric — ``-4 // 120`` is
    ``-1``, so a single downward unit emitted a whole detent while the
    same magnitude upward emitted nothing, and the +116 remainder it
    left behind swallowed the next gesture.
    """
    _, emitted, emit = _scroll_probe()
    for _ in range(10):
        emit(sign * 4)  # 40 units — a third of a detent
    assert emitted == [], f"40 units should not reach a detent, got {emitted}"

    for _ in range(20):
        emit(sign * 4)  # cumulative 120 units — exactly one detent
    assert emitted == [sign], f"120 units should be exactly one detent, got {emitted}"


def test_scroll_remainder_carries_across_direction_changes() -> None:
    """A reversal doesn't leave a phantom backlog: 120 up then 120 down
    is one detent each way and a zero remainder, so the next gesture
    starts clean."""
    sink, emitted, emit = _scroll_probe()
    emit(120)
    emit(-120)
    assert emitted == [1, -1]
    assert sink._wheel_remainder == 0


def test_scroll_momentum_travel_is_under_one_detent() -> None:
    """Documents why momentum is invisible on macOS today (#143).

    ``ScrollController`` decays velocity by 0.9 per 1/60s frame, so a
    flick's whole travel is ``velocity / 6`` hi-res units — 66 units for
    a fast flick, half of the 120 a single line detent costs. Quantising
    to ``kCGScrollEventUnitLine`` therefore rounds the entire momentum
    phase away, while Linux's ``REL_WHEEL_HI_RES`` renders it smoothly.
    Fixing that means pixel-unit events, which is a feel decision, not a
    rounding fix — so this pins the arithmetic that makes the case.
    """
    from deckd.platform_macos import MacScrollSink

    velocity, travel = 400.0, 0.0
    while abs(velocity) >= 20:  # ScrollController's momentum_cutoff
        travel += velocity / 60
        velocity *= 0.9
    assert travel < MacScrollSink.DETENT, (
        f"momentum travel {travel:.0f} units now exceeds one detent "
        f"({MacScrollSink.DETENT}) — #143 may be fixed; revisit this test"
    )


# ---------------------------------------------------------------------------
# Accessibility-trust warning
# ---------------------------------------------------------------------------


def test_ax_trust_warning_names_the_silent_failure(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    """An untrusted process tree drops every Quartz event without an
    error, so the startup warning is the only signal the user gets."""
    import deckd.platform_macos as mac

    monkeypatch.setattr(mac, "_ax_trusted", lambda: False)
    with caplog.at_level(logging.WARNING, logger="deckd.platform_macos"):
        mac.MacKeySink._check_ax_trust()

    assert any("Accessibility is not granted" in r.message for r in caplog.records)


@pytest.mark.parametrize("trusted", [True, None])
def test_ax_trust_warning_silent_when_trusted_or_unknown(
    trusted, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    """``None`` means "can't tell" (no PyObjC / not macOS) — warning only
    on a definite False, so a Linux checkout stays quiet."""
    import deckd.platform_macos as mac

    monkeypatch.setattr(mac, "_ax_trusted", lambda: trusted)
    with caplog.at_level(logging.WARNING, logger="deckd.platform_macos"):
        mac.MacKeySink._check_ax_trust()

    assert not caplog.records


def test_cg_window_options_helper_combines_flags() -> None:
    """The option flags gate the list to on-screen, non-desktop windows
    — pinning the combination keeps a future edit from accidentally
    dropping one half of the filter."""
    class _FakeQuartz:
        kCGWindowListOptionOnScreenOnly = 1
        kCGWindowListExcludeDesktopElements = 4

    from deckd.platform_macos import _cg_window_list_options

    assert _cg_window_list_options(_FakeQuartz) == 5


# ---------------------------------------------------------------------------
# Permission hints name the app that needs the grant
# ---------------------------------------------------------------------------


def test_terminal_name_names_the_enclosing_app_bundle(monkeypatch) -> None:
    """Launched from Finder/the DMG, deckd's parent is launchd, so the
    parent-process name would tell the user to grant ``/sbin/launchd``.
    The grant belongs to the .app the executable lives in."""
    import deckd.platform_macos as pm

    monkeypatch.delenv("TERM_PROGRAM", raising=False)
    monkeypatch.setattr(
        pm.sys, "executable", "/Applications/deckd.app/Contents/MacOS/deckd"
    )
    assert pm._terminal_name() == "deckd.app"


# ---------------------------------------------------------------------------
# raise_window: AX window <-> CG window matching
# ---------------------------------------------------------------------------
#
# The fake Accessibility module deliberately has no ``kAXWindowNumberAttribute``:
# that constant doesn't exist in the real HIServices API, and a fake that
# defined it is how the original lookup's AttributeError went unnoticed.


class _FakeAXWindow:
    def __init__(self, number, title="w", bounds=(0, 0, 800, 600)) -> None:
        self.number = number
        self.title = title
        self.bounds = bounds


class _FakePoint:
    def __init__(self, x, y) -> None:
        self.x, self.y = x, y


class _FakeSize:
    def __init__(self, width, height) -> None:
        self.width, self.height = width, height


class _FakeAccessibility:
    kAXErrorSuccess = 0
    kAXErrorAttributeUnsupported = -25205
    kAXWindowsAttribute = "AXWindows"
    kAXTitleAttribute = "AXTitle"
    kAXPositionAttribute = "AXPosition"
    kAXSizeAttribute = "AXSize"
    kAXRaiseAction = "AXRaise"
    kAXValueCGPointType = 1
    kAXValueCGSizeType = 2

    def __init__(self, windows) -> None:
        self.windows = windows
        self.raised: list[_FakeAXWindow] = []

    def AXUIElementCreateApplication(self, pid):
        return ("app", pid)

    def AXUIElementCopyAttributeValue(self, element, attribute, _out):
        if element == ("app", 4242) and attribute == self.kAXWindowsAttribute:
            return self.kAXErrorSuccess, list(self.windows)
        if isinstance(element, _FakeAXWindow):
            x, y, w, h = element.bounds
            value = {
                self.kAXTitleAttribute: element.title,
                self.kAXPositionAttribute: ("point", _FakePoint(x, y)),
                self.kAXSizeAttribute: ("size", _FakeSize(w, h)),
            }.get(attribute)
            if value is not None:
                return self.kAXErrorSuccess, value
        return self.kAXErrorAttributeUnsupported, None

    def AXValueGetValue(self, value, _type, _out):
        return True, value[1]

    def AXUIElementPerformAction(self, element, action):
        assert action == self.kAXRaiseAction
        self.raised.append(element)
        return self.kAXErrorSuccess


class _FakeRaiseWindowApp:
    def activateWithOptions_(self, _options):
        return True


class _FakeAppKit:
    NSApplicationActivateIgnoringOtherApps = 2

    class NSRunningApplication:
        @staticmethod
        def runningApplicationWithProcessIdentifier_(_pid):
            return _FakeRaiseWindowApp()


class _FakeWindowQuartz:
    kCGWindowListOptionOnScreenOnly = 1
    kCGWindowListExcludeDesktopElements = 16
    kCGNullWindowID = 0

    def __init__(self, payloads) -> None:
        self.payloads = payloads

    def CGWindowListCopyWindowInfo(self, _options, _relative):
        return self.payloads


def _cg_payload(number, title="w", bounds=(0, 0, 800, 600)):
    x, y, w, h = bounds
    payload = _cg_window(number, 4242, title=title)
    payload["kCGWindowBounds"] = {"X": x, "Y": y, "Width": w, "Height": h}
    return payload


def _raise(monkeypatch, ax_windows, cg_payloads, target, *, window_ids=True):
    """Run the real ``raise_window`` against fakes; return the raised windows.

    ``window_ids=False`` simulates ``_AXUIElementGetWindow`` being
    unavailable, so only the title/frame fallback can match.
    """
    import asyncio

    import deckd.platform_macos as mac

    accessibility = _FakeAccessibility(ax_windows)
    monkeypatch.setattr(mac, "_load_raise_apis", lambda: (_FakeAppKit, accessibility))
    monkeypatch.setattr(
        mac, "_ax_window_id",
        (lambda w: w.number) if window_ids else (lambda _w: None),
    )
    monkeypatch.setattr(
        MacFocusBackend, "_quartz", staticmethod(lambda: _FakeWindowQuartz(cg_payloads))
    )
    asyncio.run(MacFocusBackend().raise_window(str(target)))
    return accessibility.raised


def test_raise_window_raises_the_ax_window_with_the_cg_number(monkeypatch) -> None:
    """The switcher's ``window_id`` is the CG window number; the AX window
    with that id is the one raised, not merely the app's first window."""
    front, back = _FakeAXWindow(101), _FakeAXWindow(102)
    raised = _raise(
        monkeypatch, [front, back], [_cg_payload(101), _cg_payload(102)], 102
    )
    assert raised == [back]


def test_raise_window_declines_when_no_ax_window_has_the_number(monkeypatch) -> None:
    from deckd.platform import RaiseWindowFailed

    with pytest.raises(RaiseWindowFailed):
        _raise(
            monkeypatch,
            [_FakeAXWindow(101), _FakeAXWindow(103)],
            [_cg_payload(102)],
            102,
        )


def test_raise_window_without_ids_raises_an_apps_only_window(monkeypatch) -> None:
    """With the private symbol gone, a single-window app is unambiguous."""
    only = _FakeAXWindow(None, title="other", bounds=(5, 5, 10, 10))
    assert _raise(monkeypatch, [only], [_cg_payload(102)], 102, window_ids=False) == [only]


def test_raise_window_without_ids_matches_title_and_frame(monkeypatch) -> None:
    a = _FakeAXWindow(None, title="Inbox", bounds=(0, 25, 1200, 800))
    b = _FakeAXWindow(None, title="Compose", bounds=(300, 200, 700, 500))
    raised = _raise(
        monkeypatch,
        [a, b],
        [
            _cg_payload(101, "Inbox", (0, 25, 1200, 800)),
            _cg_payload(102, "Compose", (300, 200, 700, 500)),
        ],
        102,
        window_ids=False,
    )
    assert raised == [b]


def test_raise_window_without_ids_declines_an_ambiguous_match(monkeypatch) -> None:
    """Two windows with the same title and frame: raising either could be
    wrong, so decline rather than guess."""
    from deckd.platform import RaiseWindowFailed

    twins = [_FakeAXWindow(None, title="t"), _FakeAXWindow(None, title="t")]
    with pytest.raises(RaiseWindowFailed):
        _raise(monkeypatch, twins, [_cg_payload(102, "t")], 102, window_ids=False)


def test_frame_fallback_tolerates_a_missing_cg_title() -> None:
    """``kCGWindowName`` is withheld without Screen Recording consent; a
    bounds match alone still identifies the window."""
    from deckd.platform_macos import _cg_window_frame, _frames_match

    payload = _cg_payload(102, title="", bounds=(10, 20, 300, 400))
    assert _frames_match(("Anything", (10.4, 20, 300, 399.6)), _cg_window_frame(payload))
    assert not _frames_match(("Anything", (10, 20, 300, 450)), _cg_window_frame(payload))
    named = _cg_payload(102, title="Compose", bounds=(10, 20, 300, 400))
    assert not _frames_match(("Inbox", (10, 20, 300, 400)), _cg_window_frame(named))


def test_ax_window_id_is_none_when_the_private_symbol_is_missing(monkeypatch) -> None:
    import deckd.platform_macos as mac

    monkeypatch.setattr(mac, "_ax_get_window_fn", lambda: None)
    assert mac._ax_window_id(object()) is None


# raise_app (the ``raise:`` action) — fake AppKit, no real activation
# ---------------------------------------------------------------------------

_POLICY_REG, _POLICY_ACC = 0, 1


class _FakeURL:
    def __init__(self, path: str) -> None:
        self._path = path

    def lastPathComponent(self) -> str:
        return self._path.rsplit("/", 1)[-1]


class _FakeRunningApp:
    def __init__(
        self,
        name,
        bundle_id,
        executable,
        *,
        policy=_POLICY_REG,
        hidden=False,
        terminated=False,
        activates=True,
    ) -> None:
        self._name = name
        self._bundle_id = bundle_id
        self._executable = executable
        self._policy = policy
        self._hidden = hidden
        self._terminated = terminated
        self._activates = activates
        self.activated_with: list[int] = []
        self.unhidden = False

    def localizedName(self):
        return self._name

    def bundleIdentifier(self):
        return self._bundle_id

    def executableURL(self):
        return _FakeURL(self._executable) if self._executable else None

    def activationPolicy(self):
        return self._policy

    def isTerminated(self):
        return self._terminated

    def isHidden(self):
        return self._hidden

    def unhide(self):
        self.unhidden = True
        return True

    def activateWithOptions_(self, options):
        self.activated_with.append(options)
        return self._activates


class _FakeRunLoop:
    def __init__(self, appkit) -> None:
        self._appkit = appkit

    def runMode_beforeDate_(self, mode, date):
        self._appkit.pumps.append((mode, date))
        return True


def _fake_appkit(apps, *, main_thread=True):
    from types import SimpleNamespace

    appkit = SimpleNamespace(
        NSApplicationActivationPolicyRegular=_POLICY_REG,
        NSApplicationActivateIgnoringOtherApps=2,
        NSDefaultRunLoopMode="kCFRunLoopDefaultMode",
        pumps=[],
    )
    appkit.NSWorkspace = SimpleNamespace(
        sharedWorkspace=lambda: SimpleNamespace(runningApplications=lambda: list(apps))
    )
    appkit.NSThread = SimpleNamespace(isMainThread=lambda: main_thread)
    appkit.NSRunLoop = SimpleNamespace(mainRunLoop=lambda: _FakeRunLoop(appkit))
    appkit.NSDate = SimpleNamespace(distantPast=lambda: "distantPast")
    return appkit


def _thunderbird(**kw):
    return _FakeRunningApp(
        "Thunderbird",
        "org.mozilla.thunderbird",
        "/Applications/Thunderbird.app/Contents/MacOS/thunderbird",
        **kw,
    )


@pytest.mark.parametrize(
    "identity",
    [
        "Thunderbird",  # localized name
        "thunderbird",  # casefolded name / executable / bundle-id short name
        "org.mozilla.thunderbird",  # full bundle id
        "ORG.MOZILLA.THUNDERBIRD",
    ],
)
async def test_raise_app_activates_the_matching_regular_app(monkeypatch, identity) -> None:
    import deckd.platform_macos as mac

    other = _FakeRunningApp("Finder", "com.apple.finder", "/System/Finder")
    target = _thunderbird()
    monkeypatch.setattr(mac, "_load_appkit", lambda: _fake_appkit([other, target]))

    assert await MacFocusBackend().raise_app(identity) is True
    assert target.activated_with == [2]
    assert other.activated_with == []


async def test_raise_app_matches_the_executable_name(monkeypatch) -> None:
    """Deck tokens on macOS are System Events process names, which can
    differ from the localized name (e.g. ``code`` vs "Visual Studio Code")."""
    import deckd.platform_macos as mac

    target = _FakeRunningApp(
        "Visual Studio Code", "com.microsoft.VSCode", "/Applications/VS.app/Contents/MacOS/Electron"
    )
    monkeypatch.setattr(mac, "_load_appkit", lambda: _fake_appkit([target]))

    assert await MacFocusBackend().raise_app("electron") is True
    assert target.activated_with == [2]


async def test_raise_app_returns_false_when_nothing_matches(monkeypatch) -> None:
    import deckd.platform_macos as mac

    other = _FakeRunningApp("Finder", "com.apple.finder", "/System/Finder")
    monkeypatch.setattr(mac, "_load_appkit", lambda: _fake_appkit([other]))

    assert await MacFocusBackend().raise_app("thunderbird") is False
    assert other.activated_with == []


async def test_raise_app_skips_helpers_and_terminated_apps(monkeypatch) -> None:
    import deckd.platform_macos as mac

    helper = _thunderbird(policy=_POLICY_ACC)
    dead = _thunderbird(terminated=True)
    live = _thunderbird()
    monkeypatch.setattr(mac, "_load_appkit", lambda: _fake_appkit([helper, dead, live]))

    assert await MacFocusBackend().raise_app("thunderbird") is True
    assert (helper.activated_with, dead.activated_with, live.activated_with) == ([], [], [2])


async def test_raise_app_only_helpers_counts_as_not_found(monkeypatch) -> None:
    import deckd.platform_macos as mac

    helper = _thunderbird(policy=_POLICY_ACC)
    monkeypatch.setattr(mac, "_load_appkit", lambda: _fake_appkit([helper]))

    assert await MacFocusBackend().raise_app("thunderbird") is False


async def test_raise_app_unhides_a_hidden_app(monkeypatch) -> None:
    import deckd.platform_macos as mac

    target = _thunderbird(hidden=True)
    monkeypatch.setattr(mac, "_load_appkit", lambda: _fake_appkit([target]))

    assert await MacFocusBackend().raise_app("thunderbird") is True
    assert target.unhidden is True


async def test_raise_app_declined_activation_raises(monkeypatch) -> None:
    import deckd.platform_macos as mac

    target = _thunderbird(activates=False)
    monkeypatch.setattr(mac, "_load_appkit", lambda: _fake_appkit([target]))

    with pytest.raises(mac.RaiseAppDeclined, match="thunderbird"):
        await MacFocusBackend().raise_app("thunderbird")


@pytest.mark.parametrize("main_thread, pumps", [(True, 1), (False, 0)])
async def test_raise_app_pumps_the_main_run_loop_only_on_the_main_thread(
    monkeypatch, main_thread, pumps
) -> None:
    """``runningApplications`` only refreshes while the main run loop
    runs; the CLI daemon (asyncio on the main thread) must pump it once,
    non-blocking. The menu-bar app's worker thread must not touch it."""
    import deckd.platform_macos as mac

    appkit = _fake_appkit([_thunderbird()], main_thread=main_thread)
    monkeypatch.setattr(mac, "_load_appkit", lambda: appkit)

    await MacFocusBackend().raise_app("thunderbird")
    assert appkit.pumps == [("kCFRunLoopDefaultMode", "distantPast")] * pumps
