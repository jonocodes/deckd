"""``FocusState``: which deck each session sees, driven directly with no server."""

from __future__ import annotations

from deckd.decks import Deck, DeckLoadError, DeckStore
from deckd.focus import FocusState
from deckd.platform import AppInfo


def _deck(deck_id: str, match: list[str], *widget_ids: str) -> Deck:
    return Deck.model_validate(
        {
            "id": deck_id,
            "match": match,
            "widgets": [{"id": w, "kind": "button", "action": {"key": "a"}} for w in widget_ids],
        }
    )


def _store(*decks: Deck) -> DeckStore:
    return DeckStore([_deck("default", ["default"], "home"), *decks])


FIREFOX = _deck("firefox", ["firefox"], "back")
YOUTUBE = _deck("youtube", ["title:*YouTube*"], "play")
MPRIS = _deck("mpris", [], "players")


def _state(*decks: Deck, port: int = 8765) -> FocusState:
    return FocusState(_store(*decks), own_port=lambda: port)


def _app(app_id: str, title: str | None = None) -> AppInfo:
    return AppInfo(app_id=app_id, wm_class=None, title=title)


def test_starts_on_the_default_deck() -> None:
    state = _state(FIREFOX)
    assert state.app_id == "default"
    assert state.is_default
    assert state.view_for().deck.id == "default"


def test_focus_switches_once_per_change() -> None:
    state = _state(FIREFOX)
    assert state.focus(_app("firefox")) is True
    assert state.deck.id == "firefox"
    assert not state.is_default
    assert state.focus(_app("firefox", title="another tab")) is False


def test_focusing_the_deckd_window_holds_the_deck() -> None:
    state = _state(FIREFOX)
    state.focus(_app("firefox"))
    assert state.focus(_app("kitty", title="deckd")) is False
    assert state.deckd_window_focused
    assert state.deck.id == "firefox"
    assert state.last_focus is not None and state.last_focus.title == "deckd"
    state.focus(_app("kitty"))
    assert not state.deckd_window_focused
    assert state.deck.id == "default"


def test_own_port_is_read_on_every_focus_event() -> None:
    port = 0
    state = FocusState(_store(FIREFOX), own_port=lambda: port)
    state.focus(_app("firefox", title="127.0.0.1:41000"))
    assert not state.deckd_window_focused
    port = 41000
    state.focus(_app("firefox", title="127.0.0.1:41000"))
    assert state.deckd_window_focused


def test_override_holds_until_the_next_genuine_focus_change() -> None:
    state = _state(FIREFOX)
    state.override("firefox", FIREFOX)
    assert state.app_id == "firefox"
    assert not state.is_default
    state.focus(_app("kitty", title="deckd"))
    assert state.app_id == "firefox"
    assert state.focus(_app("kitty")) is True
    assert state.app_id == "default"


def test_reload_falls_back_to_default_when_the_focus_deck_is_gone() -> None:
    state = _state(FIREFOX)
    state.focus(_app("firefox"))
    state.replace_decks(_store())
    assert state.app_id == "default"
    assert state.is_default


def test_reload_rebinds_the_focus_deck_to_the_new_store() -> None:
    state = _state(FIREFOX)
    state.focus(_app("firefox"))
    edited = _deck("firefox", ["firefox"], "back", "forward")
    state.replace_decks(_store(edited))
    assert state.deck is edited


def test_failed_reload_empties_the_grid_and_names_the_culprit() -> None:
    state = _state(FIREFOX)
    state.reload_failed(DeckLoadError("bad yaml", deck="firefox", widget="back"))
    view = state.view_for()
    assert view.rendered is None
    msg = view.message()
    assert msg.widgets == []
    assert (msg.error, msg.error_deck, msg.error_widget) == ("bad yaml", "firefox", "back")


def test_a_good_reload_clears_the_error() -> None:
    state = _state(FIREFOX)
    state.reload_failed(DeckLoadError("bad yaml"))
    state.replace_decks(_store(FIREFOX))
    assert state.error is None
    assert state.view_for().rendered is not None


def test_a_pinned_session_resolves_its_own_deck_and_skips_the_error() -> None:
    state = _state(FIREFOX, MPRIS)
    state.reload_failed(DeckLoadError("bad yaml"))
    view = state.view_for(demo_pin="firefox")
    assert (view.deck.id, view.app_id) == ("firefox", "firefox")
    assert view.error is None
    assert view.rendered is FIREFOX
    assert not view.is_default


def test_the_view_pin_wins_over_the_demo_pin() -> None:
    state = _state(FIREFOX, MPRIS)
    view = state.view_for(view="mpris", demo_pin="firefox")
    assert view.deck.id == "mpris"
    assert view.message().view == "mpris"


def test_a_removed_view_keeps_the_focus_deck_and_reports_it() -> None:
    state = _state(FIREFOX)
    state.focus(_app("firefox"))
    view = state.view_for(view="mpris")
    assert view.deck.id == "firefox"
    msg = view.message()
    assert msg.error == "view not found"
    assert [w["id"] for w in msg.widgets] == ["back"]


def test_a_pin_never_reports_the_default_fallback() -> None:
    state = _state(FIREFOX)
    assert state.view_for().is_default
    assert not state.view_for(demo_pin="nope").is_default


def test_rename_follows_the_focus_deck() -> None:
    state = _state(FIREFOX)
    state.focus(_app("firefox"))
    state.rename("firefox", "browser")
    assert state.app_id == "browser"
    state.rename("other", "x")
    assert state.app_id == "browser"


def test_web_app_only_for_a_title_match_in_a_browser() -> None:
    state = _state(YOUTUBE)
    state.focus(_app("firefox", title="Cats - YouTube"))
    assert state.view_for().message().web_app is True
    assert state.view_for(demo_pin="default").message().web_app is False


WL_CLIPBOARD = AppInfo(
    app_id=None, wm_class="io.github.bugaevc.wl-clipboard", title="wl-clipboard", pid=479287
)


def test_a_wl_clipboard_helper_surface_is_not_a_focus_change() -> None:
    """Without data-control (Mutter), every wl-copy/wl-paste maps a surface
    that takes focus for a few milliseconds."""
    state = _state(FIREFOX)
    firefox = _app("firefox")
    state.focus(firefox)
    assert state.focus(WL_CLIPBOARD) is False
    assert state.deck.id == "firefox"
    assert state.last_focus is firefox
    assert state.focus(firefox) is False
    assert state.focus(_app("kitty")) is True
    assert state.deck.id == "default"


def test_a_wl_clipboard_helper_leaves_the_deckd_window_hold_alone() -> None:
    state = _state(FIREFOX)
    state.focus(_app("firefox"))
    state.focus(_app("kitty", title="deckd"))
    state.focus(WL_CLIPBOARD)
    assert state.deckd_window_focused
    assert state.deck.id == "firefox"
