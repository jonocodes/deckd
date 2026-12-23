import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { useMeterStore } from "./meter-store";

const IDS = new Set<string>(["cpu_percent"]);

beforeEach(() => window.localStorage.clear());
afterEach(() => window.localStorage.clear());

describe("useMeterStore identity stability", () => {
  // ``onUpdate`` is in the socket effect's dependency array: a fresh identity
  // per render or per push reconnects the socket in a tight loop, never open
  // long enough to authenticate, so the password gate never appears.
  it("keeps onUpdate referentially stable across renders", () => {
    const { result, rerender } = renderHook(() => useMeterStore(IDS));
    const first = result.current.onUpdate;
    rerender();
    rerender();
    expect(result.current.onUpdate).toBe(first);
  });

  it("keeps onUpdate stable even after a readings push re-renders the hook", () => {
    const { result } = renderHook(() => useMeterStore(IDS));
    const before = result.current.onUpdate;
    act(() => {
      result.current.onUpdate({
        type: "widget_update",
        id: "cpu_percent",
        source: "cpu_percent",
        value: 42,
        unit: "%",
        stale: false,
      });
    });
    // The store object may get a new identity; ``onUpdate`` must not.
    expect(result.current.readings.cpu_percent?.value).toBe(42);
    expect(result.current.onUpdate).toBe(before);
  });
});
