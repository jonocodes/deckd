from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .decks import Icon


# Wire-side chrome-view identifiers (issues #120, #50, #100). The daemon
# resolves ``select_view: <VIEW>`` to the deck whose ``id`` is the same
# string — today, ``decks/windows.yaml``, ``decks/mpris.yaml``,
# ``decks/editor.yaml``. Hard-coding the literal here (rather than
# scattered through component code) keeps the wire surface and the
# deck loader in lockstep: a rename in either place surfaces as a
# codegen drift error, not silent breakage (#76). Constants are
# defined as plain module attributes so they show up alongside the
# message types and survive a Python -> TypeScript codegen pass without
# extra plumbing.
WINDOWS_VIEW_ID = "windows"
MPRIS_VIEW_ID = "mpris"
EDITOR_VIEW_ID = "editor"


class FocusedAppInfo(BaseModel):
    """The daemon's best-known identity of the currently focused application.

    Carries the fields the editor's new-deck creation flow (#104) needs to
    prefill ``match`` tokens for the detect-and-offer prompt and the
    browser-vs-site branch. None when the daemon has not yet seen a focus
    event (headless, start-up race).

    ``app_id`` and ``wm_class`` are the desktop-identity tokens the deck
    matcher compares against ``match`` entries. ``title`` is the raw window
    title. ``is_browser`` gates the two-prefill browser branch — its value
    is the daemon's best-effort substring match against a maintained browser
    marker list (:func:`deckd.platform.AppInfo.is_browser`).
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
    # Overflow behaviour for the client's reflow (ADR-0010): ``clip`` drops
    # trailing widgets off-surface, ``shrink-to-fit`` shrinks cells below the
    # band floor so all fit. Relayed from the deck's ``overflow`` field.
    overflow: Literal["clip", "shrink-to-fit"] = "clip"
    jogstrip_enabled: bool = True
    # Chrome app badge (ADR-0007), relayed opaquely. The client renders a
    # branded pill in the always-on bottom strip from these three:
    # ``display_name`` replaces the raw ``app`` match token, ``theme`` tints
    # the badge, ``icon`` is the ``{source, name}`` dispatch widgets use.
    # The daemon never interprets them.
    display_name: str | None = None
    theme: str | None = None
    icon: Icon | None = None
    # True when this deck was resolved as a *web app*: it matched the focused
    # browser's window title (a ``title:`` token) AND the focused app is a
    # browser. The client renders a small globe on the badge. Derived by the
    # daemon, never authored in YAML — a plain title match on a non-browser
    # (or an app-identity match) leaves this false.
    web_app: bool = False
    # Non-null when the on-disk decks failed to load. The client renders the
    # message in place of the widget grid; the daemon keeps the last-good
    # decks live so a fix on disk restores service without a restart.
    error: str | None = None
    # Structured companions to ``error`` (issue #64): the human-readable
    # deck name and the offending widget, when the daemon could identify
    # them. The raw ``error`` text (a pydantic dump) is precise but
    # machine-shaped; these let the client say *which deck* and *which
    # widget* in plain language. Both are ``None`` for non-deck errors
    # (e.g. a chrome-view not found) and when the location is unknown.
    error_deck: str | None = None
    error_widget: str | None = None
    # The currently focused app's identity, populated when the daemon has a
    # focus backend (never in headless mode). ``None`` before the first focus
    # event arrives. The editor's new-deck creation flow (#104) uses this to
    # prefill ``match`` tokens for the detect-and-offer prompt and the
    # browser-vs-site branch.
    focused_app: FocusedAppInfo | None = None
    # True only on a genuine focus-driven fallback to the default deck —
    # i.e. the resolution missed every loaded deck and ``store.default()``
    # was returned. The client uses this to render the live program next to
    # the deck name (issues #116 / #123, stage 1). Forced ``False``
    # whenever the daemon is serving a pinned deck/view (demo
    # ``?deck=`` pin or chrome ``select_view`` pin), even if the pinned
    # deck happens to be the default — a pin means "frozen, don't report
    # what's underneath".
    is_default: bool = False
    # The OS the daemon runs on (#251). The client's key-hint caption reads
    # it to show a deck's ``primary`` modifier as Ctrl or Cmd, the way the
    # daemon will actually send it. Defaults to linux so a frame from an
    # older daemon reads as before.
    host_platform: Literal["linux", "macos"] = "linux"


class StateMessage(BaseModel):
    """Daemon -> client push: two-state session screen awareness (issue
    #160).

    Two states, not one: ``locked`` means *credentials required* (drives
    the daemon-side refusal of focus-targeting input and the client's
    lock takeover), ``blanked`` means *the session isn't on the screen*
    (GNOME screen blank, with or without Automatic Screen Lock) and
    drives only the client's soft "wake" treatment — input stays enabled
    so a press wakes the machine.

    Pushed on every transition **and** replayed in the connect snapshot
    (``SERVER.push_session_state_snapshot``) so a phone joining mid-lock
    isn't stuck showing a stale deck. Never sent at all when the
    backend can't observe lock state (no ``session_lock`` /
    ``session_blank`` capability) — the client's default false then
    reads as "not aware", and no lock view can strand on-screen.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["state"]
    locked: bool
    blanked: bool = False


class BrightnessMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["brightness"]
    value: int = Field(ge=0, le=255)


class MediaStateMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["media_state"]
    id: str
    available: bool = False
    stale: bool = True
    playing: bool | None = None
    position: float | None = Field(default=None, ge=0)
    duration: float | None = Field(default=None, ge=0)
    # 0..100. For an ``mpris.*`` row it is the player's own MPRIS
    # ``Volume`` x 100 (capped at 100; issue #229), ``None`` when the
    # player reports none or is a browser (``firefox.*`` / ``chromium.*``),
    # whose volume is hidden on purpose.
    volume: int | None = Field(default=None, ge=0, le=100)
    rate: float | None = Field(default=None, gt=0)
    # MPRIS ``MinimumRate`` / ``MaximumRate`` (issue #230). The expanded
    # player shows speed chips only when both are present and
    # ``minimum_rate < maximum_rate``, and only the chips inside the range.
    # ``None`` for the VLC widget path and for players without a range.
    minimum_rate: float | None = Field(default=None, gt=0)
    maximum_rate: float | None = Field(default=None, gt=0)
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    # The track's 1-based number on its album (issue #231), shown as
    # ``Album · Track 3`` in the expanded now-playing player. Filled from
    # MPRIS ``xesam:trackNumber`` (or VLC's ``xesam:tracknumber`` string);
    # ``None`` when unknown, and always ``None`` for the VLC widget path.
    track_number: int | None = Field(default=None, gt=0)
    art_token: str | None = None
    # MPRIS-only fields populated only for ``id == "mpris.<suffix>"``
    # state messages (issue #52). The VLC path leaves them ``None``.
    # ``desktop_entry`` is the bus's reported ``.desktop`` basename
    # (or ``None`` when the player doesn't publish one); the browser
    # uses it to look up an app icon. ``can_go_next`` /
    # ``can_go_previous`` mirror MPRIS ``CanGoNext`` /
    # ``CanGoPrevious`` so the browser can grey out the matching
    # transport controls.
    desktop_entry: str | None = None
    can_go_next: bool | None = None
    can_go_previous: bool | None = None
    # MPRIS ``CanSeek``; ``False`` greys out the row's skip-back /
    # skip-forward (±10 s) buttons. ``None`` (unknown) leaves them live.
    can_seek: bool | None = None
    # MPRIS ``CanControl`` / ``CanPlay`` / ``CanPause`` (issue #232).
    # ``can_control`` ``False`` makes the row and expanded player
    # view-only; ``can_play`` / ``can_pause`` ``False`` disable
    # play-pause when it would play / pause. ``None`` (unknown) leaves
    # the controls live.
    can_control: bool | None = None
    can_play: bool | None = None
    can_pause: bool | None = None
    # The player's human-readable name from the MPRIS root interface's
    # ``Identity`` (e.g. "Firefox", "VLC media player"); the browser
    # renders it as a per-row header. ``None`` for the VLC widget path.
    app_name: str | None = None
    # Whether deckd can bring the player to the front (#233): its window
    # is in the running-windows list, or it reports MPRIS ``CanRaise``.
    # The expanded player's app name is a "show on desktop" button only
    # while this is ``True``. ``None`` for the VLC widget path.
    can_raise: bool | None = None


