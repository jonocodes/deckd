/** Now-playing control gating (issue #232). Each MPRIS flag, plus the
 * unknown (``null`` / absent) case, which always stays live. */
import { describe, expect, it } from "vitest";

import type { MediaReading } from "./media-store";
import { commandEnabled, isViewOnly } from "./nowplaying-gating";
import type { NowPlayingCommand } from "./NowPlayingTransport";

const ALL: NowPlayingCommand[] = ["previous", "seek-back", "play-pause", "seek-forward", "next"];

function reading(extras: Partial<MediaReading> = {}): MediaReading {
  return { id: "mpris.vlc", available: true, stale: false, playing: true, ...extras };
}

function enabled(r: MediaReading): Record<NowPlayingCommand, boolean> {
  return Object.fromEntries(ALL.map((c) => [c, commandEnabled(r, c)])) as Record<NowPlayingCommand, boolean>;
}

describe("isViewOnly", () => {
  it("is true only when CanControl is false", () => {
    expect(isViewOnly(reading({ can_control: false }))).toBe(true);
    expect(isViewOnly(reading({ can_control: true }))).toBe(false);
    expect(isViewOnly(reading({ can_control: null }))).toBe(false);
    expect(isViewOnly(reading())).toBe(false);
  });
});

describe("commandEnabled", () => {
  it("keeps every control live when no flag is reported", () => {
    for (const playing of [true, false, null]) {
      expect(Object.values(enabled(reading({ playing })))).toEqual(ALL.map(() => true));
    }
  });

  it("CanControl false disables every control, whatever the other flags say", () => {
    const r = reading({
      can_control: false,
      can_play: true,
      can_pause: true,
      can_seek: true,
      can_go_next: true,
      can_go_previous: true,
    });
    expect(Object.values(enabled(r))).toEqual(ALL.map(() => false));
    expect(commandEnabled({ ...r, playing: false }, "play-pause")).toBe(false);
  });

  it("CanControl true leaves the per-control flags in charge", () => {
    const r = reading({ can_control: true, can_go_next: false });
    expect(enabled(r)).toEqual({
      previous: true,
      "seek-back": true,
      "play-pause": true,
      "seek-forward": true,
      next: false,
    });
  });

  it("CanPause false disables play-pause only while playing (it would pause)", () => {
    expect(commandEnabled(reading({ playing: true, can_pause: false }), "play-pause")).toBe(false);
    expect(commandEnabled(reading({ playing: false, can_pause: false }), "play-pause")).toBe(true);
  });

  it("CanPlay false disables play-pause only while paused or stopped (it would play)", () => {
    expect(commandEnabled(reading({ playing: false, can_play: false }), "play-pause")).toBe(false);
    expect(commandEnabled(reading({ playing: true, can_play: false }), "play-pause")).toBe(true);
  });

  it("an unknown playback state counts as not playing, matching the Play icon the button shows", () => {
    expect(commandEnabled(reading({ playing: null, can_play: false }), "play-pause")).toBe(false);
    expect(commandEnabled(reading({ playing: null, can_pause: false }), "play-pause")).toBe(true);
  });

  it("CanPlay / CanPause don't touch the other controls", () => {
    const r = reading({ playing: true, can_pause: false, can_play: false });
    expect(enabled(r)).toEqual({
      previous: true,
      "seek-back": true,
      "play-pause": false,
      "seek-forward": true,
      next: true,
    });
  });

  it("CanGoPrevious / CanGoNext / CanSeek false disable their own buttons", () => {
    expect(enabled(reading({ can_go_previous: false })).previous).toBe(false);
    expect(enabled(reading({ can_go_next: false })).next).toBe(false);
    const noSeek = enabled(reading({ can_seek: false }));
    expect([noSeek["seek-back"], noSeek["seek-forward"]]).toEqual([false, false]);
  });

  it("raise is live only when the daemon says it can raise the player, and never on a view-only one", () => {
    expect(commandEnabled(reading({ can_raise: true }), "raise")).toBe(true);
    expect(commandEnabled(reading({ can_raise: false }), "raise")).toBe(false);
    expect(commandEnabled(reading({ can_raise: null }), "raise")).toBe(false);
    expect(commandEnabled(reading(), "raise")).toBe(false);
    // #232: CanControl false disables every expanded-player control,
    // bring-to-front included (the mockup's kiosk player).
    expect(commandEnabled(reading({ can_raise: true, can_control: false }), "raise")).toBe(false);
  });
});
