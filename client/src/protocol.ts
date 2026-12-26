/* Wire types and ROUTES are generated from daemon/deckd/protocol.py and
 * routes.py (edit the Python side, then `just gen-protocol`). Schema-layer
 * types (Widget, Icon) are hand-curated mirrors of daemon/deckd/decks.py; the
 * daemon's validators backstop the editor's save path. */

import type {
  FocusedAppInfo,
  DeckMessage,
  StateMessage,
  WidgetUpdateMessage,
  WidgetStateMessage,
  MediaStateMessage,
  ChromeMediaMessage,
  ErrorMessage,
  MediaErrorMessage,
  ActionErrorMessage,
  MacroResultMessage,
  ConfirmRequestMessage,
  RunningWindowsMessage,
  HealthMessage,
  HelloMessage,
  PressMessage,
  JogMessage,
  JogEndMessage,
  PadMessage,
  PadTapMessage,
  PadDragMessage,
  TypeMessage,
  KeyMessage,
  MediaCommandMessage,
  SelectViewMessage,
  ClearViewMessage,
  RaiseWindowMessage,
  ConfirmResponseMessage,
  WindowListEntry,
} from "./protocol.generated";
export {
  WINDOWS_VIEW_ID,
  MPRIS_VIEW_ID,
  EDITOR_VIEW_ID,
  WS_CLOSE_UNAUTHORIZED,
  CLIENT_BUILD_META,
  PASSWORD_HEADER,
  ROUTES,
} from "./protocol.generated";
export type {
  FocusedAppInfo,
  DeckMessage,
  StateMessage,
  WidgetUpdateMessage,
  WidgetStateMessage,
  WidgetFace,
  MediaStateMessage,
  MediaErrorMessage,
  ActionErrorMessage,
  ChromeMediaMessage,
  EventMessage,
  MacroResultMessage,
  ConfirmRequestMessage,
  WindowListEntry,
  RunningWindowsMessage,
  HealthIssue,
  HealthMessage,
  PongMessage,
  ServerMessage,
  HelloMessage,
  PressMessage,
  JogMessage,
  JogEndMessage,
  PadMessage,
  PadTapMessage,
  PadDragMessage,
  TypeMessage,
  KeyMessage,
  MediaCommandMessage,
  SelectViewMessage,
  ClearViewMessage,
  RaiseWindowMessage,
  EnableEventsMessage,
  DisableEventsMessage,
  ConfirmResponseMessage,
  PingMessage,
  MprisCommandRequest,
  ErrorMessage,
  ClientMessage,
} from "./protocol.generated";

/** Relayed opaquely by the daemon; the client owns the source registry. */
export type Icon = { source: string; name: string };

export type Metric = { source: string; label?: string | null };

export type MediaHttp = { host?: string; port?: number; password_ref?: string | null };
export type MediaControl = "play" | "previous" | "next" | "volume" | "position" | "speed";
export type NowPlayingEmptyState = "show" | "hide";

/** ``[w, h]`` column/row span, or ``"full"`` to take the whole surface. */
export type WidgetSize = [number, number] | "full";
export type Widget = {
  id: string;
  kind: "button" | "blank" | "jogstrip" | "trackpad" | "meter" | "stats" | "media" | "nowplaying";
  label?: string | null;
  icon?: Icon | null;
  size?: WidgetSize | null;
  color?: string | null;
  action?: Record<string, unknown> | null;
  /** When present, ``action`` is ignored. */
  macro?: { steps: { type: string; value: string }[]; continue_on_error?: boolean } | null;
  source?: string | null;
  min?: number | null;
  max?: number | null;
  metrics?: Metric[] | null;
  controls?: MediaControl[] | null;
  media_http?: MediaHttp | null;
  previous_action?: Record<string, unknown> | null;
  next_action?: Record<string, unknown> | null;
  volume_up_action?: Record<string, unknown> | null;
  volume_down_action?: Record<string, unknown> | null;
  empty_state?: NowPlayingEmptyState | null;
  /** Optional because fixtures omit it (the daemon always sends it); compare with ``=== true``. */
  confirm?: boolean;
  /** A glob over the app's own toggle labels; the daemon lights the button while it's checked. */
  control?: string | null;
  /** ``widget_state`` face n is ``variants[n-1]``. */
  variants?: Variant[] | null;
};

