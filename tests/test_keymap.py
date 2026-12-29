from __future__ import annotations

import asyncio
import string
import threading
import time
from pathlib import Path

import pytest

from deckd.keymap import (
    US_KEYMAP,
    DetectedLayout,
    Keymap,
    KeymapUnavailable,
    LayoutKeymaps,
    LayoutSpec,
    compile_xkb,
    detect_layout,
)

# linux/input-event-codes.h
KEY_LEFTSHIFT, KEY_RIGHTALT = 42, 100
KEY_1, KEY_2, KEY_Q, KEY_W, KEY_E, KEY_Y, KEY_A, KEY_Z = 2, 3, 16, 17, 18, 21, 30, 44
KEY_APOSTROPHE, KEY_102ND = 40, 86


@pytest.mark.parametrize(
    ("text", "spec"),
    [
        ("de", LayoutSpec("de")),
        ("de(nodeadkeys)", LayoutSpec("de", "nodeadkeys")),
        ("de+nodeadkeys", LayoutSpec("de", "nodeadkeys")),
        (" us(intl) ", LayoutSpec("us", "intl")),
    ],
)
def test_layout_spec_parses_xkb_and_gnome_notation(text: str, spec: LayoutSpec) -> None:
    assert LayoutSpec.parse(text) == spec


def _runner(outputs: dict[str, str]):
    def run(argv: list[str]) -> str | None:
        return outputs.get(" ".join(argv))
    return run


GSETTINGS = "gsettings get org.gnome.desktop.input-sources"


def test_gnome_active_source_is_the_most_recently_used() -> None:
    run = _runner({
        f"{GSETTINGS} mru-sources": "[('xkb', 'fr+azerty'), ('xkb', 'us')]",
        f"{GSETTINGS} sources": "[('xkb', 'us'), ('xkb', 'fr+azerty')]",
        f"{GSETTINGS} xkb-options": "['lv3:ralt_switch', 'compose:menu']",
    })
    assert detect_layout({"XDG_CURRENT_DESKTOP": "ubuntu:GNOME"}, run) == DetectedLayout(
        LayoutSpec("fr", "azerty", "lv3:ralt_switch,compose:menu"), "gnome"
    )


def test_gnome_skips_mru_entries_for_removed_sources() -> None:
    # Removing a source doesn't rewrite mru-sources: GNOME Shell only saves
    # the MRU on an interactive switch.
    run = _runner({
        f"{GSETTINGS} mru-sources": "[('xkb', 'fr'), ('xkb', 'de'), ('xkb', 'us')]",
        f"{GSETTINGS} sources": "[('xkb', 'us'), ('xkb', 'de')]",
        f"{GSETTINGS} xkb-options": "@as []",
    })
    assert detect_layout({"XDG_CURRENT_DESKTOP": "GNOME"}, run) == DetectedLayout(LayoutSpec("de"), "gnome")


def test_gnome_mru_with_no_configured_source_uses_the_first_source() -> None:
    run = _runner({
        f"{GSETTINGS} mru-sources": "[('xkb', 'fr')]",
        f"{GSETTINGS} sources": "[('xkb', 'us')]",
        f"{GSETTINGS} xkb-options": "@as []",
    })
    assert detect_layout({"XDG_CURRENT_DESKTOP": "GNOME"}, run) == DetectedLayout(LayoutSpec("us"), "gnome")


def test_gnome_without_mru_history_uses_the_first_source() -> None:
    run = _runner({
        f"{GSETTINGS} mru-sources": "@a(ss) []",
        f"{GSETTINGS} sources": "[('xkb', 'de')]",
        f"{GSETTINGS} xkb-options": "@as []",
    })
    assert detect_layout({"XDG_CURRENT_DESKTOP": "GNOME"}, run) == DetectedLayout(LayoutSpec("de"), "gnome")


