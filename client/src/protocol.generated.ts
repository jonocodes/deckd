/* AUTO-GENERATED from daemon/deckd/protocol.py and daemon/deckd/routes.py
 * by scripts/codegen_protocol_ts.py — do not edit by hand.
 *
 * To change the wire protocol or a route, edit the Python and
 * regenerate via `just gen-protocol` (or this script directly).
 * The drift guard fails CI when the two diverge.
 */


export const PASSWORD_HEADER = "X-Deckd-Password";
/**
 * ``select_view`` ids; each must equal the id of a shipping deck in ``decks/``.
 */
export const WINDOWS_VIEW_ID = "windows";
export const MPRIS_VIEW_ID = "mpris";
export const EDITOR_VIEW_ID = "editor";
/**
 * Private-use close code (mnemonic for HTTP 401). The client keys off it in
 * onclose because a browser may have dropped the rejection frame.
 */
export const WS_CLOSE_UNAUTHORIZED = 4401;
/**
 * ``<meta name=...>`` the daemon stamps into the served shell with its
 * ``client_build``, so a page can tell which build it was loaded from.
 */
export const CLIENT_BUILD_META = "deckd-client-build";
/**
 * The daemon's best-known identity of the currently focused application.
 *
 *     ``app_id`` and ``wm_class`` are the tokens deck ``match`` entries are
 *     compared against; ``title`` is the raw window title. ``is_browser`` is a
 *     best-effort guess from a list of known browser names.
 *     
 */
export type FocusedAppInfo = {

  app_id?: string | null;

  wm_class?: string | null;

  title?: string | null;

  is_browser?: boolean;
};

export type DeckMessage = {

  type: "deck";

  app?: string;

  view?: string | null;

  widgets: Record<string, unknown>[];
  /**
   * ``clip`` drops trailing widgets off-surface; ``shrink-to-fit`` shrinks
   * cells below the size floor so all fit (ADR-0010).
   */
  overflow?: "clip" | "shrink-to-fit";

  jogstrip_enabled?: boolean;
  /**
   * Chrome app badge (ADR-0007), relayed uninterpreted from the deck:
   * ``display_name`` replaces the raw ``app`` token, ``theme`` is a CSS
   * colour that tints the badge, ``icon`` is the same ``{source, name}`` as
   * widget icons.
   */
  display_name?: string | null;

  theme?: string | null;

  icon?: Record<string, unknown> | null;
  /**
   * True when the deck matched a browser's window title (a ``title:``
   * token) and the focused app is a browser. False for a title match on a
   * non-browser or an app-identity match.
   */
  web_app?: boolean;
  /**
   * Non-null when the on-disk decks failed to load; the raw message, for
   * display in place of the widget grid. The daemon keeps serving the
   * last-good decks until the file is fixed.
   */
  error?: string | null;
  /**
   * Human-readable names for the deck and widget behind ``error``, which is
   * a machine-shaped pydantic dump. ``None`` for non-deck errors (e.g. a
   * chrome view not found) and when the daemon can't tell.
   */
  error_deck?: string | null;

  error_widget?: string | null;
  /**
   * ``None`` in headless mode and before the first focus event.
   */
  focused_app?: FocusedAppInfo | null;
  /**
   * True only when focus matched no loaded deck and the default deck is the
   * fallback. Always ``False`` for a pinned deck or view (``?deck=`` or
   * ``select_view``), even if the pin is the default deck.
   */
  is_default?: boolean;
  /**
   * Decides whether a deck's ``primary`` modifier is Ctrl or Cmd.
   */
  host_platform?: "linux" | "macos";
};

/**
 * Daemon -> client push: session lock / screen-blank state.
 *
 *     ``locked`` means credentials are required: the daemon refuses
 *     focus-targeting input. ``blanked`` means the session isn't on screen
 *     (with or without a lock); input stays enabled so a press wakes the
 *     machine.
 *
 *     Pushed on every transition and on connect. Never sent when the backend
 *     can't observe lock state, so both read as false.
 *     
 */
export type StateMessage = {

  type: "state";

  locked: boolean;

  blanked?: boolean;
};

