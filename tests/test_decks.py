from __future__ import annotations

from pathlib import Path

import pytest

from deckd.decks import Deck, DeckLoadError, Widget, load_deck, load_decks, resolve_deck
from deckd.platform import AppInfo


def _write(tmp: Path, name: str, body: str) -> Path:
    p = tmp / name
    p.write_text(body)
    return p


FIREFOX_DECK = """
match:
  - firefox
widgets:
  - id: back
    kind: button
    label: Back
    action:
      key: "alt+Left"
"""

TERMINAL_DECK = """
match:
  - org.gnome.Console
widgets:
  - id: new-tab
    kind: button
    label: New tab
    action:
      key: "ctrl+shift+t"
"""

DEFAULT_DECK = """
match:
  - default
widgets:
  - id: home
    kind: button
    label: Home
    action:
      shell: "xdg-open https://example.com"
"""

UNMATCHED_DECK = """
match: []
widgets:
  - id: orphan
    kind: button
    label: Orphan
"""




def test_media_schema_accepts_typed_controls_and_volume_fallback_actions() -> None:
    widget = Widget.model_validate(
        {
            "id": "media",
            "kind": "media",
            "controls": ["play", "volume"],
            "volume_up_action": {"key": "volumeup"},
            "volume_down_action": {"key": "volumedown"},
        }
    )
    assert widget.controls == ["play", "volume"]


def test_raise_action_round_trips_from_yaml_shape() -> None:
    widget = Widget.model_validate(
        {"id": "raise", "kind": "button", "action": {"raise": "org.mozilla.firefox"}}
    )
    assert widget.action is not None
    assert widget.action.raise_ == "org.mozilla.firefox"
    assert widget.action.model_dump(by_alias=True)["raise"] == "org.mozilla.firefox"


@pytest.mark.parametrize("controls", [[], ["play", "play"], ["unknown"]])
def test_media_schema_rejects_invalid_controls(controls: list[str]) -> None:
    with pytest.raises(ValueError):
        Widget.model_validate({"id": "media", "kind": "media", "controls": controls})


def test_media_schema_rejects_empty_password_ref() -> None:
    with pytest.raises(ValueError):
        Widget.model_validate(
            {"id": "media", "kind": "media", "media_http": {"password_ref": ""}}
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("controls", ["play"]),
        ("media_http", {}),
        ("art_source", ["vlc"]),
        ("previous_action", {"key": "left"}),
        ("next_action", {"key": "right"}),
        ("volume_up_action", {"key": "volumeup"}),
        ("volume_down_action", {"key": "volumedown"}),
    ],
)
def test_media_only_fields_rejected_on_other_widgets(field: str, value: object) -> None:
    with pytest.raises(ValueError, match="media-only"):
        Widget.model_validate({"id": "button", "kind": "button", field: value})


def test_widget_size_defaults_to_none() -> None:
    w = Widget.model_validate({"id": "b", "kind": "button"})
    assert w.size is None
    assert not hasattr(w, "grid")


@pytest.mark.parametrize("size", [[2, 1], [1, 3], "full"])
def test_widget_accepts_valid_size(size: object) -> None:
    w = Widget.model_validate({"id": "b", "kind": "button", "size": size})
    assert w.size == size


@pytest.mark.parametrize("size", [[0, 1], [1, -2], [1], [1, 2, 3], "big"])
def test_widget_rejects_bad_size(size: object) -> None:
    with pytest.raises(ValueError):
        Widget.model_validate({"id": "b", "kind": "button", "size": size})


def test_blank_widget_accepts_only_size() -> None:
    blank = Widget.model_validate({"id": "gap", "kind": "blank", "size": [2, 1]})
    assert blank.kind == "blank"
    assert blank.size == [2, 1]


@pytest.mark.parametrize(
    "field,value",
    [
        ("label", "x"),
        ("icon", {"source": "lucide", "name": "x"}),
        ("color", "#fff"),
        ("action", {"key": "a"}),
    ],
)
def test_blank_widget_rejects_content_fields(field: str, value: object) -> None:
    with pytest.raises(ValueError, match="blank"):
        Widget.model_validate({"id": "gap", "kind": "blank", field: value})


def test_deck_overflow_defaults_to_clip() -> None:
    """Under shrink-to-fit every widget is always visible, so the reader's minimum
    button size would never apply (ADR-0011)."""
    deck = Deck.model_validate({"match": ["x"], "widgets": []})
    assert deck.overflow == "clip"


