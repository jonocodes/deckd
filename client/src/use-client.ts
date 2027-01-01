import { useCallback, useReducer } from "react";
import { clientReducer, EMPTY_CLIENT_STATE } from "./client-state";
import { loadPersistedReadings } from "./meter-store";
import type { ServerMessage } from "./protocol";

export function useClient() {
  const [client, dispatch] = useReducer(clientReducer, undefined, () => ({
    ...EMPTY_CLIENT_STATE,
    meterReadings: loadPersistedReadings(),
  }));
  const onMessage = useCallback(
    (msg: ServerMessage) => dispatch({ type: "received", msg, at: performance.now() }),
    [],
  );
  return { client, dispatch, onMessage };
}
