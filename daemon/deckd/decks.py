from __future__ import annotations

import fnmatch
import functools
import io
import logging
import os
import re
import secrets
import stat
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .platform import AppInfo, WindowInfo

# Shared with :class:`deckd.mpris.NowPlaying` so the two schemas can't drift.
NowPlayingEmptyState = Literal["show", "hide"]

log = logging.getLogger("deckd.decks")


class Icon(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Relayed opaquely (ADR-0006): the registry of valid sources lives in the
    # client, which renders a placeholder for an unknown one.
    source: str = Field(min_length=1)
    name: str = Field(min_length=1)


class MetricSpec(BaseModel):
    """One data point in a ``stats`` widget.

    An omitted ``label`` is derived client-side from the source name
    (``cpu_percent`` -> ``CPU``). A model rather than a bare string so
    per-metric knobs can be added without a breaking schema change.
    """

    model_config = ConfigDict(extra="forbid")

    source: str = Field(min_length=1)
    label: str | None = None


MediaControl = Literal["play", "previous", "next", "volume", "position", "speed"]

MacroStepType = Literal["key", "shell", "dbus", "applescript", "delay", "url", "text"]


class MacroStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: MacroStepType
    value: str = Field(min_length=1)


class Macro(BaseModel):
    model_config = ConfigDict(extra="forbid")

    steps: list[MacroStep] = Field(min_length=1)
    continue_on_error: bool = False


class MediaHttp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = "127.0.0.1"
    port: int = Field(default=8080, ge=1, le=65535)
    password_ref: str | None = Field(default=None, min_length=1)


class Variant(BaseModel):
    """Another face a ``button`` can show, picked by the app's own state.

    For tools that share one slot in the app, e.g. GIMP's paint slot shows
    Paintbrush, Pencil or Airbrush, whichever was used last. A variant is a
    whole face: any label, icon or color it leaves out is blank, not inherited.
    """

    model_config = ConfigDict(extra="forbid")

    control: str = Field(min_length=1)
    label: str | None = None
    icon: Icon | None = None
    color: str | None = None
    action: "Action"


class Widget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    kind: str
    label: str | None = None
    icon: Icon | None = None
    # Reflow extent (ADR-0010): a ``[columns, rows]`` span, or ``"full"`` to
    # take the whole surface. No position; widgets pack in list order.
    # Absent means ``[1, 1]``.
    size: list[int] | Literal["full"] | None = None
    # Any CSS colour. Not sanitised: decks are user-owned config, not input.
    color: str | None = None
    action: "Action | None" = None
    macro: "Macro | None" = None
    # ``meter``: ``source`` names a daemon-side SensorSource. ``min``/``max``
    # bound the bar (the client clamps out-of-range values and treats an
    # absent bound as 0..100).
    source: str | None = None
    min: float | None = None
    max: float | None = None
    metrics: list[MetricSpec] | None = None
    controls: list[MediaControl] | None = None
    media_http: MediaHttp | None = None
    # Ordered. ``itunes`` is opt-in because it sends the track's
    # artist/album/title to Apple's public search API.
    art_source: list[str] | None = None
    previous_action: "Action | None" = None
    next_action: "Action | None" = None
    volume_up_action: "Action | None" = None
    volume_down_action: "Action | None" = None
    # ``nowplaying`` rows follow the session bus's ``ListNames`` order, like
    # GNOME Shell, so there is deliberately no ordering knob.
    empty_state: NowPlayingEmptyState | None = None
    # Enforced by the daemon (confirm_request / confirm_response handshake),
    # not the client, so the gate can't be bypassed. Always dumped so the
    # client can show a danger affordance before any press.
    confirm: bool = False
    # App-state mirroring (ADR-0015): a case-insensitive glob over the app's
    # accessibility-tree toggle labels (``"Pencil Tool*"``); the button is lit
    # while that toggle is checked. Where no state is readable (macOS, an app
    # that exposes none) the button shows its own face, unlit.
    control: str | None = Field(default=None, min_length=1)
    variants: list[Variant] | None = None

    @field_validator("controls")
    @classmethod
    def _validate_media_controls(cls, v: list[MediaControl] | None) -> list[MediaControl] | None:
        if v is None:
            return v
        if not v:
            raise ValueError("media controls must not be empty")
        if len(v) != len(set(v)):
            raise ValueError("media controls must not contain duplicates")
        return v

    @field_validator("size")
    @classmethod
    def _validate_size(cls, v: object) -> object:
        if v is None or v == "full":
            return v
        if not isinstance(v, list) or len(v) != 2:
            raise ValueError("size span must be a [columns, rows] pair, or the literal \"full\"")
        if any(not isinstance(n, int) or n < 1 for n in v):
            raise ValueError(f"size span values must be positive integers; got {v!r}")
        return v

    @field_validator("art_source")
    @classmethod
    def _validate_art_source(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return v
        allowed = {"vlc", "itunes"}
        invalid = sorted(set(v) - allowed)
        if invalid:
            raise ValueError(f"unknown art sources: {', '.join(invalid)}")
        return v

    @model_validator(mode="after")
    def _validate_media_invariants(self) -> "Widget":
        media_fields = {
            "controls": self.controls,
            "media_http": self.media_http,
            "art_source": self.art_source,
            "previous_action": self.previous_action,
            "next_action": self.next_action,
            "volume_up_action": self.volume_up_action,
            "volume_down_action": self.volume_down_action,
        }
        nowplaying_fields = {
            "empty_state": self.empty_state,
        }
        if self.kind == "blank":
            # A ``blank`` only holds space (ADR-0010); reject anything else
            # rather than silently ignoring it.
            forbidden = {
                "label": self.label,
                "icon": self.icon,
                "color": self.color,
                "action": self.action,
                "macro": self.macro,
                "source": self.source,
                "metrics": self.metrics,
                **media_fields,
                **nowplaying_fields,
            }
            invalid = sorted(name for name, value in forbidden.items() if value is not None)
            if invalid:
                raise ValueError(f"blank widgets take only 'size'; got: {', '.join(invalid)}")
            return self
        if self.kind == "media" and self.controls is None:
            self.controls = ["play", "volume", "position"]
        if self.kind == "nowplaying":
            # Mirror ``NowPlaying``'s default so the wire never carries ``None``.
            if self.empty_state is None:
                self.empty_state = "show"
        if self.kind != "media":
            invalid = sorted(name for name, value in media_fields.items() if value is not None)
            if invalid:
                raise ValueError(f"media-only fields on non-media widget: {', '.join(invalid)}")
        if self.kind != "nowplaying":
            invalid = sorted(name for name, value in nowplaying_fields.items() if value is not None)
            if invalid:
                raise ValueError(
                    f"nowplaying-only fields on non-nowplaying widget: {', '.join(invalid)}"
                )
        if self.kind == "meter":
            if not self.source:
                raise ValueError(
                    "meter widgets require a 'source' field naming a "
                    "daemon-side SensorSource (e.g. 'cpu_percent')"
                )
            if self.min is not None and self.max is not None and self.min >= self.max:
                raise ValueError(
                    f"meter widget min ({self.min}) must be strictly "
                    f"less than max ({self.max})"
                )
        if self.kind == "stats" and not self.metrics:
            raise ValueError(
                "stats widgets require a non-empty 'metrics' list, each "
                "naming a 'source' (e.g. metrics: [{source: cpu_percent}])"
            )
        if self.control is not None or self.variants is not None:
            if self.kind != "button":
                raise ValueError(
                    f"'control' and 'variants' are only valid on button widgets; "
                    f"got kind={self.kind!r}"
                )
            if self.variants is not None and not self.variants:
                raise ValueError("variants must not be empty; drop the field instead")
            if self.variants and self.macro is not None:
                raise ValueError(
                    "a button with variants can't also have a macro; give each "
                    "face an 'action'"
                )
            if self.variants and self.control is None:
                raise ValueError(
                    "a button with variants needs its own 'control' too, so the "
                    "daemon can tell when its default face is the one on screen"
                )
        if self.confirm:
            # Nothing to gate: rejecting at load beats silently ignoring it.
            forbidden_confirm_kinds = {"blank", "meter", "stats", "media", "nowplaying"}
            if self.kind in forbidden_confirm_kinds:
                raise ValueError(
                    f"confirm: true is not valid on kind={self.kind!r} widgets"
                )
            if self.action is None and self.macro is None:
                raise ValueError(
                    "confirm: true requires an 'action' or 'macro'"
                )
        return self


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    key: str | None = None
    shell: str | None = None
    dbus: str | None = None
    # Off macOS it loads and no-ops on press, so one deck can carry both a
    # ``dbus:`` and an ``applescript:`` button.
    applescript: str | None = None
    raise_: str | None = Field(default=None, alias="raise", min_length=1)
    # Deliberately takes no command: ``shell:`` is the one way to launch a
    # named program.
    terminal: bool | None = None
    url: str | None = None
    text: str | None = None
    text_mode: Literal["simulate", "paste"] | None = None
    restore_clipboard: bool = True
    restore_clipboard_delay_ms: int = Field(default=1000, ge=0)

    @field_validator("terminal", mode="before")
    @classmethod
    def _reject_terminal_string(cls, v: object) -> object:
        if isinstance(v, str):
            raise ValueError(
                "the 'terminal' action no longer takes a command string; use "
                "'terminal: true' to open the auto-detected terminal, or "
                f"'shell: \"{v}\"' to launch that program directly"
            )
        return v

    @field_validator("url")
    @classmethod
    def _validate_url_scheme(cls, v: str | None) -> str | None:
        if v is None:
            return v
        allowed = ("http:", "https:", "file:")
        if not any(v.startswith(p) for p in allowed):
            raise ValueError(
                f"url action only accepts http:, https:, and file: schemes; "
                f"got {v!r}. Use shell: for other schemes (e.g. "
                f"shell: \"xdg-open {v}\")"
            )
        return v

    @field_validator("applescript")
    @classmethod
    def _reject_empty_applescript(cls, v: str | None) -> str | None:
        if v is not None and not v.strip():
            raise ValueError("applescript action must not be empty")
        return v

    @field_validator("text")
    @classmethod
    def _reject_empty_text(cls, v: str | None) -> str | None:
        if v is not None and v == "":
            raise ValueError("text action must not be empty")
        return v


class Deck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = ""
    match: list[str] = Field(default_factory=list)
    widgets: list[Widget] = Field(default_factory=list)
    # When the deck overflows the viewport at the client's minimum cell size
    # (ADR-0011): ``clip`` drops trailing widgets, ``shrink-to-fit`` shrinks
    # cells below the floor. The client may override it per device.
    overflow: Literal["clip", "shrink-to-fit"] = "clip"
    jogstrip: bool = True
    # Chrome badge presentation (ADR-0007), relayed opaquely to the client.
    display_name: str | None = None
    theme: str | None = None
    icon: Icon | None = None

    @model_validator(mode="after")
    def _validate_unique_widget_ids(self) -> "Deck":
        """Widget ids address widgets in ``widget_update`` and the editor's
        reconcile, so a duplicate is a silent ambiguity, not a display quirk."""
        seen: set[str] = set()
        for widget in self.widgets:
            if widget.id in seen:
                raise ValueError(f"duplicate widget id: {widget.id!r}")
            seen.add(widget.id)
        return self

    def matches(self, app: AppInfo) -> bool:
        """``title:PATTERN`` tokens glob the window title because focus
        backends can't see a browser tab's URL; best-effort, it breaks when a
        site changes its ``<title>`` format.
        """
        return self.matches_title(app) or self.matches_identity(app)

    def matches_title(self, app: AppInfo) -> bool:
        if not app.title:
            return False
        title = _fold_title(app.title)
        for token in self.match:
            if token.startswith("title:"):
                pattern = _fold_title(token[len("title:") :])
                if fnmatch.fnmatch(title, pattern):
                    return True
        return False

    def matches_identity(self, app: AppInfo) -> bool:
        """``default`` is only the fallback, never an identity match."""
        if not self.match or self.match == ["default"]:
            return False
        return identity_matches(self.match, (app.app_id, app.wm_class))


def identity_matches(tokens: Iterable[str], identities: Iterable[str | None]) -> bool:
    """Shared with backends that resolve a bare identity themselves (macOS
    ``raise_app``).

    Casefolded because a backend's enumeration identity can differ in case
    from its focus identity (macOS reports ``Firefox`` for process
    ``firefox``). A token also covers an identity's last dotted segment, so
    ``konsole`` matches the reverse-DNS ``org.kde.konsole`` that KDE and
    GNOME report for Wayland-native windows.
    """
    folded = {token.casefold() for token in tokens}
    for value in identities:
        if not value:
            continue
        identity = value.casefold()
        if identity in folded:
            return True
        # Reverse-DNS short name: ``org.kde.konsole`` -> ``konsole``.
        if identity.rsplit(".", 1)[-1] in folded:
            return True
    return False


class DeckLoadError(Exception):
    """``str(exc)`` is the raw pydantic dump; ``deck`` / ``widget`` are
    best-effort human names so the client needn't parse it."""

    def __init__(
        self,
        message: str,
        *,
        deck: str | None = None,
        widget: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.deck = deck
        self.widget = widget


def _identify_deck(data: Any, path: Path) -> str:
    """Best-effort human deck name from YAML that failed validation."""
    if isinstance(data, dict):
        for key in ("id", "display_name"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        match = data.get("match")
        if (
            isinstance(match, list)
            and match
            and isinstance(match[0], str)
            and match[0].strip()
        ):
            return match[0].strip()
    return path.stem


def _identify_widget(data: Any, errors: list[Any]) -> str | None:
    """Best-effort offending-widget name from a pydantic error list."""
    for err in errors:
        loc = err.get("loc") or ()
        if len(loc) >= 2 and loc[0] == "widgets" and isinstance(loc[1], int):
            widgets = data.get("widgets") if isinstance(data, dict) else None
            if isinstance(widgets, list) and 0 <= loc[1] < len(widgets):
                widget = widgets[loc[1]]
                if (
                    isinstance(widget, dict)
                    and isinstance(widget.get("id"), str)
                    and widget["id"]
                ):
                    return widget["id"]
            return f"widget #{loc[1]}"
    # The duplicate-id error is model-level (no ``loc``); the id is only in
    # its message.
    for err in errors:
        msg = err.get("msg") or ""
        found = re.search(r"duplicate widget id: ['\"]([^'\"]+)['\"]", msg)
        if found:
            return found.group(1)
    return None


def load_deck(path: Path) -> Deck:
    return _parse_deck(path.read_text(), path)


def _parse_deck(text: str, path: Path) -> Deck:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise DeckLoadError(
            f"invalid deck YAML at {path}:\n{exc}",
            deck=path.stem,
        ) from exc
    try:
        deck = Deck.model_validate(data)
    except ValidationError as exc:
        raise DeckLoadError(
            f"invalid deck YAML at {path}:\n{exc}",
            deck=_identify_deck(data, path),
            widget=_identify_widget(data, exc.errors()),
        ) from exc
    # An ``id:`` key in the file is ignored (ADR-0016).
    deck.id = path.stem
    return deck


DEFAULT_DECK_ID = "default"


class DeckStore:
    """A deck's id is its file's stem (ADR-0016): ``apple-tv.yaml`` is
    ``apple-tv``. A deck with no match patterns never shows for a focused app
    but can still be pinned or picked by id."""

    def __init__(
        self,
        decks: list[Deck],
        *,
        source_paths: dict[str, Path] | None = None,
    ) -> None:
        self._decks = list(decks)
        # Keyed by id rather than re-deriving ``<id>.yaml``: the file may be
        # ``.yml`` or live in the platform overlay directory.
        self._source_paths: dict[str, Path] = dict(source_paths) if source_paths else {}

    @property
    def decks(self) -> list[Deck]:
        return list(self._decks)

    def source_path(self, deck_id: str) -> Path | None:
        return self._source_paths.get(deck_id)

    def __contains__(self, deck_id: str) -> bool:
        return any(deck.id == deck_id for deck in self._decks)

    def __getitem__(self, deck_id: str) -> Deck:
        for deck in self._decks:
            if deck.id == deck_id:
                return deck
        raise KeyError(deck_id)

    def resolve_id(self, name: str) -> str | None:
        """For the ``?deck=<name>`` pin and ``POST /deck/<name>``, where people
        type a friendly name (``Tilix``) or a pre-ADR-0016 id (the deck's first
        pattern, ``com.gexperts.Tilix``) rather than the id (``tilix``)."""
        for deck in self._decks:
            if deck.id == name:
                return deck.id
        lowered = name.casefold()
        for deck in self._decks:
            candidates = (deck.id, deck.display_name, *deck.match)
            if any(c and c.casefold() == lowered for c in candidates):
                return deck.id
        return None

    def default(self) -> Deck:
        # By file name first (ADR-0016): its patterns are editable, so
        # ``default`` may no longer be among them.
        for deck in self._decks:
            if deck.id == DEFAULT_DECK_ID:
                return deck
        for deck in self._decks:
            if "default" in deck.match:
                return deck
        raise KeyError(
            "no default deck loaded (expected a deck with match: [default])"
        )


def _fold_title(text: str) -> str:
    """Sites put non-breaking spaces in ``<title>`` (tv.apple.com writes
    ``Apple\u00a0TV``), and a deck author typing ``Apple TV`` must still
    match."""
    return re.sub(r"\s", " ", text.casefold())


def resolve_deck(store: DeckStore, app: AppInfo) -> Deck:
    """A ``title:`` (site) match beats an identity match, so a site deck wins
    over a generic browser deck loaded before it."""
    for deck in store.decks:
        if deck.matches_title(app):
            return deck
    for deck in store.decks:
        if deck.matches_identity(app):
            return deck
    return store.default()


def _window_to_app(win: WindowInfo) -> AppInfo:
    """For a Flatpak/Snap window ``sandboxed_app_id`` is the desktop
    identity, so it stands in as ``app_id`` when there's no GTK id."""
    return AppInfo(
        app_id=win.gtk_application_id or win.sandboxed_app_id,
        wm_class=win.wm_class,
        title=win.title,
    )


def _humanize_identity(identity: str) -> str:
    # Drop a packaging suffix so ``org.telegram.desktop`` reads ``Telegram``.
    for suffix in (".desktop", ".app"):
        if identity.endswith(suffix):
            identity = identity[: -len(suffix)]
            break
    name = identity.rsplit(".", 1)[-1]
    name = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", name)
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    name = re.sub(r"[-_]", " ", name)
    return " ".join(word if word.isupper() else word.capitalize() for word in name.split())


def label_for_window(store: DeckStore, win: WindowInfo) -> str:
    """Recomputed on every push, uncached, so a reload that drops the
    matched deck needs no invalidation."""
    deck = resolve_deck(store, _window_to_app(win))
    if deck is not store.default():
        return deck.display_name or _humanize_identity(deck.id) or "unknown"
    identity = win.wm_class or win.gtk_application_id or win.sandboxed_app_id
    return win.app_name or (_humanize_identity(identity) if identity else None) or win.title or "unknown"


def icon_for_window(store: DeckStore, win: WindowInfo) -> "Icon | None":
    """``None`` on the default fallback, deliberately: a generic glyph would
    imply every unmatched window is the same app."""
    deck = resolve_deck(store, _window_to_app(win))
    if deck is store.default():
        return None
    return deck.icon


def load_decks(
    decks_dir: Path, overlay_dir: Path | None = None
) -> DeckStore:
    """The platform overlay loads first, so with first-match-wins resolution
    its decks shadow base decks for the same app, not just same-id ones.
    ``x.yaml`` and ``x.yml`` in one directory would share an id; the second is
    skipped."""
    if not decks_dir.is_dir():
        raise DeckLoadError(f"decks directory not found: {decks_dir}")

    decks: list[Deck] = []
    source_paths: dict[str, Path] = {}

    def _deck_files(directory: Path) -> list[Path]:
        seen: dict[str, Path] = {}
        for path in sorted(directory.glob("*.y*ml")):
            if path.suffix not in {".yaml", ".yml"}:
                continue
            if path.stem in seen:
                log.warning(
                    "skipping %s: deck %r is already defined by %s",
                    path, path.stem, seen[path.stem].name,
                )
                continue
            seen[path.stem] = path
        return list(seen.values())

    def _record(deck: Deck, path: Path) -> None:
        decks.append(deck)
        if deck.id:
            source_paths[deck.id] = path

    if overlay_dir is not None and overlay_dir.is_dir():
        for path in _deck_files(overlay_dir):
            deck = load_deck(path)
            _record(deck, path)

    overlay_ids = {deck.id for deck in decks if deck.id}
    for path in _deck_files(decks_dir):
        deck = load_deck(path)
        if deck.id and deck.id in overlay_ids:
            log.info(
                "deck %r in %s overridden by overlay %s",
                deck.id, path, source_paths[deck.id],
            )
            continue
        _record(deck, path)

    return DeckStore(decks, source_paths=source_paths)


# Deck writes go through ruamel round-tripping so a hand-authored deck keeps
# its comments when the editor saves a one-field change.


_SLUG_NON_SAFE = re.compile(r"[^a-z0-9._-]+")
_SLUG_DASH_RUN = re.compile(r"-{2,}")


def slugify_deck_id(match_token: str) -> str:
    """Filename stem (= deck id) for a new deck, from its ``display_name`` or
    ``match[0]``; dots are kept so reverse-DNS names stay readable."""
    slug = match_token.casefold()
    slug = _SLUG_NON_SAFE.sub("-", slug)
    slug = _SLUG_DASH_RUN.sub("-", slug)
    slug = slug.strip("-")
    if not slug:
        raise ValueError(
            f"cannot derive a filename from {match_token!r}: "
            f"it slugifies to the empty string"
        )
    return slug


def _yaml_round_trip() -> Any:
    """Indentation matches the shipping decks rather than ruamel's flush-left
    default, so an editor-created file reads like a hand-authored one."""
    from ruamel.yaml import YAML

    y = YAML()
    y.preserve_quotes = True
    y.default_flow_style = False
    y.indent(mapping=2, sequence=4, offset=2)
    return y


_PYYAML_RESOLVER = yaml.resolver.Resolver()
_YAML_STR_TAG = "tag:yaml.org,2002:str"


def _scalar_for_disk(value: Any) -> Any:
    """ruamel writes YAML 1.2 but :func:`load_deck` reads YAML 1.1, where a
    plain ``Off`` is a bool and ``1:30`` an int, so quote those."""
    from ruamel.yaml.scalarstring import SingleQuotedScalarString

    if isinstance(value, str) and _PYYAML_RESOLVER.resolve(
        yaml.ScalarNode, value, (True, False)
    ) != _YAML_STR_TAG:
        return SingleQuotedScalarString(value)
    return value


def _to_commented(value: Any) -> Any:
    """ruamel keeps key order and block style only for its own containers,
    not plain ``dict`` / ``list``."""
    from ruamel.yaml.comments import CommentedMap, CommentedSeq

    if isinstance(value, dict):
        out = CommentedMap()
        for key, item in value.items():
            out[key] = _to_commented(item)
        return out
    if isinstance(value, list):
        seq = CommentedSeq()
        for item in value:
            seq.append(_to_commented(item))
        return seq
    return _scalar_for_disk(value)


_WIDGET_ID_KEY = "id"


_NO_DEFAULT = object()


@functools.cache
def _field_defaults(model: type[BaseModel]) -> dict[str, Any]:
    return {
        field.alias or name: field.default
        for name, field in model.model_fields.items()
        if not field.is_required() and field.default_factory is None
    }


def _merge_sources(node: Any) -> list[Any]:
    from ruamel.yaml.comments import merge_attrib

    return list(getattr(node, merge_attrib, None) or [])


def _effective_items(node: Any) -> dict[Any, Any]:
    """What a YAML loader sees: own keys, then each ``<<`` source's in turn.
    Computed afresh because ruamel's flattened view goes stale when an
    anchor is edited."""
    items = dict(node.non_merged_items())
    for source in _merge_sources(node):
        for key, value in _effective_items(source).items():
            items.setdefault(key, value)
    return items


def _plain(node: Any) -> Any:
    from ruamel.yaml.comments import CommentedMap

    if isinstance(node, CommentedMap):
        return {key: _plain(value) for key, value in _effective_items(node).items()}
    if isinstance(node, list):
        return [_plain(item) for item in node]
    return node


def _aliased_nodes(root: Any) -> set[int]:
    """Containers reached through more than one own key (``*alias``), which
    an edit must replace rather than mutate."""
    from ruamel.yaml.comments import CommentedMap

    seen: set[int] = set()
    aliased: set[int] = set()

    def walk(node: Any) -> None:
        if isinstance(node, CommentedMap):
            children = [value for _, value in node.non_merged_items()]
        elif isinstance(node, list):
            children = list(node)
        else:
            return
        if id(node) in seen:
            aliased.add(id(node))
            return
        seen.add(id(node))
        for child in children:
            walk(child)

    walk(root)
    return aliased


def _drop_key(node: Any, key: Any) -> None:
    # ruamel 0.19 refreshes merge users on delete by indexing each source as
    # a (pos, map) tuple and raises KeyError; _settle_merges does that job.
    refs, node._ref = node._ref, []
    try:
        del node[key]
    finally:
        node._ref = refs


def _reconcile_map(
    existing: Any, snapshot: dict, aliased: set[int], defaults: dict[str, Any] | None = None
) -> Any:
    """The snapshot is the complete desired state, so keys it lacks are
    dropped. Keys a ``<<`` merge supplies are left to :func:`_settle_merges`.
    A key the file leaves out stays out while the snapshot holds its
    ``defaults`` value, since clients echo every field back."""
    from ruamel.yaml.comments import CommentedMap

    if not isinstance(existing, CommentedMap) or (
        id(existing) in aliased and _plain(existing) != snapshot
    ):
        out = CommentedMap()
    else:
        out = existing
    own = dict(out.non_merged_items())
    for key in own:
        if key not in snapshot:
            _drop_key(out, key)
    inherited = _effective_items(out).keys() - own.keys() if _merge_sources(out) else set()
    for key, snap_value in snapshot.items():
        if key not in own:
            if key not in inherited and (defaults or {}).get(key, _NO_DEFAULT) != snap_value:
                out[key] = _to_commented(snap_value)
            continue
        current = own[key]
        # Reassigning even an equal value can drop the comment ruamel
        # attached to that key, so leave unchanged values alone.
        if _plain(current) == snap_value:
            continue
        if key == "widgets" and isinstance(snap_value, list):
            out[key] = _reconcile_widgets(current, snap_value, aliased)
        elif isinstance(snap_value, dict):
            out[key] = _reconcile_map(current, snap_value, aliased)
        else:
            out[key] = _to_commented(snap_value)
    return out


def _reconcile_widgets(existing: Any, snapshot_widgets: list[dict], aliased: set[int]) -> Any:
    """Matched by ``id`` so a widget's comments follow it through edits and
    reorders (ruamel attaches them to the item node)."""
    from ruamel.yaml.comments import CommentedMap, CommentedSeq

    out: CommentedSeq = CommentedSeq()
    if isinstance(existing, CommentedSeq):
        existing_by_id: dict[str, Any] = {}
        for item in existing:
            if isinstance(item, CommentedMap) and _WIDGET_ID_KEY in item:
                existing_by_id[item[_WIDGET_ID_KEY]] = item
    else:
        existing_by_id = {}
    for snap_widget in snapshot_widgets:
        wid = snap_widget.get(_WIDGET_ID_KEY)
        prior = existing_by_id.pop(wid, None) if wid is not None else None
        out.append(_reconcile_map(prior, snap_widget, aliased, _field_defaults(Widget)))
    return out


def _settle_merges(node: Any, snapshot: Any, seen: set[int]) -> bool:
    """Make every ``<<`` user read back as its snapshot, once all anchors
    hold their final content. ``seen`` collects containers in document
    order. Returns whether anything changed; a change to one user can alter
    what a user of *it* inherits, so callers repeat."""
    from ruamel.yaml.comments import CommentedMap

    if not isinstance(node, (CommentedMap, list)) or id(node) in seen:
        return False
    seen.add(id(node))
    changed = False
    if isinstance(node, CommentedMap) and isinstance(snapshot, dict):
        if _merge_sources(node):
            changed = _settle_merge(node, snapshot, seen)
        for key, value in list(node.non_merged_items()):
            if key in snapshot:
                changed = _settle_merges(value, snapshot[key], seen) or changed
    elif isinstance(node, list) and isinstance(snapshot, list):
        for item, snap_item in zip(node, snapshot):
            changed = _settle_merges(item, snap_item, seen) or changed
    return changed


def _settle_merge(node: Any, snapshot: dict, seen: set[int]) -> bool:
    """An inherited value the snapshot changes becomes an own override.

    This mapping alone stops inheriting, its needed values written inline
    where ``<<`` stood, when the snapshot drops an inherited key (an explicit
    ``null`` fails fields like ``kind`` or ``confirm``) or when an edit moved
    it ahead of its anchor or deleted the anchor's owner, since an alias
    can't precede its anchor. The anchor and its other users stay as they
    were."""
    from ruamel.yaml.comments import merge_attrib

    own = list(node.non_merged_items())
    own_keys = {key for key, _ in own}
    inherited = {k: v for k, v in _effective_items(node).items() if k not in own_keys}
    sources = _merge_sources(node)
    if all(key in snapshot for key in inherited) and all(id(s) in seen for s in sources):
        changed = False
        for key, value in inherited.items():
            if _plain(value) != snapshot[key]:
                node[key] = _to_commented(snapshot[key])
                changed = True
        return changed
    for source in sources:
        if source.anchor.value:
            source.anchor.always_dump = True
    merge_pos = getattr(node, merge_attrib).merge_pos or 0
    inline = [(key, _to_commented(snapshot[key])) for key in inherited if key in snapshot]
    delattr(node, merge_attrib)
    node.clear()
    for key, value in own[:merge_pos] + inline + own[merge_pos:]:
        node[key] = value
    return True


def reconcile_and_write_deck(path: Path, snapshot: dict) -> Deck:
    """Atomic (temp file + ``os.replace``) so the file watcher sees one
    event, never a half-written file. Returns the deck as :func:`load_deck`
    will read it back.

    Raises :class:`DeckLoadError`, leaving the file alone, when the written
    document wouldn't load.
    """
    from ruamel.yaml.comments import CommentedMap

    y = _yaml_round_trip()
    if path.exists():
        text = path.read_text()
        loaded = y.load(text)  # type: ignore[assignment]
        if loaded is None:
            loaded = CommentedMap()
    else:
        loaded = CommentedMap()

    on_disk = _snapshot_for_disk(snapshot)
    writeable = _reconcile_map(loaded, on_disk, _aliased_nodes(loaded), _field_defaults(Deck))
    while _settle_merges(writeable, on_disk, set()):
        pass
    buf = io.StringIO()
    y.dump(writeable, buf)
    text = buf.getvalue()
    deck = _parse_deck(text, path)
    tmp = path.with_name(f".{path.stem}.{secrets.token_hex(6)}.yaml.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    try:
        with open(fd, "w", encoding="utf-8") as f:
            if path.exists():
                os.fchmod(fd, stat.S_IMODE(path.stat().st_mode))
            f.write(text)
            f.flush()
            os.fsync(fd)
        os.replace(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
    return deck


def _snapshot_for_disk(snapshot: dict) -> dict:
    """Drop ``id``: on disk it is always the file name (ADR-0016). Drop
    ``null`` fields too: every nullable field defaults to ``None``, so a
    ``null`` means the same as the key being absent."""
    cleaned = _without_nulls(snapshot)
    cleaned.pop("id", None)
    if isinstance(cleaned.get("widgets"), list):
        cleaned["widgets"] = _yaml_keys(cleaned["widgets"])
    return cleaned


def _without_nulls(node: Any) -> Any:
    if isinstance(node, dict):
        return {k: _without_nulls(v) for k, v in node.items() if v is not None}
    if isinstance(node, list):
        return [_without_nulls(v) for v in node]
    return node


def _yaml_keys(node: Any) -> Any:
    """Clients built before the snapshot used aliases echo ``raise_`` back;
    the file must keep the YAML key."""
    if isinstance(node, dict):
        return {("raise" if k == "raise_" else k): _yaml_keys(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_yaml_keys(v) for v in node]
    return node


Variant.model_rebuild()
Widget.model_rebuild()