export type Variant = {
  control: string;
  label?: string | null;
  icon?: Icon | null;
  color?: string | null;
  action: Record<string, unknown>;
};

// A standalone interface, not Omit+&: the intersection form won't widen
// back to DeckMessage.
export interface ServerDeck {
  type: "deck";
  app?: string;
  view?: string | null;
  widgets: Widget[];
  overflow?: "clip" | "shrink-to-fit";
  jogstrip_enabled?: boolean;
  display_name?: string | null;
  theme?: string | null;
  icon?: Icon | null;
  web_app?: boolean;
  error?: string | null;
  /** Null/absent for non-deck errors (e.g. a chrome view not found). */
  error_deck?: string | null;
  error_widget?: string | null;
  focused_app?: FocusedAppInfo | null;
  is_default?: boolean;
  host_platform?: "linux" | "macos";
}
export type ServerState = StateMessage;
export type ServerWidgetUpdate = WidgetUpdateMessage;
export type ServerWidgetState = WidgetStateMessage;
export type ServerChromeMedia = ChromeMediaMessage;
export type ServerError = ErrorMessage;
export type ServerMediaError = MediaErrorMessage;
export type ServerActionError = ActionErrorMessage;
export type ServerMacroResult = MacroResultMessage;
export type ServerConfirmRequest = ConfirmRequestMessage;
export type ServerHealth = HealthMessage;
// Standalone interface for the same reason as ServerDeck.
export interface ServerWindowListEntry {
  window_id: string;
  label: string;
  icon?: Icon | null;
}
export type ServerRunningWindows = Omit<RunningWindowsMessage, "windows"> & {
  windows: ServerWindowListEntry[];
};
export type MediaState = MediaStateMessage;

export type ClientHello = HelloMessage;
export type ClientPress = PressMessage;
export type ClientJog = JogMessage;
export type ClientJogEnd = JogEndMessage;
export type ClientPad = PadMessage;
export type ClientPadTap = PadTapMessage;
export type ClientPadDrag = PadDragMessage;
export type ClientType = TypeMessage;
export type ClientKey = KeyMessage;
export type ClientMediaCommand = MediaCommandMessage;
export type ClientSelectView = SelectViewMessage;
export type ClientClearView = ClearViewMessage;
export type ClientRaiseWindow = RaiseWindowMessage;
export type ClientConfirmResponse = ConfirmResponseMessage;

// The wire carries ``widgets`` / ``icon`` as opaque blobs; these keep the
// casts to the typed shapes in one place.

export function wireDeckToServer(msg: DeckMessage): ServerDeck {
  return msg as unknown as ServerDeck;
}

export function wireWindowsToServer(
  windows: WindowListEntry[] | undefined,
): ServerWindowListEntry[] | undefined {
  return windows as unknown as ServerWindowListEntry[] | undefined;
}

export function widgetById(
  deck: DeckMessage,
  id: string,
): Widget | undefined {
  return (deck.widgets as unknown as Widget[]).find((w) => w.id === id);
}

type RouteParams<T extends string> = T extends `${string}{${infer P}}${infer Rest}`
  ? P | RouteParams<Rest>
  : never;

/** A ``ROUTES`` path with its ``{name}`` segments filled, URI-encoded. */
export function routePath<T extends string>(
  template: T,
  params: Record<RouteParams<T>, string>,
): string {
  return template.replace(/\{(\w+)\}/g, (_, name: RouteParams<T>) => encodeURIComponent(params[name]));
}
