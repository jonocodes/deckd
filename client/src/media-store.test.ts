import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useMediaStore } from "./media-store";

describe("useMediaStore", () => {
  afterEach(() => vi.restoreAllMocks());

  // The daemon sends ``position`` as of the send; the client extrapolates
  // from the moment the frame arrived (#226), so the store stamps it.
  it("stamps each frame with its receive time", () => {
    const clock = vi.spyOn(performance, "now").mockReturnValue(1234);
    const { result } = renderHook(() => useMediaStore(new Set(), new Set(["mpris."])));
    act(() => {
      result.current.onUpdate({
        type: "media_state",
        id: "mpris.vlc",
        available: true,
        stale: false,
        playing: true,
        position: 30,
        duration: 200,
      });
    });
    expect(result.current.states["mpris.vlc"]).toMatchObject({ position: 30, received_at: 1234 });

    clock.mockReturnValue(5678);
    act(() => {
      result.current.onUpdate({
        type: "media_state",
        id: "mpris.vlc",
        available: true,
        stale: false,
        playing: true,
        position: 34,
        duration: 200,
      });
    });
    expect(result.current.states["mpris.vlc"]).toMatchObject({ position: 34, received_at: 5678 });
  });
});
