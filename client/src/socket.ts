import { useCallback, useEffect, useRef, useState } from "react";
import { ROUTES, WS_CLOSE_UNAUTHORIZED } from "./protocol";
import type { ClientMessage, ServerMessage } from "./protocol";

const PASSWORD_KEY = "deckd.password";

export const PING_INTERVAL_MS = 10_000;
export const PONG_TIMEOUT_MS = 5_000;

function loadStoredPassword(): string {
  try {
    return window.localStorage.getItem(PASSWORD_KEY) ?? "";
  } catch {
    return "";
  }
}

function storePassword(value: string): void {
  try {
    if (value) window.localStorage.setItem(PASSWORD_KEY, value);
    else window.localStorage.removeItem(PASSWORD_KEY);
  } catch {
    // Private-mode / disabled storage: keep the value in memory only.
  }
}

function readPinnedDeck(): string {
  try {
    return new URLSearchParams(window.location.search).get("deck") ?? "";
  } catch {
    return "";
  }
}

function describeClose(code: number, reason: string): string {
  if (code === 1006) return "daemon not reachable";
  if (code === 1000) return "connection closed";
  const suffix = reason ? ` — ${reason}` : "";
  return `connection lost (code ${code})${suffix}`;
}

export type ConnectionStatus = "connecting" | "open" | "closed" | "unauthorized";

/** ``onMessage`` gets every frame but the ``unauthorized`` rejection, which
 * the hook handles itself. It's read through a ref, so a caller passing a
 * fresh callback each render never forces a reconnect. */
