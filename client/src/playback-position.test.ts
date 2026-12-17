/** Client-side playhead extrapolation (issue #226).
 *
 * The daemon sends ``position`` / ``duration`` / ``rate`` as of each
 * ``media_state`` frame and stamps nothing else; the client stamps the
 * frame's receive time (``received_at``) and moves the playhead forward
 * from there while ``playing``:
 *
 *     position + (now − received_at) × rate, clamped to duration
 *
 * Each new frame snaps the playhead back to the daemon's value. A
 * non-positive or missing rate counts as 1× (Firefox reports 0 while
 * paused — ``playing`` decides paused vs playing, never the rate).
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { MediaReading } from "./media-store";
import {
  extrapolatePosition,
  formatTime,
  hasTrackLength,
  progressFraction,
  usePlaybackPosition,
} from "./playback-position";

function reading(extras: Partial<MediaReading> = {}): MediaReading {
  return {
    id: "mpris.vlc",
    available: true,
    stale: false,
    playing: true,
    position: 30,
    duration: 200,
    rate: 1,
    ...extras,
  };
}

describe("extrapolatePosition", () => {
  it.each([
    ["advances while playing", reading(), 2.5, 32.5],
    ["scales by rate", reading({ rate: 1.5 }), 4, 36],
    ["treats a zero rate as 1x (Firefox paused quirk)", reading({ rate: 0 }), 3, 33],
    ["treats a missing rate as 1x", reading({ rate: null }), 3, 33],
    ["freezes while paused", reading({ playing: false }), 60, 30],
    ["freezes when playback state is unknown", reading({ playing: null }), 60, 30],
    ["clamps to the duration", reading({ duration: 31 }), 60, 31],
    ["does not clamp without a duration", reading({ duration: null }), 60, 90],
    ["never runs backwards", reading(), -5, 30],
  ])("%s", (_name, r, elapsed, expected) => {
    expect(extrapolatePosition(r, elapsed)).toBe(expected);
  });

  it("is null when the position is unknown", () => {
    expect(extrapolatePosition(reading({ position: null }), 5)).toBeNull();
    expect(extrapolatePosition(reading({ position: undefined }), 5)).toBeNull();
  });
});

describe("progressFraction", () => {
  it.each([
    [50, 200, 0.25],
    [0, 200, 0],
    [250, 200, 1],
  ])("%s of %s is %s", (position, duration, expected) => {
    expect(progressFraction(position, duration)).toBe(expected);
  });

  it("is null without a positive duration (live streams get no line)", () => {
    expect(progressFraction(10, null)).toBeNull();
    expect(progressFraction(10, undefined)).toBeNull();
    expect(progressFraction(10, 0)).toBeNull();
    expect(progressFraction(null, 200)).toBeNull();
  });
});

describe("hasTrackLength", () => {
  // One predicate for "is there a track length": the progress line, the
  // scrubber's LIVE tag (#228) and the expanded player's ±10 s (#244).
  it.each([
    [null, false],
    [undefined, false],
    [0, false],
    [-1, false],
    [0.001, true],
    [245, true],
  ])("duration %s -> %s", (duration, expected) => {
    expect(hasTrackLength(duration)).toBe(expected);
  });
});

describe("formatTime", () => {
  it.each([
    [0, "0:00"],
    [5.9, "0:05"],
    [83, "1:23"],
    [3725, "1:02:05"],
  ])("%s -> %s", (seconds, expected) => {
    expect(formatTime(seconds)).toBe(expected);
  });
});

describe("usePlaybackPosition", () => {
  let now = 0;
  const clock = () => now;

  beforeEach(() => {
    now = 10_000;
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  function advance(ms: number) {
    act(() => {
      now += ms;
      vi.advanceTimersByTime(ms);
    });
  }

  it("ticks forward from the frame's receive stamp while playing", () => {
    const r = reading({ received_at: 10_000 });
    const { result } = renderHook(() => usePlaybackPosition(r, { now: clock }));
    expect(result.current).toBe(30);
    advance(1000);
    expect(result.current).toBeCloseTo(31, 5);
    advance(1500);
    expect(result.current).toBeCloseTo(32.5, 5);
  });

  it("snaps to each new frame", () => {
    let r = reading({ received_at: 10_000 });
    const { result, rerender } = renderHook(() => usePlaybackPosition(r, { now: clock }));
    advance(3000);
    expect(result.current).toBeCloseTo(33, 5);
    // The user seeked back in the app: the next frame says 12 s.
    r = reading({ position: 12, received_at: now });
    rerender();
    expect(result.current).toBe(12);
    advance(1000);
    expect(result.current).toBeCloseTo(13, 5);
  });

  it("stays put while paused and does not keep a timer running", () => {
    const r = reading({ playing: false, received_at: 10_000 });
    const { result } = renderHook(() => usePlaybackPosition(r, { now: clock }));
    advance(5000);
    expect(result.current).toBe(30);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("resumes from the resumed frame, not from the paused one", () => {
    let r = reading({ playing: false, received_at: 10_000 });
    const { result, rerender } = renderHook(() => usePlaybackPosition(r, { now: clock }));
    advance(60_000);
    r = reading({ playing: true, position: 30, received_at: now });
    rerender();
    expect(result.current).toBe(30);
    advance(2000);
    expect(result.current).toBeCloseTo(32, 5);
  });

  it("anchors an unstamped reading (fixtures, stories) at first render", () => {
    const r = reading();
    const { result } = renderHook(() => usePlaybackPosition(r, { now: clock }));
    expect(result.current).toBe(30);
    advance(2000);
    expect(result.current).toBeCloseTo(32, 5);
  });

  it("is null without a reading or a position", () => {
    const { result: none } = renderHook(() => usePlaybackPosition(undefined, { now: clock }));
    expect(none.current).toBeNull();
    const r = reading({ position: null });
    const { result } = renderHook(() => usePlaybackPosition(r, { now: clock }));
    expect(result.current).toBeNull();
  });

  it("clears its timer on unmount", () => {
    const r = reading({ received_at: 10_000 });
    const { unmount } = renderHook(() => usePlaybackPosition(r, { now: clock }));
    expect(vi.getTimerCount()).toBe(1);
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });
});
