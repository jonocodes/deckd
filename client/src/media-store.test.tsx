import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { useMediaStore } from "./media-store";
import type { MediaState } from "./protocol";

const IDS = new Set<string>(["music"]);
const PREFIXES = new Set<string>(["mpris."]);

function frame(id: string, available: boolean, title?: string): MediaState {
  return { type: "media_state", id, available, stale: false, title: title ?? null };
}

describe("useMediaStore removal frames", () => {
  // The daemon signals "this player left the bus" with a ``media_state``
  // carrying ``available: false`` for the ``mpris.<suffix>`` row (#227
  // review). The store must drop the row, not cache the tombstone.
  it("drops an mpris row on an available:false frame", () => {
    const { result } = renderHook(() => useMediaStore(IDS, PREFIXES));
    act(() => {
      result.current.onUpdate(frame("mpris.vlc", true, "A"));
      result.current.onUpdate(frame("mpris.spotify", true, "B"));
    });
    act(() => result.current.onUpdate(frame("mpris.vlc", false)));
    expect(Object.keys(result.current.states)).toEqual(["mpris.spotify"]);
  });

  it("re-adds a returning player at the tail, matching the daemon's row order", () => {
    const { result } = renderHook(() => useMediaStore(IDS, PREFIXES));
    act(() => {
      result.current.onUpdate(frame("mpris.vlc", true));
      result.current.onUpdate(frame("mpris.spotify", true));
    });
    act(() => result.current.onUpdate(frame("mpris.vlc", false)));
    act(() => result.current.onUpdate(frame("mpris.vlc", true)));
    expect(Object.keys(result.current.states)).toEqual(["mpris.spotify", "mpris.vlc"]);
  });

  it("keeps a non-mpris widget's available:false state (the VLC card shows it)", () => {
    const { result } = renderHook(() => useMediaStore(IDS, PREFIXES));
    act(() => result.current.onUpdate(frame("music", false)));
    expect(result.current.states.music?.available).toBe(false);
  });

  it("ignores a removal frame for a row it never had", () => {
    const { result } = renderHook(() => useMediaStore(IDS, PREFIXES));
    const before = result.current.states;
    act(() => result.current.onUpdate(frame("mpris.ghost", false)));
    expect(result.current.states).toBe(before);
  });
});
