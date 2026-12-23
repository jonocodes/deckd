from __future__ import annotations

import pytest

from deckd.decks import (
    DeckStore,
    Deck,
    Widget,
    _humanize_identity,
    icon_for_window,
    label_for_window,
    load_decks,
)
from deckd.platform import WindowInfo


def _window(
    *,
    window_id: str = "win1",
    wm_class: str | None = "xterm",
    app_name: str | None = None,
    gtk_application_id: str | None = None,
    sandboxed_app_id: str | None = None,
    title: str | None = "bash",
    workspace: int | None = 0,
    minimized: bool = False,
) -> WindowInfo:
    return WindowInfo(
        window_id=window_id,
        wm_class=wm_class,
        app_name=app_name,
        gtk_application_id=gtk_application_id,
        sandboxed_app_id=sandboxed_app_id,
        title=title,
        workspace=workspace,
        minimized=minimized,
    )


def _deck_store_with(
    *decks: Deck,
) -> DeckStore:
    """Add a default deck (``resolve_deck`` falls back to it) and fill ids
    from ``match[0]`` the way ``load_decks`` would."""
    has_default = any("default" in l.match for l in decks)
    full: list[Deck] = []
    for deck in decks:
        if not deck.id and deck.match:
            deck.id = deck.match[0]
        full.append(deck)
    if not has_default:
        full.append(
            Deck(
                match=["default"],
                widgets=[Widget(id="noop", kind="blank")],
            )
        )
    return DeckStore(full, source_paths={})


def test_label_for_window_identity_match_uses_display_name() -> None:
    store = _deck_store_with(
        Deck(
            match=["xterm"],
            display_name="Terminal",
            widgets=[Widget(id="noop", kind="blank")],
        )
    )
    win = _window(wm_class="xterm", title="bash")
    assert label_for_window(store, win) == "Terminal"


def test_label_for_window_identity_match_falls_back_to_deck_id() -> None:
    store = _deck_store_with(
        Deck(
            match=["xterm"],
            widgets=[Widget(id="noop", kind="blank")],
        )
    )
    win = _window(wm_class="xterm")
    assert label_for_window(store, win) == "Xterm"


@pytest.mark.parametrize(
    ("identity", "expected"),
    [
        ("org.gnome.TextEditor", "Text Editor"),
        ("com.gexperts.Tilix", "Tilix"),
        ("VLC", "VLC"),
        ("VLCMediaPlayer", "VLC Media Player"),
        ("thunderbird", "Thunderbird"),
        ("firefox-esr", "Firefox Esr"),
        ("my_app", "My App"),
        ("org.telegram.desktop", "Telegram"),
    ],
)
def test_humanize_identity(identity: str, expected: str) -> None:
    assert _humanize_identity(identity) == expected


def test_label_for_window_app_name_wins_over_identity_fallback() -> None:
    store = _deck_store_with(Deck(match=["firefox"], widgets=[Widget(id="noop", kind="blank")]))
    win = _window(wm_class="org.gnome.TextEditor", app_name="Text Editor")
    assert label_for_window(store, win) == "Text Editor"


def test_label_for_window_title_match_wins_over_identity() -> None:
    store = _deck_store_with(
        Deck(
            match=["xterm"],
            display_name="Terminal",
            widgets=[Widget(id="noop", kind="blank")],
        ),
        Deck(
            match=["title:*YouTube*"],
            display_name="YouTube",
            widgets=[Widget(id="noop", kind="blank")],
        ),
    )
    win = _window(wm_class="xterm", title="YouTube — Watch")
    assert label_for_window(store, win) == "YouTube"


def test_label_for_window_default_fallback_returns_wm_class() -> None:
    store = _deck_store_with(
        Deck(
            match=["firefox"],
            display_name="Firefox",
            widgets=[Widget(id="noop", kind="blank")],
        ),
    )
    win = _window(wm_class="xterm")
    assert label_for_window(store, win) == "Xterm"


def test_label_for_window_falls_back_to_gtk_app_id() -> None:
    store = _deck_store_with(
        Deck(
            match=["firefox"],
            display_name="Firefox",
            widgets=[Widget(id="noop", kind="blank")],
        ),
    )
    win = _window(wm_class=None, gtk_application_id="com.gexperts.Tilix")
    assert label_for_window(store, win) == "Tilix"


def test_label_for_window_falls_back_to_sandboxed_app_id() -> None:
    store = _deck_store_with(
        Deck(
            match=["firefox"],
            display_name="Firefox",
            widgets=[Widget(id="noop", kind="blank")],
        ),
    )
    win = _window(
        wm_class=None,
        gtk_application_id=None,
        sandboxed_app_id="org.flathub.Firefox",
    )
    assert label_for_window(store, win) == "Firefox"


