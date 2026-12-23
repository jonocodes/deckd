import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ServerWidgetUpdate } from "./protocol";

export type MeterReading = {
  value: number;
  unit: string;
  stale: boolean;
};

const METER_KEY_PREFIX = "deckd.meter.";
// A sensor that never re-pushes (e.g. unavailable) mustn't show its last value as current forever.
const STALE_AFTER_S = 10;

/** A lazy ``useState`` initializer, so the first render shows the last value instead of flashing "—". */
function loadInitial(): Record<string, MeterReading> {
  if (typeof window === "undefined") return {};
  const initial: Record<string, MeterReading> = {};
  for (let i = 0; i < window.localStorage.length; i++) {
    const key = window.localStorage.key(i);
    if (!key || !key.startsWith(METER_KEY_PREFIX)) continue;
    try {
      const parsed = JSON.parse(window.localStorage.getItem(key) ?? "null");
      if (
        parsed &&
        typeof parsed.value === "number" &&
        typeof parsed.unit === "string"
      ) {
        // Older entries have no ``source`` field; their key suffix stands in.
        const srcKey =
          typeof parsed.source === "string" && parsed.source
            ? parsed.source
            : key.slice(METER_KEY_PREFIX.length);
        initial[srcKey] = {
          value: parsed.value,
          unit: parsed.unit,
          stale: true,
        };
      }
    } catch {
      // ignore corrupted entries
    }
  }
  return initial;
}

/** Keyed by sensor source, not widget id, so one ``stats`` widget can show
 * several sources and widgets sharing a source share one value. */
export function useMeterStore(activeSources: ReadonlySet<string>) {
  const [readings, setReadings] = useState<Record<string, MeterReading>>(loadInitial);
  // Lets the stale interval read readings without re-creating the timer on every push.
  const readingsRef = useRef(readings);
  readingsRef.current = readings;

  const onUpdate = useCallback((m: ServerWidgetUpdate) => {
    setReadings((prev) => {
      // An unchanged 1 Hz push would otherwise re-render every meter and
      // re-fire the cell's transition animation.
      const existing = prev[m.source];
      const stale = m.stale ?? false;
      if (
        existing &&
        existing.value === m.value &&
        existing.stale === stale &&
        existing.unit === m.unit
      ) {
        return prev;
      }
      const next = {
        ...prev,
        [m.source]: { value: m.value, unit: m.unit, stale },
      };
      try {
        window.localStorage.setItem(
          `${METER_KEY_PREFIX}${m.source}`,
          JSON.stringify({ value: m.value, unit: m.unit, stale, source: m.source }),
        );
      } catch {
        // Private mode / quota: stay in memory only.
      }
      return next;
    });
  }, []);

  useEffect(() => {
    const id = window.setInterval(() => {
      const cur = readingsRef.current;
      let changed = false;
      const next: Record<string, MeterReading> = { ...cur };
      for (const [wid, r] of Object.entries(cur)) {
        if (!r.stale) {
          next[wid] = { ...r, stale: true };
          changed = true;
        }
      }
      if (changed) setReadings(next);
    }, STALE_AFTER_S * 1000);
    return () => window.clearInterval(id);
  }, []);

  // A render-time memo, not an effect: an effect-based reap would render
  // once with stale entries, then again.
  const visibleReadings = useMemo(() => {
    if (readings === EMPTY_RECORD) return readings;
    let filtered: Record<string, MeterReading> | null = null;
    for (const source of Object.keys(readings)) {
      if (!activeSources.has(source)) {
        filtered = filtered ?? { ...readings };
        delete filtered[source];
      }
    }
    return filtered ?? readings;
  }, [readings, activeSources]);

  const reading = useCallback(
    (source: string): MeterReading | null => readings[source] ?? null,
    [readings],
  );

  // Callers that only feed frames must depend on the stable ``onUpdate``,
  // not this object, or the socket effect reconnects on every reading.
  return useMemo(
    () => ({ reading, readings: visibleReadings, onUpdate }),
    [reading, visibleReadings, onUpdate],
  );
}

const EMPTY_RECORD: Record<string, MeterReading> = Object.freeze({});

export const _INTERNAL = { METER_KEY_PREFIX };