class ErrorMessage(BaseModel):
    """Daemon -> client push: a fatal connection-level error.

    Sent to a non-loopback client whose ``hello`` omitted or got the
    shared password wrong (issue #16); the socket is closed straight
    after. The client swaps in the password gate. The ``reason`` is a
    short machine-readable token (``"unauthorized"`` today); the client
    renders its own copy. The two sides keep the reason set in lockstep
    through this Pydantic model — a typo in the literal would surface
    as a codegen drift error (#76).
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["error"]
    reason: str


class MediaErrorMessage(BaseModel):
    """Daemon -> client push: a media command the client issued failed
    (issue #64).

    The client's media surfaces (the VLC ``media`` widget and the
    ``nowplaying`` rows) are fire-and-forget: a command to a player that
    disappeared between the last snapshot and the tap, or one the player
    rejected, previously vanished into a daemon log. This frame tells the
    *requesting* session what happened so it can explain which player
    was affected and offer a retry — it is not broadcast (the failure is
    a consequence of one session's action).

    ``id`` echoes the widget / row id the command targeted (the same id
    the client sent), so the client can correlate and re-send. ``player``
    is the human-readable player name (MPRIS ``Identity``, or the VLC
    widget's label); the daemon falls back to the raw id when it can't
    name the player, but the field stays nullable so an older server
    leaves the client's own fallback reachable. ``retryable`` is ``True``
    for every failure the daemon reports today (a vanished player or a
    rejected call can both succeed on a retry) and defaults to ``True``;
    it is reserved for a future failure a retry can't help.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["media_error"]
    id: str
    player: str | None = None
    message: str
    retryable: bool = True


class ActionErrorMessage(BaseModel):
    """Daemon -> client push: an action this session triggered was refused
    by the OS (issue #196).

    Sent only to the *requesting* session, like ``media_error``: the
    failure is a consequence of one session's press. Today the one
    ``reason`` is ``permission_denied`` (macOS refused the keystroke or
    an ``applescript:`` action for want of Accessibility or Automation);
    the client shows ``message`` as a toast. ``issue_id`` names the
    :class:`HealthIssue` with the fix steps, which the daemon raises at
    the same time — except ``automation_app_missing`` (a script refused
    Automation of an app other than System Events), which has no banner,
    so its ``message`` says where to fix it. ``id`` is the pressed
    widget's id, ``None`` for manual-control keys and typed text.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["action_error"]
    id: str | None = None
    reason: Literal["permission_denied"]
    issue_id: str
    message: str


class ChromeMediaMessage(BaseModel):
    """Daemon -> client push: the chrome media icon's passive
    playback-state snapshot (issue #47).

    Sent by the daemon whenever the meaning of the indicator changes —
    a player registered / unregistered, or a ``PlaybackStatus`` flipped
    across the Playing ↔ non-Playing boundary. The client tints the
    media icon when ``playing`` is true and leaves it outlined
    otherwise. Position / Metadata updates that don't flip ``playing``
    never produce a frame (debounce by event type).

    Pushed to every connected session regardless of which view the
    client has pinned — the indicator is global chrome, not
    per-session. ``available`` is true when at least one MPRIS
    player is registered; ``playing`` is true when at least one is
    in ``PlaybackStatus == Playing``; ``playing_count`` carries the
    number currently in Playing so a future per-player / count-style
    indicator has the raw tally without a separate wire message.

    ``supported`` is false when the MPRIS surface can't work on this
    host at all — ``dbus-fast`` isn't installed (macOS, or Linux without
    the ``[dbus]`` extra) or the configured backend failed to reach a
    session bus. It defaults to true so an older client, or a
    frame built before this field existed, reads as "supported" and
    behaves exactly as before. The client uses it to pick between two
    empty states that would otherwise be indistinguishable: "no media
    players detected" (transient) and "unsupported on this platform"
    (structural) — the same distinction the running-windows list makes
    (issue #120, decision 8).
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["chrome_media"]
    available: bool
    playing: bool
    playing_count: int = Field(ge=0)
    supported: bool = True


class WidgetUpdateMessage(BaseModel):
    """Daemon->client push: a meter widget's live value (issue #40).

    The daemon sends one of these to every connected session whenever a
    sensor the session has subscribed to produces a new reading.
    ``id`` is the widget id from the active deck; ``source`` echoes
    the bound sensor name so a client with a stale deck can still tell
    what the value belongs to; ``unit`` rides along so the client
    doesn't have to know a per-source unit registry.

    ``stale=True`` means the source could not refresh (sensor
    disappeared, permission denied); the client renders an "unknown"
    treatment and keeps the bar at its last-known position. We send
    ``stale=True`` explicitly rather than dropping the message so the
    UI can stop claiming the value is fresh.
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
    """Daemon -> client push: a diagnostic event (issue #73).

    Fires on focus changes, deck reloads, action attempts,
    authentication outcomes, and MPRIS player / playback transitions.
    The client renders nothing on receipt — the events are observability
    fodder for an external watcher that has subscribed to this
    session's stream.

    Unknown ``name`` values are ignored on the client (clients key off
    a switch in their message dispatcher). ``data`` is event-specific
    and never carries the shared password or injected input.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["event"]
    name: str = Field(min_length=1)
    ts: float
    data: dict
    #: When the daemon had a correlation id for the originating
    #: action / request, it rides along so a watcher can correlate the
    #: event to log lines / ``/actions/recent`` entries / the
    #: structured-log feed.
    trace_id: str | None = None


class MacroResultMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["macro_result"]
    id: str
    outcome: Literal["ok", "failed-at-step"]
    failed_step: int | None = Field(default=None, ge=0)
    error: str | None = None


class ConfirmRequestMessage(BaseModel):
    """Daemon -> client push: ask for a confirmation before running an
    action (issues #69 / #107).

    Fires on a ``confirm: true`` press *instead of* running the action.
    The daemon mints ``confirm_id``, stores the pending action in
    session-scoped state, and waits up to ~30 seconds for a matching
    :class:`ConfirmResponseMessage`. The client renders a confirmation
    prompt naming the widget (``widget_id``); the widget's action /
    command text is *not* sent over the wire — the client already holds
    it from the last ``DeckMessage`` and generates the prompt text
    locally (no custom copy from the daemon).
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["confirm_request"]
    confirm_id: str = Field(min_length=1)
    widget_id: str = Field(min_length=1)


class WindowListEntry(BaseModel):
    """One row in the running-windows list (issues #116 / #120 / #126).

    ``window_id`` is the per-session opaque string handle minted by the
    platform extension on enumeration (#119) — the client echoes it on
    tap (stage 3, #122) but never parses it. ``label`` is the
    daemon-derived display string: matched deck's ``display_name`` on
    a hit, else a raw identity fallback (``wm_class`` then ``app_id``
    then ``title``, last resort). ``icon`` mirrors the matched deck's
    icon when present and is ``null`` on a default-fallback row — the
    absence is honest (a generic terminal glyph would imply every xterm
    is the same xterm; the list is per-window precisely so they're not).
    """

    model_config = ConfigDict(extra="forbid")

    window_id: str = Field(min_length=1)
    label: str = Field(min_length=1)
    icon: Icon | None = None


class RunningWindowsMessage(BaseModel):
    """Daemon -> client push: the chrome windows list's snapshot
    (issues #116 / #120 / #126).

    Full-snapshot per push, MRU-sorted (per #119). Pushed to every
    connected session regardless of which view the client has pinned —
    the list reflects global reality; every session holds a fresh
    snapshot so a view switch is instant (no spinner, no
    ``select_view`` round-trip-fetch). Same graceful-degradation as
    ``ChromeMediaMessage``: backends whose ``capabilities()`` does not
    include ``"watch_windows"`` never produce a frame.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["running_windows"]
    windows: list[WindowListEntry]


class HealthIssue(BaseModel):
    """One thing the daemon knows is broken on this host (issue #195).

    Platform-neutral: a backend mints these from whatever it can probe
    (macOS Accessibility trust and Automation of System Events today;
    Linux ``uinput`` access is a follow-up). ``id`` is a stable machine
    key (``accessibility_missing``) the client can dedupe and dismiss by. ``fix_steps`` are complete,
    user-facing sentences that name the exact app to grant and the
    Settings path. ``affects`` lists the input primitives that silently
    fail while the issue stands (``pointer``, ``scroll``, ``key``,
    ``raise_window``, ``focus``, ...).
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    severity: Literal["error", "warning"]
    title: str = Field(min_length=1)
    detail: str
    fix_steps: list[str]
    affects: list[str]


class HealthMessage(BaseModel):
    """Daemon -> client push: the full list of active health issues (#195).

    Full snapshot, pushed only when the list changes; an empty list is
    what clears the client's banner. Replayed on connect only when the
    list is non-empty, so the client resets to "no issues" on every new
    connection before that replay can arrive.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["health"]
    issues: list[HealthIssue]


ServerMessage = Annotated[
    Union[DeckMessage, StateMessage, BrightnessMessage, WidgetUpdateMessage, WidgetStateMessage, MediaStateMessage, MediaErrorMessage, ActionErrorMessage, ChromeMediaMessage, EventMessage, MacroResultMessage, ConfirmRequestMessage, RunningWindowsMessage, HealthMessage, ErrorMessage],
    Field(discriminator="type"),
]


class HelloMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["hello"]
    client: str = "web"
    token: str | None = None
    # Shared password (issue #16). Required whenever the daemon runs with auth
    # on; validated by the server before the hello frame reaches ``_dispatch``.
    # Omitted only when the daemon was started with --no-auth.
    password: str | None = None
    # Optional demo pin (``?deck=<name>`` in the client URL): forces this one
    # session to the named deck regardless of host focus, so a demo device can
    # be parked on a view. Ignored if the name doesn't match a loaded deck.
    deck: str | None = None
    # Issue #73: client-supplied correlation id. When set, every
    # diagnostic surface touched by this session (recent-action
    # entries, log fields, event pushes) carries this id so an AI
    # agent can correlate the connection to its own watcher. The
    # ``X-Deckd-Trace`` upgrade header takes precedence when both are
    # present; absent both, the daemon mints a fresh short id.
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
    # ``seek`` is an absolute seek in seconds: the VLC card's position
    # slider, and the now-playing expanded player's scrubber for
    # ``mpris.*`` ids (MPRIS ``SetPosition``, clamped to the track — #228).
    # ``seek-back`` / ``seek-forward`` are the expanded player's relative
    # ±10 s skips, value-less like the rest of the MPRIS transport.
    # ``raise`` brings an ``mpris.*`` row's player to the front (#233):
    # deckd's own window raise, else MPRIS ``Raise``; refused while the
    # screen is locked. ``volume`` (0..100) also drives an ``mpris.*`` row's
    # own volume (issue #229); the daemon clamps it and refuses browser
    # rows. ``raise`` is ignored for any other id.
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
    """Client -> daemon: ask the server to render a chrome view (issue #50).

    The named view is the ``id`` of a deck whose ``match`` token is the
    same string (e.g. ``mpris`` resolves to the ``mpris.yaml`` shipping
    deck). The server pushes the resolved deck with ``view`` set to
    the requested name, so the client can tell focus-driven decks
    (``view: null``) from client-requested chrome views. An unknown
    name pushes the current focused-app deck with ``view`` set and
    ``error: "view not found"`` so the client can show the failure
    without losing the chrome context.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["select_view"]
    view: str = Field(min_length=1)


class ClearViewMessage(BaseModel):
    """Client -> daemon: revert to the focused-app deck (issue #50).

    Undoes a prior ``select_view`` for this session only; other sessions
    keep whatever view they have selected (or none). The server pushes
    the current focused-app deck with ``view: null``.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["clear_view"]


class KeyMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["key"]
    combo: str


class RaiseWindowMessage(BaseModel):
    """Client -> daemon: raise (focus) an open window by its id (#122).

    The user tapped a row in the running-windows chrome list; the client
    echoes back the opaque ``window_id`` the daemon minted into that
    row's ``running_windows`` frame (#119). The daemon routes it to the
    active backend's ``raise_window``; backends that can't enumerate /
    raise never produce the list in the first place, so a stray id here
    is a no-op at worst. The client pairs this with a ``clear_view`` to
    close the overlay (stage 3, #122).
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["raise_window"]
    window_id: str = Field(min_length=1)


class ConfirmResponseMessage(BaseModel):
    """Client -> daemon: the user's verdict on a pending
    :class:`ConfirmRequestMessage` (issues #69 / #107).

    ``decision`` is a literal verb over a bare bool, mirroring the
    ``MediaCommandMessage`` idiom (``"play-pause"`` not ``True``). The
    daemon looks up the pending action by ``confirm_id``: an unknown /
    expired / superseded token is a no-op (the action never runs). On
    ``"confirm"`` the daemon re-enters the normal ``run_action`` path;
    on ``"cancel"`` the pending action is dropped without side effects.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["confirm_response"]
    confirm_id: str = Field(min_length=1)
    decision: Literal["confirm", "cancel"]


class EnableEventsMessage(BaseModel):
    """Client -> daemon: subscribe this session to the diagnostic event
    stream (issue #73).

    Adds the session to the server's per-session subscriber list. Until
    the client opts in, no diagnostic events are pushed. A re-sent
    ``enable_events`` is a no-op. ``events`` is the optional allow-list;
    when absent, every published event name is delivered.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["enable_events"]
    events: list[str] | None = None


class DisableEventsMessage(BaseModel):
    """Client -> daemon: stop the diagnostic event stream for this
    session (issue #73). Mirrors :class:`EnableEventsMessage`."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["disable_events"]


class MprisCommandRequest(BaseModel):
    """Body for ``POST /mpris/{row}/command`` (issue #72).

    ``play-pause``, ``next``, ``previous``, ``seek-back`` and
    ``seek-forward`` (±10 s), plus ``rate`` with a ``value`` (the
    playback speed, clamped to the player's range — #230), are
    dispatched to the MPRIS backend — the dispatch table is
    intentionally small enough that a bug or a typo in the wire shape
    can't invoke arbitrary D-Bus methods. ``raise`` brings the player to
    the front (#233): deckd's own window raise when the player's window
    is open, else MPRIS ``Raise`` when the player reports ``CanRaise``;
    409 when neither is possible, 423 while the screen is locked.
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
    Union[HelloMessage, PressMessage, JogMessage, JogEndMessage, PadMessage, PadTapMessage, PadDragMessage, TypeMessage, KeyMessage, MediaCommandMessage, SelectViewMessage, ClearViewMessage, RaiseWindowMessage, EnableEventsMessage, DisableEventsMessage, ConfirmResponseMessage],
    Field(discriminator="type"),
]