export type MediaStateMessage = {

  type: "media_state";

  id: string;

  available?: boolean;

  stale?: boolean;

  playing?: boolean | null;
  /**
   * constraint: ge=0
   */
  position?: number | null;
  /**
   * constraint: ge=0
   */
  duration?: number | null;
  /**
   * 0..100. For an ``mpris.*`` row it is the player's MPRIS ``Volume`` x 100
   * (capped), ``None`` when the player reports none or is a browser
   * (``firefox.*`` / ``chromium.*``), whose volume is hidden on purpose.
   *
   * constraint: ge=0, le=100
   */
  volume?: number | null;
  /**
   * constraint: gt=0
   */
  rate?: number | null;
  /**
   * MPRIS ``MinimumRate`` / ``MaximumRate``. Speed is controllable only
   * when both are present and ``minimum_rate < maximum_rate``. ``None`` for
   * the VLC widget and for players without a range.
   *
   * constraint: gt=0
   */
  minimum_rate?: number | null;
  /**
   * constraint: gt=0
   */
  maximum_rate?: number | null;

  title?: string | null;

  artist?: string | null;

  album?: string | null;
  /**
   * The track's 1-based number on its album; ``None`` when unknown, and
   * always ``None`` for the VLC widget.
   *
   * constraint: gt=0
   */
  track_number?: number | null;

  art_token?: string | null;
  /**
   * MPRIS-only (``id == "mpris.<suffix>"``); ``None`` for the VLC widget.
   * ``desktop_entry`` is the player's ``.desktop`` basename, if it
   * publishes one. ``can_go_next`` / ``can_go_previous`` mirror MPRIS
   * ``CanGoNext`` / ``CanGoPrevious``.
   */
  desktop_entry?: string | null;

  can_go_next?: boolean | null;

  can_go_previous?: boolean | null;
  /**
   * MPRIS ``CanSeek``. ``None`` means unknown: treat as seekable.
   */
  can_seek?: boolean | null;
  /**
   * MPRIS ``CanControl`` / ``CanPlay`` / ``CanPause``; ``can_control``
   * ``False`` means the player is view-only. ``None`` means unknown: treat
   * as allowed.
   */
  can_control?: boolean | null;

  can_play?: boolean | null;

  can_pause?: boolean | null;
  /**
   * MPRIS ``Identity`` (e.g. "VLC media player"). ``None`` for the VLC
   * widget.
   */
  app_name?: string | null;
  /**
   * Whether a ``raise`` command can bring the player to the front: its
   * window is in the running-windows list, or it reports MPRIS
   * ``CanRaise``. ``None`` for the VLC widget.
   */
  can_raise?: boolean | null;
};

/**
 * Daemon -> client push: a request this session sent was refused.
 *
 *     ``reason`` is a machine-readable token for the client to render its own
 *     copy from:
 *
 *     - ``"unauthorized"``: the ``hello`` had a missing or wrong password. The
 *       socket closes straight after.
 *     - ``"screen_locked"``: an input or press was refused by the lock gate.
 *     - ``"bad_message"``: a frame wasn't valid JSON or didn't match any
 *       client message. ``detail`` names the offending fields, never their
 *       values.
 *     - ``"internal_error"``: the daemon failed handling a valid message.
 *
 *     Only ``unauthorized`` closes the socket; clients should ignore reasons
 *     they don't know.
 *     
 */
export type ErrorMessage = {

  type: "error";

  reason: string;

  detail?: string | null;
};

/**
 * Daemon -> client push: a media command this session issued failed.
 *
 *     Sent only to the requesting session. ``id`` echoes the widget / row id
 *     the command targeted. ``player`` is the human-readable player name
 *     (MPRIS ``Identity`` or the VLC widget's label), falling back to the raw
 *     id. ``retryable`` is ``False`` when the player lacks the capability (no
 *     speed range, can't seek to a position, can't be raised), so a retry
 *     can't help; ``True`` for transient failures such as a vanished player or
 *     a rejected or timed-out call.
 *     
 */
export type MediaErrorMessage = {

  type: "media_error";

  id: string;

  player?: string | null;

  message: string;

  retryable?: boolean;
};

