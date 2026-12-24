import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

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

describe("useMeterStore staleness", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  const push = (
    result: { current: ReturnType<typeof useMeterStore> },
    value: number,
    stale = false,
  ) =>
    act(() => {
      result.current.onUpdate({
        type: "widget_update",
        id: "cpu_percent",
        source: "cpu_percent",
        value,
        unit: "%",
        stale,
      });
    });

  // The daemon pushes only on change, so a steady sensor sends one frame.
  it("keeps a steady reading live while connected", () => {
    const { result } = renderHook(() => useMeterStore(IDS));
    push(result, 0);
    act(() => vi.advanceTimersByTime(31_000));
    expect(result.current.readings.cpu_percent?.stale).toBe(false);
  });

  it("marks every reading stale on disconnect, and a later frame revives it", () => {
    const { result } = renderHook(() => useMeterStore(IDS));
    push(result, 7);
    act(() => result.current.markAllStale());
    expect(result.current.readings.cpu_percent).toEqual({ value: 7, unit: "%", stale: true });
    push(result, 7);
    expect(result.current.readings.cpu_percent?.stale).toBe(false);
  });

  it("follows the daemon's stale flag", () => {
    const { result } = renderHook(() => useMeterStore(IDS));
    push(result, 7, true);
    expect(result.current.readings.cpu_percent?.stale).toBe(true);
  });
});
