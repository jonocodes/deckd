import { describe, expect, it } from "vitest";

import { applyMediaState, visibleMediaStates, type MediaReadings } from "./media-store";
import type { MediaState } from "./protocol";

function frame(id: string, available: boolean, title?: string): MediaState {
  return { type: "media_state", id, available, stale: false, title: title ?? null };
}

const feed = (frames: MediaState[], start: MediaReadings = {}) =>
  frames.reduce((states, f) => applyMediaState(states, f, 0), start);

describe("applyMediaState", () => {
  // The daemon sends ``position`` as of the send; the client extrapolates
  // from the moment the frame arrived, so each reading carries it.
  it("stamps each frame with its receive time", () => {
    const playing = { type: "media_state", id: "mpris.vlc", available: true, stale: false, playing: true, duration: 200 } as const;
    let states = applyMediaState({}, { ...playing, position: 30 }, 1234);
    expect(states["mpris.vlc"]).toMatchObject({ position: 30, received_at: 1234 });
    states = applyMediaState(states, { ...playing, position: 34 }, 5678);
    expect(states["mpris.vlc"]).toMatchObject({ position: 34, received_at: 5678 });
  });

  // A player leaving the bus arrives as ``available: false``; drop the row
  // rather than cache the tombstone.
  it("drops an mpris row on an available:false frame", () => {
    const states = feed([frame("mpris.vlc", true, "A"), frame("mpris.spotify", true, "B"), frame("mpris.vlc", false)]);
    expect(Object.keys(states)).toEqual(["mpris.spotify"]);
  });

  it("re-adds a returning player at the tail, matching the daemon's row order", () => {
    const states = feed([
      frame("mpris.vlc", true),
      frame("mpris.spotify", true),
      frame("mpris.vlc", false),
      frame("mpris.vlc", true),
    ]);
    expect(Object.keys(states)).toEqual(["mpris.spotify", "mpris.vlc"]);
  });

  it("keeps a non-mpris widget's available:false state (the VLC card shows it)", () => {
    expect(feed([frame("music", false)]).music?.available).toBe(false);
  });

  it("ignores a removal frame for a row it never had", () => {
    const before = feed([frame("mpris.vlc", true)]);
    expect(applyMediaState(before, frame("mpris.ghost", false), 0)).toBe(before);
  });
});

describe("visibleMediaStates", () => {
  it("keeps rows for on-screen widget ids and matching prefixes only", () => {
    const states = feed([frame("music", true), frame("mpris.vlc", true), frame("elsewhere", true)]);
    expect(Object.keys(visibleMediaStates(states, new Set(["music"]), new Set(["mpris."])))).toEqual([
      "music",
      "mpris.vlc",
    ]);
  });
});
