from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import PASSWORD_HEADER as PASSWORD_HEADER
from .decks import Icon


# ``select_view`` ids; each must equal the id of a shipping deck in ``decks/``.
WINDOWS_VIEW_ID = "windows"
MPRIS_VIEW_ID = "mpris"
EDITOR_VIEW_ID = "editor"

# Private-use close code (mnemonic for HTTP 401). The client keys off it in
# onclose because a browser may have dropped the rejection frame.
WS_CLOSE_UNAUTHORIZED = 4401

# ``<meta name=...>`` the daemon stamps into the served shell with its
# ``client_build``, so a page can tell which build it was loaded from.
CLIENT_BUILD_META = "deckd-client-build"


class FocusedAppInfo(BaseModel):
    """The daemon's best-known identity of the currently focused application.

    ``app_id`` and ``wm_class`` are the tokens deck ``match`` entries are
    compared against; ``title`` is the raw window title. ``is_browser`` is a
    best-effort guess from a list of known browser names.
    """

    model_config = ConfigDict(extra="forbid")

    app_id: str | None = None
    wm_class: str | None = None
    title: str | None = None
    is_browser: bool = False


class DeckMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["deck"]
    app: str = "default"
    view: str | None = None
    widgets: list[dict]
    # ``clip`` drops trailing widgets off-surface; ``shrink-to-fit`` shrinks
    # cells below the size floor so all fit (ADR-0010).
    overflow: Literal["clip", "shrink-to-fit"] = "clip"
    jogstrip_enabled: bool = True
    # Chrome app badge (ADR-0007), relayed uninterpreted from the deck:
    # ``display_name`` replaces the raw ``app`` token, ``theme`` is a CSS
    # colour that tints the badge, ``icon`` is the same ``{source, name}`` as
    # widget icons.
    display_name: str | None = None
    theme: str | None = None
    icon: Icon | None = None
    # True when the deck matched a browser's window title (a ``title:``
    # token) and the focused app is a browser. False for a title match on a
    # non-browser or an app-identity match.
    web_app: bool = False
    # Non-null when the on-disk decks failed to load; the raw message, for
    # display in place of the widget grid. The daemon keeps serving the
    # last-good decks until the file is fixed.
    error: str | None = None
    # Human-readable names for the deck and widget behind ``error``, which is
    # a machine-shaped pydantic dump. ``None`` for non-deck errors (e.g. a
    # chrome view not found) and when the daemon can't tell.
    error_deck: str | None = None
    error_widget: str | None = None
    # ``None`` in headless mode and before the first focus event.
    focused_app: FocusedAppInfo | None = None
    # True only when focus matched no loaded deck and the default deck is the
    # fallback. Always ``False`` for a pinned deck or view (``?deck=`` or
    # ``select_view``), even if the pin is the default deck.
    is_default: bool = False
    # Decides whether a deck's ``primary`` modifier is Ctrl or Cmd.
    host_platform: Literal["linux", "macos"] = "linux"