/**
 * Daemon -> client push: an action this session triggered was refused
 *     by the OS.
 *
 *     Sent only to the requesting session. ``permission_denied``: macOS
 *     refused a keystroke or ``applescript:`` action for want of
 *     Accessibility or Automation; ``message`` is user-facing toast text.
 *     ``issue_id`` names the :class:`HealthIssue` with the fix steps, raised
 *     at the same time, except ``automation_app_missing`` (Automation of an
 *     app other than System Events), which has no health issue, so its
 *     ``message`` says where to fix it. ``id`` is the pressed widget's id,
 *     ``None`` for manual-control keys and typed text.
 *     
 */
export type ActionErrorMessage = {

  type: "action_error";

  id?: string | null;

  reason: "permission_denied";

  issue_id: string;

  message: string;
};

/**
 * Daemon -> client push: global media playback state, to every session.
 *
 *     Sent only when a player registers / unregisters or one crosses the
 *     Playing / not-Playing boundary, not on position or metadata changes.
 *     ``available``: at least one MPRIS player is registered. ``playing``: at
 *     least one is Playing; ``playing_count`` is how many.
 *
 *     ``supported`` is false when MPRIS can't work on this host at all (no
 *     ``dbus-fast``, e.g. macOS, or no reachable session bus), which tells a
 *     permanent "unsupported" apart from a transient "no players".
 *     
 */
export type ChromeMediaMessage = {

  type: "chrome_media";

  available: boolean;

  playing: boolean;
  /**
   * constraint: ge=0
   */
  playing_count: number;

  supported?: boolean;
};

/**
 * Daemon -> client push: a sensor widget's live value.
 *
 *     ``source`` echoes the bound sensor so a client with a stale deck can
 *     still tell what the value belongs to. ``stale=True`` means the source
 *     could not refresh (sensor gone, permission denied): ``value`` is not
 *     fresh.
 *     
 */
export type WidgetUpdateMessage = {

  type: "widget_update";

  id: string;

  source: string;

  value: number;

  unit: string;

  stale?: boolean;
};

/**
 * One button's app-mirrored state inside a :class:`WidgetStateMessage`.
 *
 *     ``face`` is 0 for the widget's own label/icon/action and ``n`` for its
 *     ``variants[n-1]``; ``active`` lights the button (the app's matching
 *     toggle is checked).
 *     
 */
export type WidgetFace = {

  id: string;
  /**
   * constraint: ge=0
   */
  face: number;

  active: boolean;
};

/**
 * Daemon -> client push: app-mirrored button faces (ADR-0015).
 *
 *     A full snapshot for one deck: every button whose ``control`` /
 *     ``variants`` matched something in the app. A control button missing
 *     from ``widgets`` shows its own face, unlit. ``deck`` is the deck id the
 *     snapshot belongs to, so a client that has already moved to another
 *     deck drops a late frame. Sent right after each ``deck`` push and on
 *     every change the daemon reads from the app's accessibility tree.
 *     
 */
export type WidgetStateMessage = {

  type: "widget_state";

  deck: string;

  widgets: WidgetFace[];
};

/**
 * Daemon -> client push: a diagnostic event, for an external watcher
 *     subscribed via ``enable_events``; not for display.
 *
 *     Clients should ignore unknown ``name`` values. ``data`` is
 *     event-specific and never carries the shared password or injected input.
 *     
 */
export type EventMessage = {

  type: "event";
  /**
   * constraint: min_length=1
   */
  name: string;

  ts: number;

  data: Record<string, unknown>;
  /**
   * When the daemon had a correlation id for the originating action /
   * request: matches log lines and ``/actions/recent`` entries.
   */
  trace_id?: string | null;
};

export type MacroResultMessage = {

  type: "macro_result";

  id: string;

  outcome: "ok" | "failed-at-step";
  /**
   * constraint: ge=0
   */
  failed_step?: number | null;

  error?: string | null;
};

/**
 * Daemon -> client push: a ``confirm: true`` press, held instead of run.
 *
 *     The daemon waits about 30 seconds for a matching
 *     :class:`ConfirmResponseMessage`. The action itself isn't sent; the
 *     client builds the prompt from the widget in its last ``DeckMessage``.
 *     
 */
export type ConfirmRequestMessage = {

  type: "confirm_request";
  /**
   * constraint: min_length=1
   */
  confirm_id: string;
  /**
   * constraint: min_length=1
   */
  widget_id: string;
};

