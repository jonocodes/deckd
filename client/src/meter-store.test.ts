import { renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import {
  applyWidgetUpdate,
  loadPersistedReadings,
  markAllStale,
  usePersistReadings,
  visibleReadings,
  type MeterReadings,
} from "./meter-store";
import type { ServerWidgetUpdate } from "./protocol";

const reading = (value: number, stale = false): ServerWidgetUpdate => ({
  type: "widget_update",
  id: "cpu_percent",
  source: "cpu_percent",
  value,
  unit: "%",
  stale,
});

beforeEach(() => window.localStorage.clear());
afterEach(() => window.localStorage.clear());

describe("applyWidgetUpdate", () => {
  // An unchanged 1 Hz push must not re-render every meter.
  it("returns the same object for an unchanged reading", () => {
    const once = applyWidgetUpdate({}, reading(42));
    expect(applyWidgetUpdate(once, reading(42))).toBe(once);
    expect(applyWidgetUpdate(once, reading(43)).cpu_percent?.value).toBe(43);
  });

  it("follows the daemon's stale flag", () => {
    expect(applyWidgetUpdate({}, reading(7, true)).cpu_percent?.stale).toBe(true);
  });
});

describe("markAllStale", () => {
  it("marks every reading stale on disconnect, and a later frame revives it", () => {
    const stale = markAllStale(applyWidgetUpdate({}, reading(7)));
    expect(stale.cpu_percent).toEqual({ value: 7, unit: "%", stale: true });
    expect(markAllStale(stale)).toBe(stale);
    expect(applyWidgetUpdate(stale, reading(7)).cpu_percent?.stale).toBe(false);
  });
});

describe("visibleReadings", () => {
  it("drops sources no widget on screen shows", () => {
    const readings: MeterReadings = {
      cpu_percent: { value: 1, unit: "%", stale: false },
      mem_percent: { value: 2, unit: "%", stale: false },
    };
    expect(Object.keys(visibleReadings(readings, new Set(["cpu_percent"])))).toEqual(["cpu_percent"]);
    expect(visibleReadings(readings, new Set(["cpu_percent", "mem_percent"]))).toBe(readings);
  });
});

describe("persistence", () => {
  it("writes readings that change after mount and loads them back as stale", () => {
    const initial: MeterReadings = { seeded: { value: 9, unit: "%", stale: false } };
    const { rerender } = renderHook(({ readings }) => usePersistReadings(readings), {
      initialProps: { readings: initial },
    });
    rerender({ readings: applyWidgetUpdate(initial, reading(42)) });
    expect(loadPersistedReadings()).toEqual({ cpu_percent: { value: 42, unit: "%", stale: true } });
  });
});