def test_deck_accepts_shrink_to_fit_overflow() -> None:
    deck = Deck.model_validate(
        {"match": ["x"], "widgets": [], "overflow": "shrink-to-fit"}
    )
    assert deck.overflow == "shrink-to-fit"


def test_deck_rejects_unknown_overflow() -> None:
    with pytest.raises(ValueError):
        Deck.model_validate({"match": ["x"], "widgets": [], "overflow": "wrap"})




def test_load_decks_reads_all_yaml_files(tmp_path: Path) -> None:
    _write(tmp_path, "firefox.yaml", FIREFOX_DECK)
    _write(tmp_path, "default.yaml", DEFAULT_DECK)

    store = load_decks(tmp_path)

    names = {l.id for l in store.decks}
    assert "firefox" in names
    assert "default" in names
    assert len(store.decks) == 2


def test_load_decks_uses_match_token_as_deck_id(tmp_path: Path) -> None:
    _write(tmp_path, "firefox.yaml", FIREFOX_DECK)
    store = load_decks(tmp_path)
    assert "firefox" in store
    assert "nonexistent" not in store


def test_load_decks_tolerates_non_yaml_files(tmp_path: Path) -> None:
    _write(tmp_path, "firefox.yaml", FIREFOX_DECK)
    (tmp_path / "README.md").write_text("not a deck")
    (tmp_path / "notes.txt").write_text("not a deck")

    store = load_decks(tmp_path)
    assert len(store.decks) == 1


def test_load_decks_missing_directory_raises(tmp_path: Path) -> None:
    with pytest.raises(DeckLoadError):
        load_decks(tmp_path / "nope")


def test_resolve_matches_on_app_id(tmp_path: Path) -> None:
    _write(tmp_path, "firefox.yaml", FIREFOX_DECK)
    _write(tmp_path, "default.yaml", DEFAULT_DECK)
    store = load_decks(tmp_path)

    app = AppInfo(app_id="firefox", wm_class="firefox", title="YouTube")
    deck = resolve_deck(store, app)
    assert deck is store["firefox"]


def test_resolve_matches_on_wm_class_when_app_id_is_none(tmp_path: Path) -> None:
    _write(tmp_path, "firefox.yaml", FIREFOX_DECK)
    _write(tmp_path, "default.yaml", DEFAULT_DECK)
    store = load_decks(tmp_path)

    app = AppInfo(app_id=None, wm_class="firefox", title="YouTube")
    deck = resolve_deck(store, app)
    assert deck is store["firefox"]


def test_resolve_matches_identity_case_insensitively(tmp_path: Path) -> None:
    _write(tmp_path, "firefox.yaml", FIREFOX_DECK)
    _write(tmp_path, "default.yaml", DEFAULT_DECK)
    store = load_decks(tmp_path)

    app = AppInfo(app_id=None, wm_class="Firefox", title=None)
    assert resolve_deck(store, app) is store["firefox"]


def test_matches_identity_is_case_insensitive() -> None:
    deck = Deck(match=["firefox"])
    assert deck.matches_identity(AppInfo(app_id="Firefox", wm_class=None))
    assert deck.matches_identity(AppInfo(app_id=None, wm_class="FIREFOX"))
    assert not deck.matches_identity(AppInfo(app_id="chrome", wm_class=None))


def test_matches_identity_matches_reverse_dns_short_name() -> None:
    """KDE's ``resourceClass`` and GNOME's ``get_wm_class`` report ``org.kde.konsole``
    for Wayland-native windows."""
    deck = Deck(match=["konsole"])
    assert deck.matches_identity(AppInfo(app_id="org.kde.konsole", wm_class=None))
    assert deck.matches_identity(AppInfo(app_id=None, wm_class="org.kde.konsole"))


def test_matches_identity_reverse_dns_does_not_widen_short_token() -> None:
    deck = Deck(match=["firefox"])
    assert not deck.matches_identity(AppInfo(app_id="org.kde.dolphin", wm_class=None))
    assert not deck.matches_identity(AppInfo(app_id=None, wm_class="com.github.firefoxtools"))
    full = Deck(match=["org.gnome.Console"])
    assert full.matches_identity(AppInfo(app_id="org.gnome.Console", wm_class=None))
    assert not full.matches_identity(AppInfo(app_id="org.gnome.console2", wm_class=None))