def test_gnome_input_method_source_falls_through_to_the_system_layout() -> None:
    run = _runner({
        f"{GSETTINGS} mru-sources": "[('ibus', 'mozc-jp'), ('xkb', 'jp')]",
        "localectl status": "   System Locale: LANG=ja_JP.UTF-8\n       X11 Layout: jp\n",
    })
    assert detect_layout({"XDG_CURRENT_DESKTOP": "GNOME"}, run) == DetectedLayout(LayoutSpec("jp"), "localectl")


def test_kde_reads_kxkbrc_at_the_active_index(tmp_path: Path) -> None:
    (tmp_path / "kxkbrc").write_text(
        "[Layout]\nLayoutList=us,de\nVariantList=,nodeadkeys\nOptions=grp:alt_shift_toggle\nUse=true\n"
    )
    run = _runner({
        "gdbus call --session --dest org.kde.keyboard --object-path /Layouts "
        "--method org.kde.KeyboardLayouts.getLayout": "(uint32 1,)\n",
    })
    assert detect_layout({"XDG_CURRENT_DESKTOP": "KDE"}, run, config_home=tmp_path) == DetectedLayout(
        LayoutSpec("de", "nodeadkeys", "grp:alt_shift_toggle"), "kde"
    )


def test_kde_without_its_own_layouts_falls_through(tmp_path: Path) -> None:
    (tmp_path / "kxkbrc").write_text("[Layout]\nLayoutList=de\nUse=false\n")
    run = _runner({"localectl status": "X11 Layout: n/a\n"})
    assert detect_layout({"XDG_CURRENT_DESKTOP": "KDE"}, run, config_home=tmp_path) is None


def test_x11_uses_setxkbmap_first_group() -> None:
    run = _runner({
        "setxkbmap -query": "rules:      evdev\nmodel:      pc105\nlayout:     fr,us\nvariant:    bepo,\n",
    })
    assert detect_layout({"DISPLAY": ":0"}, run) == DetectedLayout(LayoutSpec("fr", "bepo"), "setxkbmap")


def test_nothing_detected_without_any_tool() -> None:
    assert detect_layout({"XDG_CURRENT_DESKTOP": "GNOME", "DISPLAY": ":0"}, _runner({})) is None


def _fake_keymap(spec: LayoutSpec) -> Keymap:
    return Keymap(str(spec), {"x": (1,)})


def test_override_skips_detection() -> None:
    def detect(_env):
        raise AssertionError("override must not detect")

    keymaps = LayoutKeymaps("de(nodeadkeys)", detect=detect, compile=_fake_keymap)
    keymaps.refresh()
    assert keymaps().name == "de(nodeadkeys)"
    assert keymaps.describe()["source"] == "override"


def test_plain_us_never_needs_libxkbcommon() -> None:
    def compile(_spec):
        raise AssertionError("plain US must use the built-in table")

    keymaps = LayoutKeymaps(env={}, detect=lambda _env: DetectedLayout(LayoutSpec("us"), "gnome"), compile=compile)
    keymaps.refresh()
    assert keymaps() is US_KEYMAP


def test_a_press_types_from_memory_and_never_detects_or_compiles() -> None:
    calls: list[str] = []

    def detect(_env):
        calls.append("detect")
        return DetectedLayout(LayoutSpec("de"), "gnome")

    def compile(spec: LayoutSpec) -> Keymap:
        calls.append("compile")
        return _fake_keymap(spec)

    keymaps = LayoutKeymaps(env={}, detect=detect, compile=compile)
    assert keymaps() is US_KEYMAP
    assert keymaps.describe()["keymap"] == "us"
    assert calls == []

    keymaps.refresh()
    calls.clear()
    assert keymaps().name == "de"
    assert keymaps.describe()["detected"] == "de"
    assert calls == []


def test_layout_switch_is_picked_up_on_refresh_and_each_layout_compiles_once() -> None:
    current = {"spec": LayoutSpec("de")}
    compiled: list[LayoutSpec] = []

    def compile(spec: LayoutSpec) -> Keymap:
        compiled.append(spec)
        return _fake_keymap(spec)

    keymaps = LayoutKeymaps(env={}, detect=lambda _env: DetectedLayout(current["spec"], "gnome"), compile=compile)
    keymaps.refresh()
    assert keymaps().name == "de"
    current["spec"] = LayoutSpec("fr")
    assert keymaps().name == "de"
    keymaps.refresh()
    assert keymaps().name == "fr"
    current["spec"] = LayoutSpec("de")
    keymaps.refresh()
    assert keymaps().name == "de"
    assert compiled == [LayoutSpec("de"), LayoutSpec("fr")]