/**
 * One row in the running-windows list.
 *
 *     ``window_id`` is an opaque handle to echo back in ``raise_window``.
 *     ``label`` is the matched deck's display name, else a name derived from
 *     the window's identity. ``icon`` is the matched deck's icon, ``null``
 *     when no deck matched (a generic glyph would imply every unmatched window
 *     is the same app).
 *     
 */
export type WindowListEntry = {
  /**
   * constraint: min_length=1
   */
  window_id: string;
  /**
   * constraint: min_length=1
   */
  label: string;

  icon?: Record<string, unknown> | null;
};

/**
 * Daemon -> client push: full snapshot of running windows, most
 *     recently used first, to every session regardless of view.
 *
 *     Never sent by a backend that can't enumerate windows.
 *     
 */
export type RunningWindowsMessage = {

  type: "running_windows";

  windows: WindowListEntry[];
};

/**
 * One thing the daemon knows is broken on this host.
 *
 *     ``id`` is a stable key (``accessibility_missing``) to dedupe and dismiss
 *     by. ``fix_steps`` are complete user-facing sentences. ``affects`` lists
 *     the input primitives that silently fail while the issue stands
 *     (``pointer``, ``scroll``, ``key``, ``raise_window``, ``focus``, ...).
 *     
 */
export type HealthIssue = {
  /**
   * constraint: min_length=1
   */
  id: string;

  severity: "error" | "warning";
  /**
   * constraint: min_length=1
   */
  title: string;

  detail: string;

  fix_steps: string[];

  affects: string[];
};

/**
 * Daemon -> client push: the full list of active health issues.
 *
 *     Pushed when the list changes; an empty list clears it. Replayed on
 *     connect only when non-empty, so a client should reset to "no issues" on
 *     every new connection.
 *     
 */
export type HealthMessage = {

  type: "health";

  issues: HealthIssue[];
};

/**
 * Daemon -> client: the reply to a :class:`PingMessage`.
 */
export type PongMessage = {

  type: "pong";
};

export type ServerMessage = DeckMessage | StateMessage | WidgetUpdateMessage | WidgetStateMessage | MediaStateMessage | MediaErrorMessage | ActionErrorMessage | ChromeMediaMessage | EventMessage | MacroResultMessage | ConfirmRequestMessage | RunningWindowsMessage | HealthMessage | PongMessage | ErrorMessage;

export type HelloMessage = {

  type: "hello";

  client?: string;

  token?: string | null;
  /**
   * Shared password; required from non-loopback clients unless the daemon
   * runs with --no-auth.
   */
  password?: string | null;
  /**
   * Pins this session to the named deck regardless of focus (the
   * ``?deck=<name>`` URL param). Ignored if no loaded deck matches.
   */
  deck?: string | null;
  /**
   * Correlation id stamped on this session's recent actions, log lines and
   * events. The ``X-Deckd-Trace`` upgrade header wins over it; absent both,
   * the daemon mints one.
   */
  trace?: string | null;
};

export type PressMessage = {

  type: "press";

  id: string;
};

export type JogMessage = {

  type: "jog";

  id: string;

  delta: number;
};

export type JogEndMessage = {

  type: "jog_end";

  id: string;

  velocity: number;
};

export type PadMessage = {

  type: "pad";

  id: string;

  dx: number;

  dy: number;
};

export type PadTapMessage = {

  type: "pad_tap";

  id: string;

  fingers: number;
};

export type PadDragMessage = {

  type: "pad_drag";

  id: string;

  state: "start" | "end";
};

export type TypeMessage = {

  type: "type";

  text: string;
};

export type MediaCommandMessage = {

  type: "media_command";

  id: string;
  /**
   * ``seek`` is absolute, in seconds (clamped to the track for ``mpris.*``).
   * ``seek-back`` / ``seek-forward`` skip ±10 s. ``volume`` is 0..100
   * (clamped; refused for browser ``mpris.*`` rows). ``raise`` brings an
   * ``mpris.*`` row's player to the front, is refused while the screen is
   * locked, and is ignored for any other id.
   */
  command: "volume" | "seek" | "rate" | "play-pause" | "next" | "previous" | "seek-back" | "seek-forward" | "raise";

  value?: number | null;
};