class StateMessage(BaseModel):
    """Daemon -> client push: session lock / screen-blank state.

    ``locked`` means credentials are required: the daemon refuses
    focus-targeting input. ``blanked`` means the session isn't on screen
    (with or without a lock); input stays enabled so a press wakes the
    machine.

    Pushed on every transition and on connect. Never sent when the backend
    can't observe lock state, so both read as false.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["state"]
    locked: bool
    blanked: bool = False


class MediaStateMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["media_state"]
    id: str
    available: bool = False
    stale: bool = True
    playing: bool | None = None
    position: float | None = Field(default=None, ge=0)
    duration: float | None = Field(default=None, ge=0)
    # 0..100. For an ``mpris.*`` row it is the player's MPRIS ``Volume`` x 100
    # (capped), ``None`` when the player reports none or is a browser
    # (``firefox.*`` / ``chromium.*``), whose volume is hidden on purpose.
    volume: int | None = Field(default=None, ge=0, le=100)
    rate: float | None = Field(default=None, gt=0)
    # MPRIS ``MinimumRate`` / ``MaximumRate``. Speed is controllable only
    # when both are present and ``minimum_rate < maximum_rate``. ``None`` for
    # the VLC widget and for players without a range.
    minimum_rate: float | None = Field(default=None, gt=0)
    maximum_rate: float | None = Field(default=None, gt=0)
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    # The track's 1-based number on its album; ``None`` when unknown, and
    # always ``None`` for the VLC widget.
    track_number: int | None = Field(default=None, gt=0)
    art_token: str | None = None
    # MPRIS-only (``id == "mpris.<suffix>"``); ``None`` for the VLC widget.
    # ``desktop_entry`` is the player's ``.desktop`` basename, if it
    # publishes one. ``can_go_next`` / ``can_go_previous`` mirror MPRIS
    # ``CanGoNext`` / ``CanGoPrevious``.
    desktop_entry: str | None = None
    can_go_next: bool | None = None
    can_go_previous: bool | None = None
    # MPRIS ``CanSeek``. ``None`` means unknown: treat as seekable.
    can_seek: bool | None = None
    # MPRIS ``CanControl`` / ``CanPlay`` / ``CanPause``; ``can_control``
    # ``False`` means the player is view-only. ``None`` means unknown: treat
    # as allowed.
    can_control: bool | None = None
    can_play: bool | None = None
    can_pause: bool | None = None
    # MPRIS ``Identity`` (e.g. "VLC media player"). ``None`` for the VLC
    # widget.
    app_name: str | None = None
    # Whether a ``raise`` command can bring the player to the front: its
    # window is in the running-windows list, or it reports MPRIS
    # ``CanRaise``. ``None`` for the VLC widget.
    can_raise: bool | None = None


class ErrorMessage(BaseModel):
    """Daemon -> client push: a request this session sent was refused.

    ``reason`` is a machine-readable token for the client to render its own
    copy from:

    - ``"unauthorized"``: the ``hello`` had a missing or wrong password. The
      socket closes straight after.
    - ``"screen_locked"``: an input or press was refused by the lock gate.
    - ``"bad_message"``: a frame wasn't valid JSON or didn't match any
      client message. ``detail`` names the offending fields, never their
      values.
    - ``"internal_error"``: the daemon failed handling a valid message.

    Only ``unauthorized`` closes the socket; clients should ignore reasons
    they don't know.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["error"]
    reason: str
    detail: str | None = None


class MediaErrorMessage(BaseModel):
    """Daemon -> client push: a media command this session issued failed.

    Sent only to the requesting session. ``id`` echoes the widget / row id
    the command targeted. ``player`` is the human-readable player name
    (MPRIS ``Identity`` or the VLC widget's label), falling back to the raw
    id. ``retryable`` is ``False`` when the player lacks the capability (no
    speed range, can't seek to a position, can't be raised), so a retry
    can't help; ``True`` for transient failures such as a vanished player or
    a rejected or timed-out call.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["media_error"]
    id: str
    player: str | None = None
    message: str
    retryable: bool = True


class ActionErrorMessage(BaseModel):
    """Daemon -> client push: an action this session triggered was refused
    by the OS.

    Sent only to the requesting session. ``permission_denied``: macOS
    refused a keystroke or ``applescript:`` action for want of
    Accessibility or Automation; ``message`` is user-facing toast text.
    ``issue_id`` names the :class:`HealthIssue` with the fix steps, raised
    at the same time, except ``automation_app_missing`` (Automation of an
    app other than System Events), which has no health issue, so its
    ``message`` says where to fix it. ``id`` is the pressed widget's id,
    ``None`` for manual-control keys and typed text.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["action_error"]
    id: str | None = None
    reason: Literal["permission_denied"]
    issue_id: str
    message: str


class ChromeMediaMessage(BaseModel):
    """Daemon -> client push: global media playback state, to every session.

    Sent only when a player registers / unregisters or one crosses the
    Playing / not-Playing boundary, not on position or metadata changes.
    ``available``: at least one MPRIS player is registered. ``playing``: at
    least one is Playing; ``playing_count`` is how many.

    ``supported`` is false when MPRIS can't work on this host at all (no
    ``dbus-fast``, e.g. macOS, or no reachable session bus), which tells a
    permanent "unsupported" apart from a transient "no players".
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["chrome_media"]
    available: bool
    playing: bool
    playing_count: int = Field(ge=0)
    supported: bool = True


class WidgetUpdateMessage(BaseModel):
    """Daemon -> client push: a sensor widget's live value.

    ``source`` echoes the bound sensor so a client with a stale deck can
    still tell what the value belongs to. ``stale=True`` means the source
    could not refresh (sensor gone, permission denied): ``value`` is not
    fresh.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["widget_update"]
    id: str
    source: str
    value: float
    unit: str
    stale: bool = False


