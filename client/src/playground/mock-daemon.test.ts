/** MockDaemon behaviour, including the app-switch seam.
 *
 * The mock is the Playground's whole backend, so its behavioural
 * contracts are worth pinning: it starts on the music app, it ticks
 * deterministically, its frames are ones the client reducer accepts, and a
 * ``raise_window`` (what the app-switcher sends) re-resolves focus and pushes
 * the newly focused app's deck, as the daemon's focus watcher does on a real
 * desktop.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EMPTY_CLIENT_STATE, seedClientState } from "../client-state";
import { DEMO_DECKS, DEMO_NAMES, getDemoMessages, MEDIA_DEMO_STATES, METER_DEMO_SEEDS } from "../demo";
import type { MediaState, ServerMessage } from "../protocol";
import { MockDaemon } from "./mock-daemon";

let started: MockDaemon | null = null;

function makeDaemon(fixture?: ServerMessage[]) {
  const frames: ServerMessage[] = [];
  const daemon = new MockDaemon((msg) => frames.push(msg), fixture);
  started = daemon;
  const of = <T extends ServerMessage["type"]>(type: T) =>
    frames.filter((f): f is Extract<ServerMessage, { type: T }> => f.type === type);
  const media = () => of("media_state") as MediaState[];
  return { daemon, frames, of, media };
}

describe("MockDaemon", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    started?.stop();
    started = null;
    window.history.replaceState(null, "", "/");
    vi.useRealTimers();
  });

  it.each(DEMO_NAMES)("preserves the initial frames for ?demo=%s", (name) => {
    window.history.replaceState(null, "", "/?demo=" + name);
    const seed = getDemoMessages();
    const { daemon, frames } = makeDaemon(seed);
    daemon.start();
    expect(frames).toEqual(seed);
    expect(seedClientState(EMPTY_CLIENT_STATE, frames, 0).deck).not.toBeNull();
  });

  it("ticks only visible meters in a named demo without adding the playground roster", () => {
    window.history.replaceState(null, "", "/?demo=meter");
    const seed = getDemoMessages();
    const { daemon, frames } = makeDaemon(seed);
    daemon.start();
    const initial = seedClientState(EMPTY_CLIENT_STATE, frames, 0);
    expect(initial.deck?.app).toBe(DEMO_DECKS.meter.app);
    expect(initial.runningWindows).toBeUndefined();
    expect(initial.meterReadings.cpu_percent.value).toBe(METER_DEMO_SEEDS.cpu_percent.value);
    frames.length = 0;
    vi.advanceTimersByTime(1000);
    const later = seedClientState(initial, frames, 1000);
    expect(frames.map((frame) => frame.type === "widget_update" && frame.source)).toEqual([
      "cpu_percent", "mem_percent",
    ]);
    expect(later.meterReadings.cpu_percent.value).not.toBe(initial.meterReadings.cpu_percent.value);
    expect(later.deck).toBe(initial.deck);
    daemon.stop();
    frames.length = 0;
    vi.advanceTimersByTime(1000);
    expect(frames).toHaveLength(0);
  });

  it("shares fixture values and lets a manual brightness setting take over", () => {
    const { daemon, frames } = makeDaemon();
    daemon.start();
    const initial = seedClientState(EMPTY_CLIENT_STATE, frames, 0);
    expect(initial.mediaStates["music-media"].title).toBe(MEDIA_DEMO_STATES[0].title);
    frames.length = 0;
    daemon.send({ type: "raise_window", window_id: "lights" });
    vi.advanceTimersByTime(1000);
    const later = seedClientState(initial, frames, 1000);
    expect(later.meterReadings.brightness.value).not.toBe(initial.meterReadings.brightness.value);
    frames.length = 0;
    daemon.send({ type: "press", id: "off" });
    vi.advanceTimersByTime(2000);
    expect(seedClientState(later, frames, 3000).meterReadings.brightness.value).toBe(0);
  });

  it("starts focused on the music app and publishes the app roster", () => {
    const { daemon, of } = makeDaemon();
    daemon.start();
    expect(of("deck").at(0)?.app).toBe("Music");
    expect(of("running_windows").at(0)?.windows.map((w) => w.label)).toEqual(["Music", "Lights", "Firefox"]);
  });

  it("opens with frames the client reducer accepts", () => {
    const { daemon, frames } = makeDaemon();
    daemon.start();
    const state = seedClientState(EMPTY_CLIENT_STATE, frames, 0);
    expect(state.deck?.app).toBe("Music");
    expect(state.runningWindows?.map((w) => w.window_id)).toEqual(["music", "lights", "browser"]);
    expect(state.mediaStates["music-media"]?.playing).toBe(true);
    expect(state.meterReadings.brightness?.value).toBe(60);
    expect(state.chromeMedia?.playing).toBe(true);
  });

  it("advances playback while playing (a single deterministic clock)", () => {
    const { daemon, media } = makeDaemon();
    daemon.start();
    const before = media().at(-1)?.position ?? 0;
    vi.advanceTimersByTime(1000);
    expect(media().at(-1)?.position).toBe(before + 1);
  });

  it("re-resolves focus and pushes the deck and window order on raise_window", () => {
    const { daemon, frames } = makeDaemon();
    daemon.start();
    frames.length = 0;
    daemon.send({ type: "raise_window", window_id: "lights" });
    const state = seedClientState(EMPTY_CLIENT_STATE, frames, 0);
    expect(state.deck?.app).toBe("Lights");
    expect(state.runningWindows?.[0]?.window_id).toBe("lights");
  });

  it("pauses the clock on the focused deck's play/pause press", () => {
    const { daemon, media } = makeDaemon();
    daemon.start();
    daemon.send({ type: "press", id: "music-media" });
    const paused = media().at(-1);
    expect(paused?.playing).toBe(false);
    vi.advanceTimersByTime(1000);
    expect(media().at(-1)?.position).toBe(paused?.position);
  });

  it("stops ticking after stop()", () => {
    const { daemon, frames } = makeDaemon();
    daemon.start();
    vi.advanceTimersByTime(500);
    const count = frames.length;
    daemon.stop();
    vi.advanceTimersByTime(2000);
    expect(frames.length).toBe(count);
  });
});