/**
 * Client -> daemon: show the chrome view (deck id) ``view`` in this
 *     session.
 *
 *     The reply is a ``deck`` frame with ``view`` set, telling it apart from a
 *     focus-driven deck (``view: null``). An unknown name replies with the
 *     focused-app deck, ``view`` set, and ``error: "view not found"``.
 *     
 */
export type SelectViewMessage = {

  type: "select_view";
  /**
   * constraint: min_length=1
   */
  view: string;
};

/**
 * Client -> daemon: undo ``select_view`` for this session; the reply is
 *     the focused-app deck with ``view: null``.
 */
export type ClearViewMessage = {

  type: "clear_view";
};

export type KeyMessage = {

  type: "key";

  combo: string;
};

/**
 * Client -> daemon: raise (focus) a window by the ``window_id`` from a
 *     ``running_windows`` row. An unknown id is a no-op.
 */
export type RaiseWindowMessage = {

  type: "raise_window";
  /**
   * constraint: min_length=1
   */
  window_id: string;
};

/**
 * Client -> daemon: the user's verdict on a pending
 *     :class:`ConfirmRequestMessage`. An unknown, expired or superseded
 *     ``confirm_id`` is a no-op: the action never runs.
 */
export type ConfirmResponseMessage = {

  type: "confirm_response";
  /**
   * constraint: min_length=1
   */
  confirm_id: string;

  decision: "confirm" | "cancel";
};

/**
 * Client -> daemon: subscribe this session to ``event`` pushes.
 *
 *     ``events`` is an optional allow-list of names; absent means all.
 *     
 */
export type EnableEventsMessage = {

  type: "enable_events";

  events?: string[] | null;
};

/**
 * Client -> daemon: stop ``event`` pushes for this session.
 */
export type DisableEventsMessage = {

  type: "disable_events";
};

/**
 * Client -> daemon: a liveness probe, answered at once with a
 *     :class:`PongMessage`. A browser can't see WebSocket-level pings, so this is
 *     how it notices a connection that died without closing.
 */
export type PingMessage = {

  type: "ping";
};

/**
 * Body for ``POST /mpris/{row}/command``.
 *
 *     A closed set so a malformed request can't reach arbitrary D-Bus
 *     methods. ``seek-back`` / ``seek-forward`` skip ±10 s; ``rate`` takes the
 *     playback speed as ``value``, clamped to the player's range. ``raise``
 *     answers 409 when the player can't be brought to the front and 423 while
 *     the screen is locked.
 *     
 */
export type MprisCommandRequest = {

  command: "play-pause" | "next" | "previous" | "seek-back" | "seek-forward" | "rate" | "raise";

  value?: number | null;
};

export type ClientMessage = HelloMessage | PressMessage | JogMessage | JogEndMessage | PadMessage | PadTapMessage | PadDragMessage | TypeMessage | KeyMessage | MediaCommandMessage | SelectViewMessage | ClearViewMessage | RaiseWindowMessage | EnableEventsMessage | DisableEventsMessage | ConfirmResponseMessage | PingMessage;

/**
 * The daemon's URL paths. Fill ``{name}`` segments with ``routePath``.
 */
export const ROUTES = {
  WS: "/ws",
  HEALTH: "/health",
  DIAG: "/diag",
  METRICS: "/metrics",
  RELOAD: "/reload",
  KEYS: "/keys",
  DECKS: "/decks",
  DECK: "/decks/{deck_id}",
  DECK_RENAME: "/decks/{deck_id}/rename",
  SET_DECK: "/deck/{deck_id}",
  ACTIONS_RECENT: "/actions/recent",
  ACTIONS_TRY: "/actions/try",
  MEDIA_ART: "/media/{widget_id}/art",
  MPRIS_ART: "/mpris/{row_id}/art",
  MPRIS_PLAYERS: "/mpris/players",
  MPRIS_EVENTS_RECENT: "/mpris/events/recent",
  MPRIS_COMMAND: "/mpris/{row_id}/command",
  DESKTOP_APPS: "/desktop-apps",
  DESKTOP_APP_ICON: "/desktop-apps/{desktop_id}/icon",
} as const;