def test_resolve_falls_back_to_default_deck(tmp_path: Path) -> None:
    _write(tmp_path, "firefox.yaml", FIREFOX_DECK)
    _write(tmp_path, "default.yaml", DEFAULT_DECK)
    store = load_decks(tmp_path)

    app = AppInfo(app_id="totally.unknown.app", wm_class=None, title=None)
    deck = resolve_deck(store, app)
    assert deck is store["default"]


def test_resolve_picks_specific_deck_over_default(tmp_path: Path) -> None:
    _write(tmp_path, "default.yaml", DEFAULT_DECK)
    _write(tmp_path, "terminal.yaml", TERMINAL_DECK)
    store = load_decks(tmp_path)

    app = AppInfo(app_id="org.gnome.Console", wm_class="org.gnome.Console")
    deck = resolve_deck(store, app)
    assert deck is store["terminal"]


def test_resolve_picks_first_matching_deck_in_load_order(tmp_path: Path) -> None:
    body_a = """
match:
  - firefox
widgets:
  - id: a
    kind: button
    label: a
"""
    body_b = """
match:
  - firefox
  - firefox-developer
widgets:
  - id: b
    kind: button
    label: b
"""
    _write(tmp_path, "01-firefox.yaml", body_a)
    _write(tmp_path, "02-firefox.yaml", body_b)
    _write(tmp_path, "default.yaml", DEFAULT_DECK)
    store = load_decks(tmp_path)

    app = AppInfo(app_id="firefox", wm_class="firefox")
    deck = resolve_deck(store, app)
    assert deck.id == "01-firefox"
    assert deck.widgets[0].id == "a"


def test_resolve_decks_without_match_list_never_resolve(tmp_path: Path) -> None:
    _write(tmp_path, "orphan.yaml", UNMATCHED_DECK)
    _write(tmp_path, "default.yaml", DEFAULT_DECK)
    store = load_decks(tmp_path)

    app = AppInfo(app_id="firefox", wm_class="firefox")
    deck = resolve_deck(store, app)
    assert deck is store["default"]


SITE_DECK = """
match:
  - "title:*- YouTube*"
widgets:
  - id: play
    kind: button
    label: Play
    action:
      key: "k"
"""


def test_resolve_matches_on_title_glob(tmp_path: Path) -> None:
    _write(tmp_path, "youtube.yaml", SITE_DECK)
    _write(tmp_path, "default.yaml", DEFAULT_DECK)
    store = load_decks(tmp_path)

    app = AppInfo(
        app_id="firefox",
        wm_class="firefox",
        title="Some Video - YouTube — Mozilla Firefox",
    )
    assert resolve_deck(store, app).id == "youtube"


def test_resolve_title_match_treats_any_whitespace_as_a_space(tmp_path: Path) -> None:
    # Sites put non-breaking spaces in <title> (tv.apple.com writes
    # "Apple\u00a0TV"); a deck author typing a plain space must still match.
    _write(tmp_path, "site.yaml", 'match:\n  - "title:*- Apple TV*"\nwidgets: []\n')
    _write(tmp_path, "default.yaml", DEFAULT_DECK)
    store = load_decks(tmp_path)

    app = AppInfo(app_id="firefox", wm_class="firefox", title="Dark Matter - Apple\u00a0TV")
    assert resolve_deck(store, app).id == "site"


def test_resolve_title_match_is_case_insensitive(tmp_path: Path) -> None:
    _write(tmp_path, "youtube.yaml", SITE_DECK)
    _write(tmp_path, "default.yaml", DEFAULT_DECK)
    store = load_decks(tmp_path)

    app = AppInfo(app_id="firefox", wm_class="firefox", title="clip - youtube")
    assert resolve_deck(store, app).id == "youtube"


def test_resolve_title_match_wins_over_generic_app_deck(tmp_path: Path) -> None:
    # firefox.yaml sorts before youtube.yaml, so without site-priority the
    # generic firefox deck would win first-match-wins.
    _write(tmp_path, "firefox.yaml", FIREFOX_DECK)
    _write(tmp_path, "youtube.yaml", SITE_DECK)
    _write(tmp_path, "default.yaml", DEFAULT_DECK)
    store = load_decks(tmp_path)

    app = AppInfo(
        app_id="firefox",
        wm_class="firefox",
        title="Some Video - YouTube — Mozilla Firefox",
    )
    assert resolve_deck(store, app).id == "youtube"


