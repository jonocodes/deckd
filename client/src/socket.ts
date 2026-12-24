import { useCallback, useEffect, useRef, useState } from "react";
import type { ClientMessage, ServerActionError, ServerChromeMedia, ServerConfirmRequest, ServerDeck, ServerHealth, ServerMediaError, ServerMessage, ServerRunningWindows, ServerState, ServerWidgetUpdate, ServerWidgetState, MediaState } from "./protocol";
import { wireDeckToServer, wireWindowsToServer } from "./protocol";

type Status = "connecting" | "open" | "closed" | "unauthorized";

const PASSWORD_KEY = "deckd.password";

// Must match server.py WS_CLOSE_UNAUTHORIZED.
const UNAUTHORIZED_CLOSE_CODE = 4401;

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

export function useDeckdSocket(
  onDeck: (m: ServerDeck) => void,
  onWidgetUpdate: (m: ServerWidgetUpdate) => void,
  onMediaState: (m: MediaState) => void,
  onChromeMedia?: (m: ServerChromeMedia) => void,
  onConfirmRequest?: (m: ServerConfirmRequest) => void,
  onRunningWindows?: (m: ServerRunningWindows) => void,
  onSessionState?: (m: ServerState) => void,
  onMediaError?: (m: ServerMediaError) => void,
  onHealth?: (m: ServerHealth) => void,
  onActionError?: (m: ServerActionError) => void,
  options: { enabled?: boolean; onWidgetState?: (m: ServerWidgetState) => void } = {},
) {
  const { enabled = true, onWidgetState } = options;
  // Disabled reads as ``open`` so the indicator shows "live" against a fixture deck.
  const [status, setStatus] = useState<Status>(enabled ? "connecting" : "open");
  const wsRef = useRef<WebSocket | null>(null);
  const backoffRef = useRef(500);
  // A ref, so a reconnect sends the latest password without re-subscribing consumers.
  const passwordRef = useRef<string>(loadStoredPassword());
  const [hasPassword, setHasPassword] = useState(() => !!passwordRef.current);
  // Stops the reconnect loop hammering the daemon with bad credentials.
  const unauthorizedRef = useRef(false);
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

      ws.onopen = () => {
        // A healthy daemon sends no ``health`` frame on connect, so without this
        // an issue that cleared while we were away would leave a stale banner.
        onHealth?.({ type: "health", issues: [] });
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
        window.clearTimeout(pongDeadline);
        pongDeadline = undefined;
        try {
          const msg = JSON.parse(ev.data) as ServerMessage;
          if (msg.type === "deck") onDeck(wireDeckToServer(msg));
          else if (msg.type === "widget_update") onWidgetUpdate(msg);
          else if (msg.type === "widget_state" && onWidgetState) onWidgetState(msg);
          else if (msg.type === "media_state") onMediaState(msg);
          else if (msg.type === "chrome_media" && onChromeMedia) onChromeMedia(msg);
          else if (msg.type === "confirm_request" && onConfirmRequest) onConfirmRequest(msg);
          else if (msg.type === "running_windows" && onRunningWindows) {
            const cast: ServerRunningWindows = { ...msg, windows: wireWindowsToServer(msg.windows) ?? [] };
            onRunningWindows(cast);
          }
          else if (msg.type === "state" && onSessionState) {
            onSessionState(msg);
          }
          else if (msg.type === "media_error" && onMediaError) {
            onMediaError(msg);
          }
          else if (msg.type === "health" && onHealth) {
            onHealth(msg);
          }
          else if (msg.type === "action_error" && onActionError) {
            onActionError(msg);
          }
          else if (msg.type === "error" && msg.reason === "unauthorized") {
            unauthorizedRef.current = true;
            setStatus("unauthorized");
            ws.close();
          }
          else if (msg.type === "error" && msg.reason === "screen_locked") {
            // We missed the lock transition. The connection itself is fine: don't close.
            onSessionState?.({ type: "state", locked: true, blanked: false });
          }
        } catch {
          // ignore malformed
        }
      };

      ws.onclose = (ev) => {
        stopLiveness();
        // Browsers can drop the rejection frame when the daemon closes right
        // after sending it; the close code survives that race.
        if (ev.code === UNAUTHORIZED_CLOSE_CODE) {
          unauthorizedRef.current = true;
          setStatus("unauthorized");
          return;
        }
        if (stopped || unauthorizedRef.current || cancelledRef.current) {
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
  }, [onDeck, onWidgetUpdate, onWidgetState, onMediaState, onChromeMedia, onConfirmRequest, onRunningWindows, onSessionState, onMediaError, onHealth, onActionError, enabled, gen]);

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
    restartConnection();
  }, [restartConnection]);

  // With auth on, the daemon then rejects the bare reconnect and the gate reappears.
  const deauthenticate = useCallback(() => {
    passwordRef.current = "";
    storePassword("");
    setHasPassword(false);
    unauthorizedRef.current = false;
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
    attempt,
    lastError,
    cancelled,
    retrying,
    cancelReconnect,
    retryNow,
  };
}

function resolve_health_url(): string {
  return new URL("/health", window.location.href).toString();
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
  const url = new URL("/ws", window.location.href);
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
