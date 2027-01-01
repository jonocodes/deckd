/* Drop-in sibling of ``useDeckdSocket`` backed by the in-browser ``MockDaemon``. */
import { useCallback, useLayoutEffect, useRef } from "react";
import type { ClientMessage, ServerMessage } from "../protocol";
import type { ConnectionStatus } from "../socket";
import { MockDaemon } from "./mock-daemon";

const noop = () => {};

export function usePlaygroundDaemon(
  onMessage: (msg: ServerMessage) => void,
  options: { enabled?: boolean; fixture?: ServerMessage[] } = {},
) {
  const { enabled = true, fixture } = options;
  const daemonRef = useRef<MockDaemon | null>(null);
  // A ref so a new identity doesn't restart the daemon (and reset playback).
  const onMessageRef = useRef(onMessage);
  onMessageRef.current = onMessage;

  // Apply the fixture before paint, including on Pages.
  useLayoutEffect(() => {
    if (!enabled) return;
    const daemon = new MockDaemon((msg) => onMessageRef.current(msg), fixture);
    daemonRef.current = daemon;
    daemon.start();
    return () => {
      daemon.stop();
      daemonRef.current = null;
    };
  }, [enabled, fixture]);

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