def test_resolve_falls_back_to_app_deck_when_title_does_not_match(
    tmp_path: Path,
) -> None:
    _write(tmp_path, "firefox.yaml", FIREFOX_DECK)
    _write(tmp_path, "youtube.yaml", SITE_DECK)
    _write(tmp_path, "default.yaml", DEFAULT_DECK)
    store = load_decks(tmp_path)

    app = AppInfo(app_id="firefox", wm_class="firefox", title="Hacker News")
    assert resolve_deck(store, app).id == "firefox"


def test_resolve_returns_default_when_app_id_is_unknown(tmp_path: Path) -> None:
    _write(tmp_path, "default.yaml", DEFAULT_DECK)
    store = load_decks(tmp_path)

    app = AppInfo(app_id=None, wm_class=None, title="some window")
    deck = resolve_deck(store, app)
    assert deck is store["default"]


def test_deck_id_is_first_match_token(tmp_path: Path) -> None:
    _write(tmp_path, "firefox.yaml", FIREFOX_DECK)
    store = load_decks(tmp_path)
    firefox = store["firefox"]
    assert firefox.id == "firefox"


def test_deck_id_is_first_match_token_for_multi_match(tmp_path: Path) -> None:
    body = """
match:
  - code
  - code-insiders
widgets:
  - id: ext
    kind: button
    label: ext
"""
    _write(tmp_path, "code.yaml", body)
    store = load_decks(tmp_path)
    assert "code" in store
    assert store["code"].id == "code"
    assert store["code"].match == ["code", "code-insiders"]


def test_resolve_id_maps_friendly_names_to_canonical_id(tmp_path: Path) -> None:
    """Backs the ``?deck=`` demo pin."""
    body = """
match:
  - com.gexperts.Tilix
  - Tilix
display_name: Tilix
widgets:
  - id: split
    kind: button
    label: split
"""
    _write(tmp_path, "tilix.yaml", body)
    store = load_decks(tmp_path)
    canonical = "tilix"
    assert store.resolve_id(canonical) == canonical
    assert store.resolve_id("com.gexperts.Tilix") == canonical
    assert store.resolve_id("tilix") == canonical
    assert store.resolve_id("Tilix") == canonical
    assert store.resolve_id("nonexistent") is None


def test_deck_defaults_jogstrip_enabled_to_true(tmp_path: Path) -> None:
    _write(tmp_path, "default.yaml", DEFAULT_DECK)
    store = load_decks(tmp_path)
    assert store["default"].jogstrip is True


def test_widget_color_field_round_trips(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "default.yaml",
        """
match:
  - default
widgets:
  - id: back
    kind: button
    label: Back
    color: "#1e3a8a"
    action:
      key: "alt+Left"
""",
    )
    store = load_decks(tmp_path)
    widget = store["default"].widgets[0]
    assert widget.color == "#1e3a8a"
    assert widget.model_dump()["color"] == "#1e3a8a"


def test_widget_color_defaults_to_none_when_omitted(tmp_path: Path) -> None:
    _write(tmp_path, "default.yaml", DEFAULT_DECK)
    store = load_decks(tmp_path)
    widget = store["default"].widgets[0]
    assert widget.color is None


def test_deck_with_jogstrip_false_parses(tmp_path: Path) -> None:
    body = """
match:
  - default
jogstrip: false
widgets:
  - id: home
    kind: button
    label: Home
"""
    _write(tmp_path, "default.yaml", body)
    store = load_decks(tmp_path)
    assert store["default"].jogstrip is False


# Badge fields are relayed to the client opaquely; the daemon never interprets them (ADR-0006/0007).
def test_deck_defaults_app_badge_fields_to_none(tmp_path: Path) -> None:
    _write(tmp_path, "default.yaml", DEFAULT_DECK)
    store = load_decks(tmp_path)
    deck = store["default"]
    assert deck.theme is None
    assert deck.icon is None
    assert deck.display_name is None


def test_deck_round_trips_app_badge_fields(tmp_path: Path) -> None:
    body = """
match:
  - firefox
display_name: Mozilla Firefox
theme: "#ff7139"
icon:
  source: simple-icons
  name: firefox
widgets:
  - id: back
    kind: button
    label: Back
"""
    _write(tmp_path, "firefox.yaml", body)
    store = load_decks(tmp_path)
    deck = store["firefox"]
    assert deck.display_name == "Mozilla Firefox"
    assert deck.theme == "#ff7139"
    assert deck.icon is not None
    assert deck.icon.source == "simple-icons"
    assert deck.icon.name == "firefox"
    dumped = deck.model_dump()
    assert dumped["display_name"] == "Mozilla Firefox"
    assert dumped["theme"] == "#ff7139"
    assert dumped["icon"] == {"source": "simple-icons", "name": "firefox"}


