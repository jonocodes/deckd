/* Everything the client knows from the daemon, and the one place each server
 * message changes it. The real socket, the playground's mock daemon and demo
 * fixtures all feed the same ``ServerMessage``s through here. */
import { applyMediaState, type MediaReadings } from "./media-store";
import { applyWidgetUpdate, markAllStale, type MeterReadings } from "./meter-store";
import type {
  HealthIssue,
  ServerActionError,
  ServerChromeMedia,
  ServerDeck,
  ServerMediaError,
  ServerMessage,
  ServerState,
  ServerWindowListEntry,
} from "./protocol";
import { wireDeckToServer, wireWindowsToServer } from "./protocol";
import { facesFromMessage, type WidgetFaces } from "./widget-state";

export type PendingConfirm = { confirmId: string; widgetId: string };

export type ClientState = {
  deck: ServerDeck | null;
  /** Keyed by deck so a late frame for the deck we just left never restyles the new one. */
  widgetFaces: WidgetFaces | null;
  meterReadings: MeterReadings;
  mediaStates: MediaReadings;
  chromeMedia: ServerChromeMedia | null;
  runningWindows: ServerWindowListEntry[] | undefined;
  session: ServerState | null;
  mediaError: ServerMediaError | null;
  actionError: ServerActionError | null;
  healthIssues: HealthIssue[];
  pendingConfirm: PendingConfirm | null;
};

export const EMPTY_CLIENT_STATE: ClientState = {
  deck: null,
  widgetFaces: null,
  meterReadings: {},
  mediaStates: {},
  chromeMedia: null,
  runningWindows: undefined,
  session: null,
  mediaError: null,
  actionError: null,
  healthIssues: [],
  pendingConfirm: null,
};

/** ``receivedAt`` is the client clock on arrival; the now-playing playhead
 * extrapolates from it. */
export function applyServerMessage(state: ClientState, msg: ServerMessage, receivedAt: number): ClientState {
  switch (msg.type) {
    case "deck":
      return { ...state, deck: wireDeckToServer(msg) };
    case "widget_state":
      return { ...state, widgetFaces: facesFromMessage(msg) };
    case "widget_update": {
      const meterReadings = applyWidgetUpdate(state.meterReadings, msg);
      return meterReadings === state.meterReadings ? state : { ...state, meterReadings };
    }
    case "media_state": {
      const mediaStates = applyMediaState(state.mediaStates, msg, receivedAt);
      return mediaStates === state.mediaStates ? state : { ...state, mediaStates };
    }
    case "chrome_media":
      return { ...state, chromeMedia: msg };
    case "running_windows":
      return { ...state, runningWindows: wireWindowsToServer(msg.windows) ?? [] };
    case "state":
      return { ...state, session: msg };
    // Both toasts sit in the same spot, so the newer failure replaces the older one.
    case "media_error":
      return { ...state, mediaError: msg, actionError: null };
    case "action_error":
      return { ...state, actionError: msg, mediaError: null };
    case "health":
      return { ...state, healthIssues: msg.issues };
    case "confirm_request":
      return { ...state, pendingConfirm: { confirmId: msg.confirm_id, widgetId: msg.widget_id } };
    case "error":
      // We missed the lock transition. The connection itself is fine.
      if (msg.reason === "screen_locked") {
        return { ...state, session: { type: "state", locked: true, blanked: false } };
      }
      return state;
    case "event":
    case "macro_result":
    case "pong":
      return state;
  }
}

export type ClientAction =
  | { type: "received"; msg: ServerMessage; at: number }
  | { type: "dismiss_media_error" }
  | { type: "dismiss_action_error" }
  | { type: "dismiss_confirm" }
  | { type: "connection_lost" };

export function clientReducer(state: ClientState, action: ClientAction): ClientState {
  switch (action.type) {
    case "received":
      return applyServerMessage(state, action.msg, action.at);
    case "dismiss_media_error":
      return state.mediaError ? { ...state, mediaError: null } : state;
    case "dismiss_action_error":
      return state.actionError ? { ...state, actionError: null } : state;
    case "dismiss_confirm":
      return state.pendingConfirm ? { ...state, pendingConfirm: null } : state;
    case "connection_lost": {
      const meterReadings = markAllStale(state.meterReadings);
      return meterReadings === state.meterReadings ? state : { ...state, meterReadings };
    }
  }
}

export function seedClientState(base: ClientState, messages: readonly ServerMessage[], at: number): ClientState {
  return messages.reduce((state, msg) => applyServerMessage(state, msg, at), base);
}