class WidgetFace(BaseModel):
    """One button's app-mirrored state inside a :class:`WidgetStateMessage`.

    ``face`` is 0 for the widget's own label/icon/action and ``n`` for its
    ``variants[n-1]``; ``active`` lights the button (the app's matching
    toggle is checked).
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    face: int = Field(ge=0)
    active: bool


class WidgetStateMessage(BaseModel):
    """Daemon -> client push: app-mirrored button faces (ADR-0015).

    A full snapshot for one deck: every button whose ``control`` /
    ``variants`` matched something in the app. A control button missing
    from ``widgets`` shows its own face, unlit. ``deck`` is the deck id the
    snapshot belongs to, so a client that has already moved to another
    deck drops a late frame. Sent right after each ``deck`` push and on
    every change the daemon reads from the app's accessibility tree.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["widget_state"]
    deck: str
    widgets: list[WidgetFace]


class EventMessage(BaseModel):
    """Daemon -> client push: a diagnostic event, for an external watcher
    subscribed via ``enable_events``; not for display.

    Clients should ignore unknown ``name`` values. ``data`` is
    event-specific and never carries the shared password or injected input.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["event"]
    name: str = Field(min_length=1)
    ts: float
    data: dict
    #: When the daemon had a correlation id for the originating action /
    #: request: matches log lines and ``/actions/recent`` entries.
    trace_id: str | None = None


class MacroResultMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["macro_result"]
    id: str
    outcome: Literal["ok", "failed-at-step"]
    failed_step: int | None = Field(default=None, ge=0)
    error: str | None = None


class ConfirmRequestMessage(BaseModel):
    """Daemon -> client push: a ``confirm: true`` press, held instead of run.

    The daemon waits about 30 seconds for a matching
    :class:`ConfirmResponseMessage`. The action itself isn't sent; the
    client builds the prompt from the widget in its last ``DeckMessage``.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["confirm_request"]
    confirm_id: str = Field(min_length=1)
    widget_id: str = Field(min_length=1)


class WindowListEntry(BaseModel):
    """One row in the running-windows list.

    ``window_id`` is an opaque handle to echo back in ``raise_window``.
    ``label`` is the matched deck's display name, else a name derived from
    the window's identity. ``icon`` is the matched deck's icon, ``null``
    when no deck matched (a generic glyph would imply every unmatched window
    is the same app).
    """

    model_config = ConfigDict(extra="forbid")

    window_id: str = Field(min_length=1)
    label: str = Field(min_length=1)
    icon: Icon | None = None


class RunningWindowsMessage(BaseModel):
    """Daemon -> client push: full snapshot of running windows, most
    recently used first, to every session regardless of view.

    Never sent by a backend that can't enumerate windows.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["running_windows"]
    windows: list[WindowListEntry]


class HealthIssue(BaseModel):
    """One thing the daemon knows is broken on this host.

    ``id`` is a stable key (``accessibility_missing``) to dedupe and dismiss
    by. ``fix_steps`` are complete user-facing sentences. ``affects`` lists
    the input primitives that silently fail while the issue stands
    (``pointer``, ``scroll``, ``key``, ``raise_window``, ``focus``, ...).
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    severity: Literal["error", "warning"]
    title: str = Field(min_length=1)
    detail: str
    fix_steps: list[str]
    affects: list[str]


class HealthMessage(BaseModel):
    """Daemon -> client push: the full list of active health issues.

    Pushed when the list changes; an empty list clears it. Replayed on
    connect only when non-empty, so a client should reset to "no issues" on
    every new connection.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["health"]
    issues: list[HealthIssue]


class PongMessage(BaseModel):
    """Daemon -> client: the reply to a :class:`PingMessage`."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["pong"]


ServerMessage = Annotated[
    Union[DeckMessage, StateMessage, WidgetUpdateMessage, WidgetStateMessage, MediaStateMessage, MediaErrorMessage, ActionErrorMessage, ChromeMediaMessage, EventMessage, MacroResultMessage, ConfirmRequestMessage, RunningWindowsMessage, HealthMessage, PongMessage, ErrorMessage],
    Field(discriminator="type"),
]


class HelloMessage(BaseModel):
    # The handshake must survive a newer client advertising something this
    # daemon doesn't know; refusing it would lock that client out entirely.
    model_config = ConfigDict(extra="ignore")

    type: Literal["hello"]
    client: str = "web"
    token: str | None = None
    # Shared password; required from non-loopback clients unless the daemon
    # runs with --no-auth.
    password: str | None = None
    # Pins this session to the named deck regardless of focus (the
    # ``?deck=<name>`` URL param). Ignored if no loaded deck matches.
    deck: str | None = None
    # Correlation id stamped on this session's recent actions, log lines and
    # events. The ``X-Deckd-Trace`` upgrade header wins over it; absent both,
    # the daemon mints one.
    trace: str | None = None


class PressMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["press"]
    id: str


class JogMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["jog"]
    id: str
    delta: int


class JogEndMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["jog_end"]
    id: str
    velocity: int


class PadMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["pad"]
    id: str
    dx: int
    dy: int


class PadTapMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["pad_tap"]
    id: str
    fingers: int


class PadDragMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["pad_drag"]
    id: str
    state: Literal["start", "end"]


class TypeMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["type"]
    text: str


class MediaCommandMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["media_command"]
    id: str
    # ``seek`` is absolute, in seconds (clamped to the track for ``mpris.*``).
    # ``seek-back`` / ``seek-forward`` skip ±10 s. ``volume`` is 0..100
    # (clamped; refused for browser ``mpris.*`` rows). ``raise`` brings an
    # ``mpris.*`` row's player to the front, is refused while the screen is
    # locked, and is ignored for any other id.
    command: Literal[
        "volume", "seek", "rate", "play-pause", "next", "previous",
        "seek-back", "seek-forward", "raise",
    ]
    value: float | None = None

    @model_validator(mode="after")
    def validate_value(self) -> "MediaCommandMessage":
        if self.command in {"volume", "seek", "rate"} and self.value is None:
            raise ValueError(f"media command {self.command} requires a value")
        if (
            self.command
            in {"play-pause", "next", "previous", "seek-back", "seek-forward", "raise"}
            and self.value is not None
        ):
            raise ValueError(f"media command {self.command} does not accept a value")
        return self


class SelectViewMessage(BaseModel):
    """Client -> daemon: show the chrome view (deck id) ``view`` in this
    session.

    The reply is a ``deck`` frame with ``view`` set, telling it apart from a
    focus-driven deck (``view: null``). An unknown name replies with the
    focused-app deck, ``view`` set, and ``error: "view not found"``.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["select_view"]
    view: str = Field(min_length=1)


class ClearViewMessage(BaseModel):
    """Client -> daemon: undo ``select_view`` for this session; the reply is
    the focused-app deck with ``view: null``."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["clear_view"]


class KeyMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["key"]
    combo: str


class RaiseWindowMessage(BaseModel):
    """Client -> daemon: raise (focus) a window by the ``window_id`` from a
    ``running_windows`` row. An unknown id is a no-op."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["raise_window"]
    window_id: str = Field(min_length=1)


class ConfirmResponseMessage(BaseModel):
    """Client -> daemon: the user's verdict on a pending
    :class:`ConfirmRequestMessage`. An unknown, expired or superseded
    ``confirm_id`` is a no-op: the action never runs."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["confirm_response"]
    confirm_id: str = Field(min_length=1)
    decision: Literal["confirm", "cancel"]


class EnableEventsMessage(BaseModel):
    """Client -> daemon: subscribe this session to ``event`` pushes.

    ``events`` is an optional allow-list of names; absent means all.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["enable_events"]
    events: list[str] | None = None


class DisableEventsMessage(BaseModel):
    """Client -> daemon: stop ``event`` pushes for this session."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["disable_events"]


class PingMessage(BaseModel):
    """Client -> daemon: a liveness probe, answered at once with a
    :class:`PongMessage`. A browser can't see WebSocket-level pings, so this is
    how it notices a connection that died without closing."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["ping"]


class MprisCommandRequest(BaseModel):
    """Body for ``POST /mpris/{row}/command``.

    A closed set so a malformed request can't reach arbitrary D-Bus
    methods. ``seek-back`` / ``seek-forward`` skip ±10 s; ``rate`` takes the
    playback speed as ``value``, clamped to the player's range. ``raise``
    answers 409 when the player can't be brought to the front and 423 while
    the screen is locked.
    """

    model_config = ConfigDict(extra="forbid")

    command: Literal["play-pause", "next", "previous", "seek-back", "seek-forward", "rate", "raise"]
    value: float | None = None

    @model_validator(mode="after")
    def validate_value(self) -> "MprisCommandRequest":
        if self.command == "rate" and self.value is None:
            raise ValueError("mpris command rate requires a value")
        if self.command != "rate" and self.value is not None:
            raise ValueError(f"mpris command {self.command} does not accept a value")
        return self


ClientMessage = Annotated[
    Union[HelloMessage, PressMessage, JogMessage, JogEndMessage, PadMessage, PadTapMessage, PadDragMessage, TypeMessage, KeyMessage, MediaCommandMessage, SelectViewMessage, ClearViewMessage, RaiseWindowMessage, EnableEventsMessage, DisableEventsMessage, ConfirmResponseMessage, PingMessage],
    Field(discriminator="type"),
]