def test_deck_icon_validates_source_and_name_non_empty(tmp_path: Path) -> None:
    body = """
match:
  - firefox
icon:
  source: ""
  name: firefox
widgets:
  - id: back
    kind: button
"""
    _write(tmp_path, "firefox.yaml", body)
    with pytest.raises(DeckLoadError):
        load_decks(tmp_path)


def test_deck_rejects_unknown_top_level_field(tmp_path: Path) -> None:
    body = """
match:
  - default
themes: "#ff7139"
widgets:
  - id: home
    kind: button
"""
    _write(tmp_path, "default.yaml", body)
    with pytest.raises(DeckLoadError):
        load_decks(tmp_path)


def test_action_terminal_true_parses(tmp_path: Path) -> None:
    body = """
match:
  - default
widgets:
  - id: term
    kind: button
    action:
      terminal: true
"""
    _write(tmp_path, "default.yaml", body)
    store = load_decks(tmp_path)
    assert store.default().widgets[0].action.terminal is True


def test_action_terminal_string_rejected_with_guidance(tmp_path: Path) -> None:
    body = """
match:
  - default
widgets:
  - id: term
    kind: button
    action:
      terminal: "tilix"
"""
    _write(tmp_path, "default.yaml", body)
    with pytest.raises(DeckLoadError) as exc:
        load_decks(tmp_path)
    msg = str(exc.value)
    assert "terminal: true" in msg
    assert 'shell: "tilix"' in msg


def test_deck_load_error_names_deck_and_widget(tmp_path: Path) -> None:
    body = """
match:
  - firefox
widgets:
  - id: back
    kind: button
    action:
      key: "alt+Left"
  - id: broken
    kind: media
    controls: [bogus-control]
"""
    _write(tmp_path, "firefox.yaml", body)
    with pytest.raises(DeckLoadError) as exc:
        load_decks(tmp_path)
    err = exc.value
    assert err.deck == "firefox"
    assert err.widget == "broken"
    assert "controls" in str(err)


def test_deck_load_error_names_deck_from_display_name(tmp_path: Path) -> None:
    body = """
match:
  - firefox
display_name: Firefox
widgets:
  - id: broken
    kind: button
    action:
      nope: true
"""
    _write(tmp_path, "firefox.yaml", body)
    with pytest.raises(DeckLoadError) as exc:
        load_decks(tmp_path)
    assert exc.value.deck == "Firefox"
    assert exc.value.widget == "broken"


def test_deck_load_error_finds_duplicate_widget_id(tmp_path: Path) -> None:
    """The model-level duplicate-id error has no ``loc`` to read the id from."""
    body = """
match:
  - default
widgets:
  - id: back
    kind: button
  - id: back
    kind: button
"""
    _write(tmp_path, "default.yaml", body)
    with pytest.raises(DeckLoadError) as exc:
        load_decks(tmp_path)
    assert exc.value.widget == "back"


def test_yaml_syntax_error_is_a_structured_load_error(tmp_path: Path) -> None:
    """Otherwise a YAML error silently keeps the last-good deck live."""
    _write(tmp_path, "default.yaml", "match: [default\nwidgets: []\n")
    with pytest.raises(DeckLoadError) as exc:
        load_decks(tmp_path)
    assert exc.value.deck == "default"
    assert exc.value.widget is None


# Overlay entries load first, so they shadow same-id base entries.
def test_overlay_dir_is_optional(tmp_path: Path) -> None:
    _write(tmp_path, "default.yaml", DEFAULT_DECK)
    store = load_decks(tmp_path)
    assert "default" in store


def test_missing_overlay_dir_is_fine(tmp_path: Path) -> None:
    _write(tmp_path, "default.yaml", DEFAULT_DECK)
    overlay = tmp_path / "does-not-exist"
    store = load_decks(tmp_path, overlay)
    assert "default" in store


