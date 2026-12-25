import { describe, expect, it } from "vitest";

import {
  applyServerMessage,
  clientReducer,
  EMPTY_CLIENT_STATE,
  seedClientState,
  type ClientState,
} from "./client-state";
import type { HealthIssue, ServerMessage } from "./protocol";

// Typed against the generated union, so a protocol.py change that breaks a
// shape fails tsc here rather than drifting silently.
const DECK = {
  type: "deck",
  app: "gimp",
  display_name: "GIMP",
  widgets: [{ id: "paintbrush", kind: "button", label: "Paintbrush" }],
  jogstrip_enabled: true,
} satisfies ServerMessage;
const MEDIA_ERROR = {
  type: "media_error",
  id: "mpris.vlc",
  player: "VLC",
  message: "Seek failed",
  retryable: true,
} satisfies ServerMessage;
const ACTION_ERROR = {
  type: "action_error",
  id: "new-window",
  reason: "permission_denied",
  issue_id: "accessibility_missing",
  message: "Key press blocked: deckd.app needs Accessibility permission.",
} satisfies ServerMessage;

const apply = (msg: ServerMessage, state: ClientState = EMPTY_CLIENT_STATE, at = 0) =>
  applyServerMessage(state, msg, at);

describe("applyServerMessage", () => {
  it("deck: replaces the deck", () => {
    const state = apply(DECK);
    expect(state.deck).toEqual(DECK);
    expect(apply({ ...DECK, app: "firefox" }, state).deck?.app).toBe("firefox");
  });

  it("widget_state: keys the faces by deck (ADR-0015)", () => {
    const state = apply({ type: "widget_state", deck: "gimp", widgets: [{ id: "paintbrush", face: 1, active: true }] });
    expect(state.widgetFaces).toEqual({ deck: "gimp", byId: { paintbrush: { id: "paintbrush", face: 1, active: true } } });
  });

  it("widget_update: records the reading by source, and an unchanged push changes nothing", () => {
    const frame = { type: "widget_update", id: "cpu", source: "cpu_percent", value: 58, unit: "%" } satisfies ServerMessage;
    const state = apply(frame);
    expect(state.meterReadings).toEqual({ cpu_percent: { value: 58, unit: "%", stale: false } });
    expect(apply(frame, state)).toBe(state);
  });

  it("media_state: records the player with its receive time", () => {
    const frame = { type: "media_state", id: "mpris.vlc", available: true, playing: true, position: 30, duration: 200 } satisfies ServerMessage;
    const state = apply(frame, EMPTY_CLIENT_STATE, 1234);
    expect(state.mediaStates["mpris.vlc"]).toMatchObject({ playing: true, position: 30, received_at: 1234 });
  });

  it("media_state: an unknown player leaving changes nothing", () => {
    const state = apply(DECK);
    expect(apply({ type: "media_state", id: "mpris.ghost", available: false }, state)).toBe(state);
  });

  it("chrome_media: replaces the indicator", () => {
    const frame = { type: "chrome_media", available: true, playing: true, playing_count: 1, supported: true } satisfies ServerMessage;
    expect(apply(frame).chromeMedia).toEqual(frame);
  });

  it("running_windows: replaces the list", () => {
    const windows = [
      { window_id: "w1", label: "Firefox", icon: { source: "simple-icons", name: "firefox" } },
      { window_id: "w2", label: "Terminal" },
    ];
    expect(apply({ type: "running_windows", windows }).runningWindows).toEqual(windows);
  });

  it("state: tracks lock and blank", () => {
    expect(apply({ type: "state", locked: false, blanked: true }).session).toEqual({ type: "state", locked: false, blanked: true });
  });

  it("error screen_locked: reads as locked (we missed the transition)", () => {
    expect(apply({ type: "error", reason: "screen_locked" }).session).toEqual({ type: "state", locked: true, blanked: false });
  });

  it("other errors change nothing", () => {
    const state = apply(DECK);
    expect(apply({ type: "error", reason: "bad_message" }, state)).toBe(state);
  });

  it("media_error and action_error share one toast slot: the newer replaces the older", () => {
    const media = apply(MEDIA_ERROR);
    expect(media.mediaError).toEqual(MEDIA_ERROR);
    const action = apply(ACTION_ERROR, media);
    expect(action.actionError).toEqual(ACTION_ERROR);
    expect(action.mediaError).toBeNull();
    expect(apply(MEDIA_ERROR, action).actionError).toBeNull();
  });

  it("health: replaces the issue list", () => {
    const issue: HealthIssue = {
      id: "accessibility_missing",
      severity: "error",
      title: "Accessibility permission missing",
      detail: "deckd.app can't send keys.",
      fix_steps: ["Open System Settings"],
      affects: ["key"],
    };
    const state = apply({ type: "health", issues: [issue] });
    expect(state.healthIssues).toEqual([issue]);
    expect(apply({ type: "health", issues: [] }, state).healthIssues).toEqual([]);
  });

  it("confirm_request: holds the prompt", () => {
    expect(apply({ type: "confirm_request", confirm_id: "c1", widget_id: "shutdown" }).pendingConfirm).toEqual({
      confirmId: "c1",
      widgetId: "shutdown",
    });
  });

  it.each<ServerMessage>([
    { type: "event", name: "focus", ts: 1, data: {} },
    { type: "macro_result", id: "m", outcome: "ok" },
    { type: "pong" },
  ])("$type changes nothing", (msg) => {
    const state = apply(DECK);
    expect(apply(msg, state)).toBe(state);
  });
});

describe("clientReducer local actions", () => {
  const withEverything = seedClientState(
    EMPTY_CLIENT_STATE,
    [
      MEDIA_ERROR,
      { type: "confirm_request", confirm_id: "c1", widget_id: "shutdown" },
      { type: "widget_update", id: "cpu", source: "cpu_percent", value: 58, unit: "%" },
    ],
    0,
  );

  it("routes a received frame through applyServerMessage", () => {
    expect(clientReducer(EMPTY_CLIENT_STATE, { type: "received", msg: DECK, at: 0 }).deck).toEqual(DECK);
  });

  it("dismisses each toast and the confirm prompt", () => {
    expect(clientReducer(withEverything, { type: "dismiss_media_error" }).mediaError).toBeNull();
    expect(clientReducer(apply(ACTION_ERROR), { type: "dismiss_action_error" }).actionError).toBeNull();
    expect(clientReducer(withEverything, { type: "dismiss_confirm" }).pendingConfirm).toBeNull();
    expect(clientReducer(EMPTY_CLIENT_STATE, { type: "dismiss_media_error" })).toBe(EMPTY_CLIENT_STATE);
  });

  it("connection_lost marks meter readings stale", () => {
    const lost = clientReducer(withEverything, { type: "connection_lost" });
    expect(lost.meterReadings.cpu_percent?.stale).toBe(true);
    expect(clientReducer(lost, { type: "connection_lost" })).toBe(lost);
  });
});

describe("seedClientState", () => {
  it("folds messages in order over the base state", () => {
    const state = seedClientState(EMPTY_CLIENT_STATE, [DECK, { ...DECK, app: "firefox" }], 0);
    expect(state.deck?.app).toBe("firefox");
  });
});
