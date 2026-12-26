/* Drop-in sibling of ``useDeckdSocket`` backed by the in-browser ``MockDaemon``. */
import { useCallback, useEffect, useRef } from "react";
import type { ClientMessage, ServerMessage } from "../protocol";
import type { ConnectionStatus } from "../socket";
import { MockDaemon } from "./mock-daemon";

const noop = () => {};

export function usePlaygroundDaemon(
  onMessage: (msg: ServerMessage) => void,
  options: { enabled?: boolean } = {},
) {
  const { enabled = true } = options;
  const daemonRef = useRef<MockDaemon | null>(null);
  // A ref so a new identity doesn't restart the daemon (and reset playback).
  const onMessageRef = useRef(onMessage);
  onMessageRef.current = onMessage;

  useEffect(() => {
    if (!enabled) return;
    const daemon = new MockDaemon((msg) => onMessageRef.current(msg));
    daemonRef.current = daemon;
    daemon.start();
    return () => {
      daemon.stop();
      daemonRef.current = null;
    };
  }, [enabled]);

  const send = useCallback((msg: ClientMessage) => {
    daemonRef.current?.send(msg);
  }, []);

  return {
    status: "open" as ConnectionStatus,
    send,
    authenticate: noop,
    deauthenticate: noop,
    hasPassword: false,
    passwordRejected: false,
    attempt: 0,
    lastError: "",
    cancelled: false,
    retrying: false,
    cancelReconnect: noop,
    retryNow: noop,
  };
}