def test_overlay_replaces_same_id_base_entry(tmp_path: Path) -> None:
    base = tmp_path / "base"
    overlay = tmp_path / "overlay"
    base.mkdir()
    overlay.mkdir()
    _write(base, "firefox.yaml", FIREFOX_DECK)
    _write(
        overlay,
        "firefox.yaml",
        """
match:
  - firefox
widgets:
  - id: new-tab
    kind: button
    label: New tab
    action:
      key: "super+t"
""",
    )
    _write(base, "default.yaml", DEFAULT_DECK)

    store = load_decks(base, overlay)
    firefox_decks = [l for l in store.decks if l.id == "firefox"]
    assert len(firefox_decks) == 1
    assert firefox_decks[0].widgets[0].action.key == "super+t"


def test_overlay_wins_on_match_conflict_with_different_filename(tmp_path: Path) -> None:
    base = tmp_path / "base"
    overlay = tmp_path / "overlay"
    base.mkdir()
    overlay.mkdir()
    _write(base, "firefox.yaml", FIREFOX_DECK)
    _write(
        overlay,
        "macos-firefox.yaml",
        """
match:
  - firefox
widgets:
  - id: new-tab
    kind: button
    label: New tab
    action:
      key: "super+t"
""",
    )

    store = load_decks(base, overlay)
    app = AppInfo(app_id="firefox", wm_class="firefox")
    deck = resolve_deck(store, app)
    assert deck.widgets[0].action.key == "super+t"


def test_overlay_can_add_new_decks(tmp_path: Path) -> None:
    base = tmp_path / "base"
    overlay = tmp_path / "overlay"
    base.mkdir()
    overlay.mkdir()
    _write(base, "default.yaml", DEFAULT_DECK)
    _write(overlay, "safari.yaml", """
match:
  - Safari
widgets:
  - id: new-tab
    kind: button
    label: New tab
    action:
      key: "super+t"
""")

    store = load_decks(base, overlay)
    assert "safari" in store
    assert "default" in store