export function useDeckdSocket(
  onMessage: (msg: ServerMessage) => void,
  options: { enabled?: boolean } = {},
) {
  const { enabled = true } = options;
  const onMessageRef = useRef(onMessage);
  onMessageRef.current = onMessage;
  // Disabled reads as ``open`` so the indicator shows "live" against a fixture deck.
  const [status, setStatus] = useState<ConnectionStatus>(enabled ? "connecting" : "open");
  const wsRef = useRef<WebSocket | null>(null);
  const backoffRef = useRef(500);
  // A ref, so a reconnect sends the latest password without re-subscribing consumers.
  const passwordRef = useRef<string>(loadStoredPassword());
  const [hasPassword, setHasPassword] = useState(() => !!passwordRef.current);
  // Stops the reconnect loop hammering the daemon with bad credentials.
  const unauthorizedRef = useRef(false);
  // Whether the last rejection refused a password, as opposed to a bare hello.
  const [passwordRejected, setPasswordRejected] = useState(false);
  const [gen, setGen] = useState(0);
  const [attempt, setAttempt] = useState(0);
  const [lastError, setLastError] = useState("");
  const [cancelled, setCancelled] = useState(false);
  // A drop sits in ``closed`` through the backoff, so ``status`` alone would
  // mislabel the wait as Disconnected.
  const [retrying, setRetrying] = useState(false);
  const attemptRef = useRef(0);
  // A ref, so Cancel can stop a pending timer without re-running the effect.
  const cancelledRef = useRef(false);

  useEffect(() => {
    if (!enabled) return;
    if (cancelledRef.current) {
      setStatus("closed");
      return;
    }
    let stopped = false;
    let timer: number | undefined;
    let pingTimer: number | undefined;
    let pongDeadline: number | undefined;
    let pingWhenVisible: (() => void) | undefined;

    const stopLiveness = () => {
      window.clearInterval(pingTimer);
      window.clearTimeout(pongDeadline);
      pongDeadline = undefined;
      if (pingWhenVisible) document.removeEventListener("visibilitychange", pingWhenVisible);
      pingWhenVisible = undefined;
    };

    const scheduleReconnect = (error: string) => {
      setStatus("closed");
      setLastError(error);
      setRetrying(true);
      const wait = Math.min(backoffRef.current, 8000);
      backoffRef.current = wait * 2;
      timer = window.setTimeout(connect, wait);
    };

    // The daemon's own WebSocket pings never reach JS, so a half-open
    // connection would otherwise sit at "open" indefinitely.
    const watchLiveness = (ws: WebSocket) => {
      const ping = () => {
        if (pongDeadline !== undefined || document.visibilityState === "hidden") return;
        ws.send(JSON.stringify({ type: "ping" } satisfies ClientMessage));
        pongDeadline = window.setTimeout(() => {
          stopLiveness();
          // ``close()`` on a dead link can wait a long time for the closing
          // handshake, so reconnect without waiting for ``onclose``.
          ws.onclose = null;
          ws.onmessage = null;
          ws.onerror = null;
          ws.close();
          scheduleReconnect("no response from daemon");
        }, PONG_TIMEOUT_MS);
      };
      pingTimer = window.setInterval(ping, PING_INTERVAL_MS);
      pingWhenVisible = ping;
      document.addEventListener("visibilitychange", ping);
    };

    const connect = () => {
      if (stopped || cancelledRef.current) return;
      attemptRef.current += 1;
      setAttempt(attemptRef.current);
      const ws_url = resolve_ws_url();
      let ws: WebSocket;
      try {
        ws = new WebSocket(ws_url);
      } catch (err) {
        console.error("invalid deckd WebSocket URL", ws_url, err);
        scheduleReconnect("could not open a connection");
        return;
      }
      wsRef.current = ws;
      setStatus("connecting");
      // A replaced socket's events keep arriving (the daemon's unauthorized close trails
      // its rejection by WS_AUTH_REJECT_GRACE_S) and must not touch the live one's state.
      const superseded = () => stopped || wsRef.current !== ws;

      ws.onopen = () => {
        if (superseded()) return;
        // A healthy daemon sends no ``health`` frame on connect, so without this
        // an issue that cleared while we were away would leave a stale banner.
        onMessageRef.current({ type: "health", issues: [] });
        setStatus("open");
        setRetrying(false);
        backoffRef.current = 500;
        attemptRef.current = 0;
        setAttempt(0);
        setLastError("");
        const password = passwordRef.current;
        const pinnedDeck = readPinnedDeck();
        const hello: ClientMessage = {
          type: "hello",
          client: "web",
          ...(password ? { password } : {}),
          ...(pinnedDeck ? { deck: pinnedDeck } : {}),
        };
        ws.send(JSON.stringify(hello));
        watchLiveness(ws);
      };

      ws.onmessage = (ev) => {
        if (superseded()) return;
        window.clearTimeout(pongDeadline);
        pongDeadline = undefined;
        try {
          const msg = JSON.parse(ev.data) as ServerMessage;
          if (msg.type === "error" && msg.reason === "unauthorized") {
            unauthorizedRef.current = true;
            setPasswordRejected(!!passwordRef.current);
            setStatus("unauthorized");
            ws.close();
            return;
          }
          onMessageRef.current(msg);
        } catch {
          // ignore malformed
        }
      };

      ws.onclose = (ev) => {
        if (superseded()) return;
        stopLiveness();
        // Browsers can drop the rejection frame when the daemon closes right
        // after sending it; the close code survives that race.
        if (ev.code === WS_CLOSE_UNAUTHORIZED) {
          unauthorizedRef.current = true;
          setPasswordRejected(!!passwordRef.current);
          setStatus("unauthorized");
          return;
        }
        if (unauthorizedRef.current || cancelledRef.current) {
          if (!unauthorizedRef.current) setStatus("closed");
          return;
        }
        scheduleReconnect(describeClose(ev.code, ev.reason));
      };

      ws.onerror = () => {
        ws.close();
      };
    };

    // Probe /health first so the browser doesn't log a WebSocket error while
    // the daemon is still starting (`just dev` starts it alongside Vite).
    const healthUrl = resolve_health_url();
    setStatus("connecting");
    fetch(healthUrl)
      .then(() => connect())
      .catch(() => {
        if (!stopped && !cancelledRef.current) {
          setStatus("closed");
          setLastError("daemon not reachable");
          // A failed health probe counts as attempt 1.
          attemptRef.current += 1;
          setAttempt(attemptRef.current);
          setRetrying(true);
          timer = window.setTimeout(() => connect(), 1000);
        }
      });
    return () => {
      stopped = true;
      stopLiveness();
      if (timer) window.clearTimeout(timer);
      wsRef.current?.close();
    };
  }, [enabled, gen]);

  const send = (msg: ClientMessage) => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
  };

  const restartConnection = useCallback(() => {
    cancelledRef.current = false;
    setCancelled(false);
    backoffRef.current = 500;
    setGen((g) => g + 1);
  }, []);

  const authenticate = useCallback((password: string) => {
    passwordRef.current = password;
    storePassword(password);
    setHasPassword(!!password);
    unauthorizedRef.current = false;
    setPasswordRejected(false);
    restartConnection();
  }, [restartConnection]);

  // With auth on, the daemon then rejects the bare reconnect and the gate reappears.
  const deauthenticate = useCallback(() => {
    passwordRef.current = "";
    storePassword("");
    setHasPassword(false);
    unauthorizedRef.current = false;
    setPasswordRejected(false);
    restartConnection();
  }, [restartConnection]);

  // The pending retry timer bails on ``cancelledRef``.
  const cancelReconnect = useCallback(() => {
    cancelledRef.current = true;
    setCancelled(true);
    setRetrying(false);
    setStatus("closed");
    wsRef.current?.close();
  }, []);

  const retryNow = useCallback(() => {
    attemptRef.current = 0;
    setAttempt(0);
    setLastError("");
    restartConnection();
  }, [restartConnection]);

  return {
    status,
    send,
    authenticate,
    deauthenticate,
    hasPassword,
    passwordRejected,
    attempt,
    lastError,
    cancelled,
    retrying,
    cancelReconnect,
    retryNow,
  };
}

function resolve_health_url(): string {
  return new URL(ROUTES.HEALTH, window.location.href).toString();
}

function resolve_ws_url(): string {
  const env = ((import.meta.env.VITE_DECKD_WS ?? "") as string).trim();
  if (env) {
    const url = parse_ws_url(env);
    if (url) return url;
    console.warn("Ignoring invalid VITE_DECKD_WS", env);
  }
  // Same-origin: Vite proxies ``/ws`` in dev; served by the daemon, it's the daemon's own.
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const url = new URL(ROUTES.WS, window.location.href);
  url.protocol = proto;
  return url.toString();
}

function parse_ws_url(value: string): string | null {
  try {
    const url = new URL(value, window.location.href);
    if (url.protocol !== "ws:" && url.protocol !== "wss:") return null;
    return url.toString();
  } catch {
    return null;
  }
}
