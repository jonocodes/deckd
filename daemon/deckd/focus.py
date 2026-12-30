"""Which deck each session sees: the focus-driven deck, the session's pins,
and the last deck-load error. Pure state with no I/O, so every rule here is
testable without a server or an event loop."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable

from . import protocol as p
from .decks import Deck, DeckLoadError, DeckStore, resolve_deck

if TYPE_CHECKING:
    from .platform import AppInfo

DEFAULT_APP_ID = "default"

# wl-clipboard's stand-in surface on compositors without data-control (Mutter).
_HELPER_SURFACE_IDS = frozenset({"io.github.bugaevc.wl-clipboard"})


def is_helper_surface(app: "AppInfo") -> bool:
    """True if ``app`` is a helper surface that grabs focus for a few milliseconds, not an app switch."""
    return bool({app.app_id, app.wm_class} & _HELPER_SURFACE_IDS)


def is_deckd_window(app: "AppInfo", port: int | None) -> bool:
    """True if ``app`` is the deckd client itself, whose focus must not switch decks.

    Matches the daemon's port in the title, or an exact ``deckd`` title so a
    tab that merely mentions deckd (e.g. the GitHub repo) doesn't count.
    """
    title = (app.title or "").strip()
    if port and port > 0 and str(port) in title:
        return True
    return title.lower() == "deckd"


@dataclass(frozen=True)
class SessionView:
    """What one session renders right now."""

    deck: Deck
    app_id: str
    view: str | None
    # A deck-load error empties the grid; a pin clears it.
    error: str | None
    error_deck: str | None
    error_widget: str | None
    # A view whose deck a reload removed: the grid stays usable.
    view_error: str | None
    is_default: bool
    focused_app: "AppInfo | None"

    @property
    def rendered(self) -> Deck | None:
        """The deck whose grid the client draws; ``None`` in the error state."""
        return self.deck if self.error is None else None

    def message(self) -> p.DeckMessage:
        deck = self.deck
        # Badge fields ride even in the error path so the chrome stays branded
        # while the user fixes the YAML.
        icon = p.Icon.model_validate(deck.icon.model_dump()) if deck.icon else None
        focus_app = self.focused_app
        # A pinned deck has no ``title:`` match token, so it never counts as a web app.
        web_app = bool(
            focus_app is not None
            and focus_app.is_browser
            and deck.matches_title(focus_app)
        )
        focused_app = None
        if focus_app is not None:
            focused_app = p.FocusedAppInfo(
                app_id=focus_app.app_id,
                wm_class=focus_app.wm_class,
                title=focus_app.title,
                is_browser=focus_app.is_browser,
            )
        if self.error is not None:
            widgets: list[dict] = []
            error, error_deck, error_widget = self.error, self.error_deck, self.error_widget
        else:
            widgets = [w.model_dump() for w in deck.widgets]
            error, error_deck, error_widget = self.view_error, None, None
        return p.DeckMessage(
            type="deck",
            app=self.app_id,
            view=self.view,
            overflow=deck.overflow,
            jogstrip_enabled=deck.jogstrip,
            display_name=deck.display_name,
            theme=deck.theme,
            icon=icon,
            web_app=web_app,
            focused_app=focused_app,
            is_default=self.is_default,
            host_platform="macos" if sys.platform == "darwin" else "linux",
            widgets=widgets,
            error=error,
            error_deck=error_deck,
            error_widget=error_widget,
        )


class FocusState:
    """The focus-driven deck and the rules that pick each session's deck.

    ``own_port`` is read on every focus event because ``--port 0`` resolves
    only once the daemon is listening.
    """

    def __init__(self, decks: DeckStore, *, own_port: Callable[[], int | None]) -> None:
        self._decks = decks
        self._own_port = own_port
        self._app_id = DEFAULT_APP_ID
        self._deck = decks.default()
        self._is_default = True
        self._error: DeckLoadError | None = None
        self._last_focus: "AppInfo | None" = None
        self._deckd_window_focused = False

    @property
    def decks(self) -> DeckStore:
        return self._decks

    @property
    def app_id(self) -> str:
        return self._app_id

    @property
    def deck(self) -> Deck:
        return self._deck

    @property
    def is_default(self) -> bool:
        return self._is_default

    @property
    def error(self) -> DeckLoadError | None:
        """The last failed reload, cleared by the next good one."""
        return self._error

    @property
    def last_focus(self) -> "AppInfo | None":
        return self._last_focus

    @property
    def deckd_window_focused(self) -> bool:
        return self._deckd_window_focused

    def focus(self, app: "AppInfo") -> bool:
        """Follow a focus event; True when the focus deck changed and every session needs a push."""
        if is_helper_surface(app):
            return False
        self._last_focus = app
        if is_deckd_window(app, self._own_port()):
            self._deckd_window_focused = True
            return False
        self._deckd_window_focused = False
        # A genuine (non-deckd) focus change re-resolves the deck, so a
        # `deckctl deck` override never sticks past the next real switch.
        new_deck = resolve_deck(self._decks, app)
        if new_deck.id == self._app_id and new_deck is self._deck:
            return False
        self._show(new_deck.id, new_deck)
        return True

    def replace_decks(self, decks: DeckStore) -> None:
        """Adopt a freshly loaded store, falling back to the default deck if the focus deck went away."""
        self._decks = decks
        try:
            new_deck = decks[self._app_id]
        except KeyError:
            self._app_id = DEFAULT_APP_ID
            new_deck = decks.default()
        self._show(self._app_id, new_deck)
        self._error = None

    def reload_failed(self, exc: DeckLoadError) -> None:
        """Keep the last-good store; the next push renders the error instead of the grid."""
        self._error = exc

    def override(self, deck_id: str, deck: Deck) -> None:
        """Show ``deck`` to every unpinned session until the next genuine focus change."""
        self._app_id = deck_id
        self._deck = deck
        # Not focus-driven, so never report it as the default fallback.
        self._is_default = False

    def rename(self, old_id: str, new_id: str) -> None:
        """Follow a deck file rename; the caller reloads the store next."""
        if self._app_id == old_id:
            self._app_id = new_id

    def view_for(self, *, view: str | None = None, demo_pin: str | None = None) -> SessionView:
        """What a session with these pins renders.

        The chrome view pin wins over the demo pin. Re-resolved every call so a
        pin whose deck a reload removed falls through to the focus-driven deck.
        """
        pinned = next(
            (self._decks[pin] for pin in (view, demo_pin) if pin is not None and pin in self._decks),
            None,
        )
        error = self._error
        if pinned is not None:
            deck, app_id = pinned, pinned.id
            error_msg = error_deck = error_widget = None
        else:
            deck, app_id = self._deck, self._app_id
            error_msg = error.message if error else None
            error_deck = error.deck if error else None
            error_widget = error.widget if error else None
        # A view whose deck a reload removed keeps the unpinned deck and reports
        # ``view not found`` instead of dropping the user out of their chrome.
        view_error = None
        if view is not None and view not in self._decks:
            view_error = "view not found"
            error_deck = error_widget = None
        return SessionView(
            deck=deck,
            app_id=app_id,
            view=view,
            error=error_msg,
            error_deck=error_deck,
            error_widget=error_widget,
            view_error=view_error,
            # A pin means "frozen", so never report the default fallback underneath it.
            is_default=self._is_default and demo_pin is None and view is None,
            focused_app=self._last_focus,
        )

    def _show(self, app_id: str, deck: Deck) -> None:
        self._app_id = app_id
        self._deck = deck
        self._is_default = deck is self._decks.default()