def test_overlay_dir_for_darwin(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("deckd.__main__.sys.platform", "darwin")
    from deckd.__main__ import _overlay_dir_for

    base = tmp_path / "decks"
    assert _overlay_dir_for(base) == tmp_path / "decks.macos"


def test_overlay_dir_for_linux(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("deckd.__main__.sys.platform", "linux")
    from deckd.__main__ import _overlay_dir_for

    base = tmp_path / "decks"
    assert _overlay_dir_for(base) == tmp_path / "decks.linux"


def test_overlay_dir_for_unknown_platform_defaults_to_linux(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("deckd.__main__.sys.platform", "freebsd")
    from deckd.__main__ import _overlay_dir_for

    base = tmp_path / "decks"
    assert _overlay_dir_for(base) == tmp_path / "decks.linux"


def test_overlay_dir_preserves_arbitrary_base_name(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("deckd.__main__.sys.platform", "darwin")
    from deckd.__main__ import _overlay_dir_for

    base = tmp_path / "my-configs" / "deckd-decks"
    base.parent.mkdir()
    assert _overlay_dir_for(base) == base.parent / "deckd-decks.macos"


# Server tests use tests/fixtures/decks; this is what catches a broken shipping deck.
REPO_DECKS_DIR = Path(__file__).parent.parent / "decks"


def test_shipping_decks_load_and_resolve_default() -> None:
    store = load_decks(REPO_DECKS_DIR)
    default = store.default()
    assert default.widgets, "shipping default.yaml has no widgets"


def test_shipping_gmail_deck_claims_a_gmail_tab() -> None:
    # Gmail titles end "… - Gmail"; the site deck must beat the Firefox deck.
    store = load_decks(REPO_DECKS_DIR)
    app = AppInfo(
        app_id="firefox",
        wm_class="firefox",
        title="Inbox (3) - you@gmail.com - Gmail — Mozilla Firefox",
    )
    assert resolve_deck(store, app).display_name == "Gmail"


# Titles below are real <title>s fetched from each site (2026-12), wrapped
# in a browser's window-title suffix the way a focus backend reports them.
# Apple's titles start with an invisible U+200E left-to-right mark and
# write "Apple\u00a0TV" with a non-breaking space (seen live in Firefox).
@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Prime Video: Wildwood — Mozilla Firefox", "Prime Video"),
        (
            "Prime Video: Watch movies, TV shows, sports, and live TV - Google Chrome",
            "Prime Video",
        ),
        ("Frozen | Watch on Disney+ — Mozilla Firefox", "Disney+"),
        (
            "The Santa Clauses | Watch Full Episodes | Disney+ — Mozilla Firefox",
            "Disney+",
        ),
        ("\u200eWatch Severance - Show - Apple\u00a0TV — Mozilla Firefox", "Apple TV"),
        ("\u200eWatch Dark Matter - Apple\u00a0TV — Mozilla Firefox", "Apple TV"),
        ("\u200e12 Monkeys - Apple\u00a0TV - Google Chrome", "Apple TV"),
        ("\u200eBrowse Apple\u00a0TV Shows and Movies — Mozilla Firefox", "Apple TV"),
    ],
)
def test_shipping_streaming_decks_claim_their_site(title: str, expected: str) -> None:
    store = load_decks(REPO_DECKS_DIR)
    app = AppInfo(app_id="firefox", wm_class="firefox", title=title)
    assert resolve_deck(store, app).display_name == expected


# Each streaming deck is pinned to the keys its web player actually handles.
# Sources: Amazon's "Keyboard Shortcuts on Prime Video" help page; Disney+'s
# player key map (baseKeyCombinations in its app bundle); tv.apple.com's
# <VideoPlayerKeyboardControls>, which switches on only Space, Left/Right,
# "f" and Escape — live-confirmed: "m" did nothing there and "f" only enters
# fullscreen, so Escape needs its own button to get back out.
@pytest.mark.parametrize(
    ("display_name", "keys"),
    [
        ("Prime Video", {"space", "m", "f", "left", "right", "c"}),
        ("Disney+", {"space", "m", "f", "left", "right", "c"}),
        ("Apple TV", {"space", "left", "right", "f", "escape"}),
    ],
)
def test_shipping_streaming_deck_keys(display_name: str, keys: set[str]) -> None:
    store = load_decks(REPO_DECKS_DIR)
    deck = next(d for d in store.decks if d.display_name == display_name)
    sent = {w.action.key for w in deck.widgets if w.action and w.action.key}
    assert sent == keys


REPO_MACOS_OVERLAY_DIR = Path(__file__).parent.parent / "decks.macos"


# How GIMP identifies itself to each focus backend: GIMP 3's wm_class, the
# Flatpak app id (desktop file name), macOS process names (GIMP 3 and 2.10),
# and GIMP 2.10's wm_class.
@pytest.mark.parametrize(
    ("app_id", "wm_class"),
    [
        ("gimp", "gimp"),
        ("org.gimp.GIMP", "gimp"),
        ("GIMP", None),
        ("GIMP-2.10", None),
        (None, "gimp-2.10"),
    ],
)
@pytest.mark.parametrize("overlay", [None, REPO_MACOS_OVERLAY_DIR])
def test_shipping_gimp_deck_claims_every_gimp_identity(
    app_id: str | None, wm_class: str | None, overlay: Path | None
) -> None:
    store = load_decks(REPO_DECKS_DIR, overlay)
    app = AppInfo(app_id=app_id, wm_class=wm_class, title="[Untitled]-1.0 (RGB color 8-bit) – GIMP")
    assert resolve_deck(store, app).display_name == "GIMP"


def test_gimp_deck_serves_macos_without_a_copy() -> None:
    # GIMP binds <Primary> to Ctrl on Linux and Cmd on macOS, matching primary+,
    # so one deck covers both.
    deck = load_deck(REPO_DECKS_DIR / "gimp.yaml")
    keys = [w.action.key for w in deck.widgets if w.action and w.action.key]
    assert any(k.startswith("primary+") for k in keys)
    assert not any(m in k for k in keys for m in ("ctrl", "super", "meta"))
    assert not (REPO_MACOS_OVERLAY_DIR / "gimp.yaml").exists()


def test_macos_firefox_deck_differs_only_in_back_and_forward() -> None:
    # The overlay replaces the whole deck, so the Mac copy must carry
    # everything. Only back/forward really differ (alt+arrow vs Cmd+[ ]);
    # the rest is primary+ in both, so pin the copies together.
    linux = {w.id: w for w in load_deck(REPO_DECKS_DIR / "firefox.yaml").widgets}
    mac = {w.id: w for w in load_deck(REPO_MACOS_OVERLAY_DIR / "firefox.yaml").widgets}
    assert linux.keys() == mac.keys()
    differ = {i for i in linux if linux[i] != mac[i]}
    assert differ == {"back", "forward"}


def test_shipping_apple_tv_deck_ignores_articles_about_apple_tv() -> None:
    # A bare "*Apple TV*" glob would hijack any page that mentions it.
    store = load_decks(REPO_DECKS_DIR)
    app = AppInfo(
        app_id="firefox",
        wm_class="firefox",
        title="Apple TV 4K review: still the best streamer — Mozilla Firefox",
    )
    assert resolve_deck(store, app).display_name != "Apple TV"


def test_action_url_parses(tmp_path: Path) -> None:
    body = """
match:
  - default
widgets:
  - id: url-btn
    kind: button
    action:
      url: "https://example.com"
"""
    _write(tmp_path, "default.yaml", body)
    store = load_decks(tmp_path)
    assert store.default().widgets[0].action.url == "https://example.com"


def test_action_url_rejects_unknown_scheme(tmp_path: Path) -> None:
    body = """
match:
  - default
widgets:
  - id: url-btn
    kind: button
    action:
      url: "ftp://example.com"
"""
    _write(tmp_path, "default.yaml", body)
    with pytest.raises(DeckLoadError):
        load_decks(tmp_path)


def test_action_url_accepts_file_scheme(tmp_path: Path) -> None:
    body = """
match:
  - default
widgets:
  - id: url-btn
    kind: button
    action:
      url: "file:///tmp/test.html"
"""
    _write(tmp_path, "default.yaml", body)
    store = load_decks(tmp_path)
    assert store.default().widgets[0].action.url == "file:///tmp/test.html"


def test_action_text_simulate_mode_parses(tmp_path: Path) -> None:
    body = """
match:
  - default
widgets:
  - id: text-btn
    kind: button
    action:
      text: "hello"
      text_mode: simulate
"""
    _write(tmp_path, "default.yaml", body)
    store = load_decks(tmp_path)
    a = store.default().widgets[0].action
    assert a.text == "hello"
    assert a.text_mode == "simulate"


def test_action_text_paste_mode_parses(tmp_path: Path) -> None:
    body = """
match:
  - default
widgets:
  - id: text-btn
    kind: button
    action:
      text: "hello world"
      text_mode: paste
"""
    _write(tmp_path, "default.yaml", body)
    store = load_decks(tmp_path)
    a = store.default().widgets[0].action
    assert a.text == "hello world"
    assert a.text_mode == "paste"
    assert a.restore_clipboard is True


def test_action_text_defaults_to_simulate(tmp_path: Path) -> None:
    """``None`` is treated as simulate."""
    body = """
match:
  - default
widgets:
  - id: text-btn
    kind: button
    action:
      text: "hello"
"""
    _write(tmp_path, "default.yaml", body)
    store = load_decks(tmp_path)
    a = store.default().widgets[0].action
    assert a.text == "hello"
    assert a.text_mode is None


def test_action_text_rejects_empty_string(tmp_path: Path) -> None:
    body = """
match:
  - default
widgets:
  - id: text-btn
    kind: button
    action:
      text: ""
"""
    _write(tmp_path, "default.yaml", body)
    with pytest.raises(DeckLoadError):
        load_decks(tmp_path)


def test_deck_load_error_is_an_ordinary_exception() -> None:
    """A ``SystemExit`` raised inside a task or request handler would stop the event loop."""
    assert issubclass(DeckLoadError, Exception)
    assert not issubclass(DeckLoadError, SystemExit)


def test_missing_decks_dir_is_a_deck_load_error(tmp_path: Path) -> None:
    with pytest.raises(DeckLoadError, match="decks directory not found"):
        load_decks(tmp_path / "nope")


@pytest.mark.parametrize("broken", ["missing-dir", "invalid-yaml"])
def test_cli_reports_a_deck_load_error_and_exits_1(tmp_path: Path, broken: str) -> None:
    import os
    import subprocess
    import sys

    decks = tmp_path / "decks"
    if broken == "invalid-yaml":
        decks.mkdir()
        (decks / "default.yaml").write_text("match: [default]\nwidgets:\n  - kind: nonsense\n")
    env = {
        **os.environ,
        "PYTHONPATH": str(Path(__file__).parent.parent / "daemon"),
        "DECKD_FAKE_INPUT": "1",
    }
    proc = subprocess.run(
        [sys.executable, "-m", "deckd", "--decks-dir", str(decks), "--no-auth",
         "--no-focus", "--no-overlay", "--port", "0"],
        capture_output=True, text=True, env=env, timeout=60,
    )
    assert proc.returncode == 1
    assert "Traceback" not in proc.stderr
    expected = "decks directory not found" if broken == "missing-dir" else "invalid deck YAML"
    assert expected in proc.stderr
