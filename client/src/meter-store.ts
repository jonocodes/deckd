import { useEffect, useRef } from "react";
import type { ServerDeck, ServerWidgetUpdate } from "./protocol";

export type MeterReading = {
  value: number;
  unit: string;
  stale: boolean;
};

/** Keyed by sensor source, not widget id, so one ``stats`` widget can show
 * several sources and widgets sharing a source share one value.
 *
 * A reading is live until the daemon flags it stale or the connection drops
 * (``markAllStale``). The daemon pushes only on change, so how long a value
 * has gone unchanged says nothing about its freshness. */
export type MeterReadings = Record<string, MeterReading>;

const METER_KEY_PREFIX = "deckd.meter.";

export function meterSources(deck: ServerDeck | null): Set<string> {
  const sources = new Set<string>();
  for (const widget of deck?.widgets ?? []) {
    if (widget.kind === "meter" && widget.source) sources.add(widget.source);
    if (widget.kind === "stats") {
      for (const metric of widget.metrics ?? []) if (metric.source) sources.add(metric.source);
    }
  }
  return sources;
}

/** Read at startup, so the first render shows the last value instead of flashing "—". */
export function loadPersistedReadings(): MeterReadings {
  if (typeof window === "undefined") return {};
  const initial: MeterReadings = {};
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

export function applyWidgetUpdate(prev: MeterReadings, m: ServerWidgetUpdate): MeterReadings {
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
  return { ...prev, [m.source]: { value: m.value, unit: m.unit, stale } };
}

export function markAllStale(prev: MeterReadings): MeterReadings {
  let next: MeterReadings | null = null;
  for (const [source, r] of Object.entries(prev)) {
    if (!r.stale) {
      next = next ?? { ...prev };
      next[source] = { ...r, stale: true };
    }
  }
  return next ?? prev;
}

export function visibleReadings(readings: MeterReadings, activeSources: ReadonlySet<string>): MeterReadings {
  let filtered: MeterReadings | null = null;
  for (const source of Object.keys(readings)) {
    if (!activeSources.has(source)) {
      filtered = filtered ?? { ...readings };
      delete filtered[source];
    }
  }
  return filtered ?? readings;
}

/** Writes only readings that changed after mount: the initial ones came from
 * storage or from demo fixtures, neither of which belongs back in it. */
export function usePersistReadings(readings: MeterReadings): void {
  const previous = useRef(readings);
  useEffect(() => {
    const before = previous.current;
    previous.current = readings;
    for (const [source, r] of Object.entries(readings)) {
      if (before[source] === r) continue;
      try {
        window.localStorage.setItem(
          `${METER_KEY_PREFIX}${source}`,
          JSON.stringify({ value: r.value, unit: r.unit, stale: r.stale, source }),
        );
      } catch {
        // Private mode / quota: stay in memory only.
      }
    }
  }, [readings]);
}
