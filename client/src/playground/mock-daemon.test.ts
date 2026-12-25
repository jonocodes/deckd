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
import type { MediaState, ServerMessage } from "../protocol";
import { MockDaemon } from "./mock-daemon";

let started: MockDaemon | null = null;

function makeDaemon() {
  const frames: ServerMessage[] = [];
  const daemon = new MockDaemon((msg) => frames.push(msg));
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
    vi.useRealTimers();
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