async def test_background_refresh_detects_off_the_event_loop_one_run_at_a_time() -> None:
    loop_thread = threading.get_ident()
    detect_threads: set[int] = set()
    running = 0
    overlapped = False

    def slow_detect(_env):
        nonlocal running, overlapped
        running += 1
        overlapped |= running > 1
        detect_threads.add(threading.get_ident())
        time.sleep(0.05)
        running -= 1
        return DetectedLayout(LayoutSpec("de"), "gnome")

    keymaps = LayoutKeymaps(env={}, detect=slow_detect, compile=_fake_keymap, ttl_s=0.001)
    task = asyncio.create_task(keymaps.run())
    for _ in range(200):
        if keymaps().name == "de":
            break
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.15)
    task.cancel()
    await task

    assert keymaps().name == "de"
    assert loop_thread not in detect_threads
    assert not overlapped


def test_uncompilable_layout_types_as_us_and_says_why() -> None:
    def compile(_spec):
        raise KeymapUnavailable("libxkbcommon not found")

    keymaps = LayoutKeymaps("de", compile=compile)
    keymaps.refresh()
    assert keymaps() is US_KEYMAP
    assert keymaps.describe() == {
        "detected": "de", "source": "override", "keymap": "us", "error": "libxkbcommon not found",
    }


# Real layouts: set DECKD_LIBXKBCOMMON (and XKB_CONFIG_ROOT) where the library
# isn't on the loader path, e.g. a Mac with libxkbcommon from nix.


@pytest.fixture(scope="module")
def xkb() -> None:
    try:
        compile_xkb(LayoutSpec("us"))
    except KeymapUnavailable as exc:
        pytest.skip(str(exc))


def test_compiled_us_matches_the_built_in_table(xkb: None) -> None:
    compiled = compile_xkb(LayoutSpec("us"))
    for ch in string.printable:
        assert compiled.combo_for(ch) == US_KEYMAP.combo_for(ch), repr(ch)


def test_german_swaps_y_and_z_and_puts_at_on_altgr(xkb: None) -> None:
    de = compile_xkb(LayoutSpec("de"))
    assert de.combo_for("z") == [KEY_Y]
    assert de.combo_for("y") == [KEY_Z]
    assert de.combo_for("@") == [KEY_RIGHTALT, KEY_Q]
    assert de.combo_for("€") == [KEY_RIGHTALT, KEY_E]
    assert de.combo_for("<") == [KEY_102ND]


def test_french_azerty_swaps_letters_and_shifts_digits(xkb: None) -> None:
    fr = compile_xkb(LayoutSpec("fr"))
    assert fr.combo_for("a") == [KEY_Q]
    assert fr.combo_for("q") == [KEY_A]
    assert fr.combo_for("z") == [KEY_W]
    assert fr.combo_for("é") == [KEY_2]
    assert fr.combo_for("1") == [KEY_LEFTSHIFT, KEY_1]


def test_cyrillic_has_no_latin_letters(xkb: None) -> None:
    ru = compile_xkb(LayoutSpec("ru"))
    assert ru.combo_for("я") == [KEY_Z]
    assert ru.combo_for("z") is None


def test_dead_keys_are_skipped_for_a_key_that_types_the_character(xkb: None) -> None:
    intl = compile_xkb(LayoutSpec("us", "intl"))
    assert intl.combo_for("'") == [KEY_RIGHTALT, KEY_APOSTROPHE]


def test_unknown_layout_is_unavailable(xkb: None) -> None:
    with pytest.raises(KeymapUnavailable):
        compile_xkb(LayoutSpec("no-such-layout"))
