import { useCallback, useMemo, useState } from "react";
import type { MediaState } from "./protocol";

export type MediaReading = Omit<MediaState, "type"> & {
  /** Client-side ``performance.now()`` on arrival, not a wire field: the
   * anchor the playhead extrapolates ``position`` from. */
  received_at?: number;
};

function isRemovedMprisRow(state: MediaState): boolean {
  return state.id.startsWith("mpris.") && state.available === false;
}

/** ``activePrefixes`` covers rows the client can't list up front: the daemon
 * enumerates ``mpris.*`` ids at runtime. */
export function useMediaStore(
  activeIds: ReadonlySet<string>,
  activePrefixes: ReadonlySet<string> = new Set(),
) {
  const [states, setStates] = useState<Record<string, MediaReading>>({});
  const onUpdate = useCallback((state: MediaState) => {
    const received_at = performance.now();
    setStates((previous) => {
      // For ``mpris.*`` rows ``available: false`` means the player left the
      // bus, so drop it; re-adding at the tail matches the daemon's order.
      // VLC's ``media`` widget keeps the state and renders "unavailable".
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
