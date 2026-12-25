import type { MediaState } from "./protocol";

export type MediaReading = Omit<MediaState, "type"> & {
  /** Client-side ``performance.now()`` on arrival, not a wire field: the
   * anchor the playhead extrapolates ``position`` from. */
  received_at?: number;
};

export type MediaReadings = Record<string, MediaReading>;

function isRemovedMprisRow(state: MediaState): boolean {
  return state.id.startsWith("mpris.") && state.available === false;
}

export function applyMediaState(previous: MediaReadings, state: MediaState, receivedAt: number): MediaReadings {
  // For ``mpris.*`` rows ``available: false`` means the player left the
  // bus, so drop it; re-adding at the tail matches the daemon's order.
  // VLC's ``media`` widget keeps the state and renders "unavailable".
  if (isRemovedMprisRow(state)) {
    if (!(state.id in previous)) return previous;
    const next = { ...previous };
    delete next[state.id];
    return next;
  }
  return { ...previous, [state.id]: { ...state, received_at: receivedAt } };
}

/** ``activePrefixes`` covers rows the client can't list up front: the daemon
 * enumerates ``mpris.*`` ids at runtime. */
export function visibleMediaStates(
  states: MediaReadings,
  activeIds: ReadonlySet<string>,
  activePrefixes: ReadonlySet<string> = new Set(),
): MediaReadings {
  const result: MediaReadings = {};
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
}