def test_label_for_window_falls_back_to_title() -> None:
    store = _deck_store_with(
        Deck(
            match=["firefox"],
            display_name="Firefox",
            widgets=[Widget(id="noop", kind="blank")],
        ),
    )
    win = _window(wm_class=None, gtk_application_id=None, sandboxed_app_id=None, title="some-window")
    assert label_for_window(store, win) == "some-window"


def test_label_for_window_returns_unknown_when_all_blank() -> None:
    store = _deck_store_with(
        Deck(
            match=["firefox"],
            display_name="Firefox",
            widgets=[Widget(id="noop", kind="blank")],
        ),
    )
    win = _window(wm_class=None, gtk_application_id=None, sandboxed_app_id=None, title=None)
    assert label_for_window(store, win) == "unknown"


def test_icon_for_window_carries_matched_deck_icon() -> None:
    store = _deck_store_with(
        Deck(
            match=["firefox"],
            display_name="Firefox",
            icon={"source": "simple-icons", "name": "firefox"},
            widgets=[Widget(id="noop", kind="blank")],
        ),
    )
    win = _window(wm_class="firefox")
    icon = icon_for_window(store, win)
    assert icon is not None
    assert icon.source == "simple-icons"
    assert icon.name == "firefox"


def test_row_matches_deck_when_enumeration_identity_differs_only_in_case() -> None:
    store = _deck_store_with(
        Deck(
            match=["firefox"],
            display_name="Firefox",
            icon={"source": "simple-icons", "name": "firefox"},
            widgets=[Widget(id="noop", kind="blank")],
        ),
    )
    win = _window(wm_class="Firefox", app_name="Firefox")
    assert label_for_window(store, win) == "Firefox"
    icon = icon_for_window(store, win)
    assert icon is not None
    assert (icon.source, icon.name) == ("simple-icons", "firefox")


def test_icon_for_window_returns_none_on_default_fallback() -> None:
    """No generic glyph: it would make unmatched windows look alike."""
    store = _deck_store_with(
        Deck(
            match=["firefox"],
            display_name="Firefox",
            icon={"source": "simple-icons", "name": "firefox"},
            widgets=[Widget(id="noop", kind="blank")],
        ),
    )
    win = _window(wm_class="xterm")
    assert icon_for_window(store, win) is None


def test_label_for_window_re_derives_after_deck_reload(tmp_path) -> None:
    store_path = tmp_path / "decks"
    store_path.mkdir()
    (store_path / "default.yaml").write_text(
        "match: [default]\nwidgets:\n  - id: x\n    kind: blank\n"
    )
    (store_path / "xterm.yaml").write_text(
        'match: [xterm]\ndisplay_name: Old Terminal\nwidgets:\n  - id: x\n    kind: blank\n'
    )
    store = load_decks(store_path)
    win = _window(wm_class="xterm")
    assert label_for_window(store, win) == "Old Terminal"

    (store_path / "xterm.yaml").write_text(
        'match: [xterm]\ndisplay_name: New Terminal\nwidgets:\n  - id: x\n    kind: blank\n'
    )
    store = load_decks(store_path)
    assert label_for_window(store, win) == "New Terminal"


def test_icon_for_window_re_derives_after_deck_reload(tmp_path) -> None:
    store_path = tmp_path / "decks"
    store_path.mkdir()
    (store_path / "default.yaml").write_text(
        "match: [default]\nwidgets:\n  - id: x\n    kind: blank\n"
    )
    (store_path / "xterm.yaml").write_text(
        'match: [xterm]\nwidgets:\n  - id: x\n    kind: blank\n'
    )
    store = load_decks(store_path)
    win = _window(wm_class="xterm")
    assert icon_for_window(store, win) is None

    (store_path / "xterm.yaml").write_text(
        'match: [xterm]\n'
        'icon:\n'
        '  source: lucide\n'
        '  name: terminal\n'
        'widgets:\n  - id: x\n    kind: blank\n'
    )
    store = load_decks(store_path)
    icon = icon_for_window(store, win)
    assert icon is not None
    assert icon.source == "lucide"
    assert icon.name == "terminal"


@pytest.mark.parametrize(
    "kwargs,expected",
    [
        ({"wm_class": "firefox"}, "Firefox"),  # identity match wins
        ({"wm_class": "unknown-app"}, "Unknown App"),  # default fallback
        ({"title": "YouTube — Watch", "wm_class": "firefox"}, "Firefox"),  # identity vs no-title deck
    ],
)
def test_label_for_window_parametrized(kwargs, expected) -> None:
    store = _deck_store_with(
        Deck(
            match=["firefox"],
            display_name="Firefox",
            widgets=[Widget(id="noop", kind="blank")],
        ),
    )
    win = _window(**kwargs)
    assert label_for_window(store, win) == expected
