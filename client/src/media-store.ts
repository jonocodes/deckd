import { useCallback, useMemo, useState } from "react";
import type { MediaState } from "./protocol";

export type MediaReading = Omit<MediaState, "type"> & {
  /** Client-side ``performance.now()`` when this frame arrived — not a wire
   * field. The daemon sends ``position`` as of the send, so this is the
   * anchor the playhead extrapolates from (``usePlaybackPosition``, #226).
   * Fixtures and stories may omit it. */
  received_at?: number;
};

function isRemovedMprisRow(state: MediaState): boolean {
  return state.id.startsWith("mpris.") && state.available === false;
}

/** Per-widget activity gate for the media cache. A row passes the
 * ``activeIds`` membership check, or — for widgets whose rows the
 * client can't enumerate up front (the ``nowplaying`` surface collects
 * ``mpris.*`` ids from the daemon) — any row whose id starts with one
 * of ``activePrefixes``. Exact-id membership is the common case; the
 * prefix set is the narrow seam for the now-playing surface. */
export function useMediaStore(
  activeIds: ReadonlySet<string>,
  activePrefixes: ReadonlySet<string> = new Set(),
) {
  const [states, setStates] = useState<Record<string, MediaReading>>({});
  const onUpdate = useCallback((state: MediaState) => {
    const received_at = performance.now();
    setStates((previous) => {
      // An ``mpris.*`` row with ``available: false`` is the daemon's
      // removal frame: the player left the bus, so drop the row (which
      // also closes its expanded player, #227). If it comes back it is
      // re-added at the tail, matching the daemon's ``row_ids`` order.
      // VLC's ``media`` widget keeps its ``available: false`` state — that
      // card renders "unavailable" rather than disappearing.
      if (isRemovedMprisRow(state)) {
        if (!(state.id in previous)) return previous;
        const next = { ...previous };
        delete next[state.id];
        return next;
      }
      return { ...previous, [state.id]: { ...state, received_at } };
    });
  }, []);
  const visible = useMemo(() => {
    const result: Record<string, MediaReading> = {};
    for (const [id, state] of Object.entries(states)) {
      if (activeIds.has(id)) {
        result[id] = state;
        continue;
      }
      for (const prefix of activePrefixes) {
        if (id.startsWith(prefix)) {
          result[id] = state;
          break;
        }
      }
    }
    return result;
  }, [states, activeIds, activePrefixes]);
  return useMemo(() => ({ states: visible, onUpdate }), [visible, onUpdate]);
}
