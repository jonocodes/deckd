import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { WS_CLOSE_UNAUTHORIZED } from "./protocol";
import { PING_INTERVAL_MS, PONG_TIMEOUT_MS, useDeckdSocket } from "./socket";

class FakeWebSocket {
  static instances: FakeWebSocket[] = [];
  static OPEN = 1;
  url: string;
  readyState = 0;
  sent: string[] = [];
  onopen: (() => void) | null = null;
  onclose: ((ev: { code: number; reason: string }) => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;

  constructor(url: string) {
    this.url = url;
    FakeWebSocket.instances.push(this);
  }
  send(data: string) {
    this.sent.push(data);
  }
  close() {
    this.readyState = 3;
  }
  open() {
    this.readyState = FakeWebSocket.OPEN;
    this.onopen?.();
  }
  fail(code: number, reason = "") {
    this.readyState = 3;
    this.onclose?.({ code, reason });
  }
}

const noop = () => {};

describe("useDeckdSocket — reconnect feedback (issue #64)", () => {
  beforeEach(() => {
    FakeWebSocket.instances = [];
    vi.stubGlobal("WebSocket", FakeWebSocket);
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.resolve(new Response(null, { status: 200 }))),
    );
    window.history.replaceState(null, "", "/");
  });
  afterEach(() => {
    // Vitest globals are off, so RTL's auto-cleanup can't register itself;
    // unmount explicitly or a pending retry timer leaks into the next test.
    cleanup();
    vi.unstubAllGlobals();
  });

  it("counts a failed health gate as attempt 1", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new Error("down"))));
    const { result } = renderHook(() => useDeckdSocket(noop));
    await waitFor(() =>
      expect(result.current.lastError).toBe("daemon not reachable"),
    );
    expect(result.current.attempt).toBe(1);
    expect(result.current.retrying).toBe(true);
    expect(FakeWebSocket.instances.length).toBe(0);
  });

  it("resets attempt on open and records the last error on close", async () => {
    const { result } = renderHook(() => useDeckdSocket(noop));
    await waitFor(() => expect(FakeWebSocket.instances.length).toBe(1));
    act(() => FakeWebSocket.instances[0].open());
    expect(result.current.status).toBe("open");
    expect(result.current.attempt).toBe(0);
    expect(result.current.lastError).toBe("");

    act(() => FakeWebSocket.instances[0].fail(1006));
    expect(result.current.status).toBe("closed");
    expect(result.current.lastError).toBe("daemon not reachable");
  });

  it("counts attempts as the retry loop runs", async () => {
    const { result } = renderHook(() => useDeckdSocket(noop));
    await waitFor(() => expect(FakeWebSocket.instances.length).toBe(1));
    act(() => FakeWebSocket.instances[0].open());
    act(() => FakeWebSocket.instances[0].fail(1006));

    // The 500 ms backoff fires and opens a second socket.
    await waitFor(
      () => expect(FakeWebSocket.instances.length).toBe(2),
      { timeout: 2000 },
    );
    await waitFor(
      () => expect(result.current.attempt).toBe(1),
      { timeout: 2000 },
    );
  });

  async function openWith(onMessage: (msg: unknown) => void) {
    const hook = renderHook(({ cb }) => useDeckdSocket(cb), { initialProps: { cb: onMessage } });
    await waitFor(() => expect(FakeWebSocket.instances.length).toBe(1));
    const ws = FakeWebSocket.instances[0];
    act(() => ws.open());
    return { ...hook, ws };
  }

  it("forwards every daemon frame to onMessage as sent", async () => {
    const onMessage = vi.fn();
    const { ws } = await openWith(onMessage);
    const frames = [
      { type: "deck", app: "gimp", widgets: [{ id: "a", kind: "button" }] },
      { type: "running_windows", windows: [{ window_id: "w1", label: "Firefox" }] },
      { type: "health", issues: [{ id: "x" }] },
      {
        type: "action_error",
        id: "new-window",
        reason: "permission_denied",
        issue_id: "accessibility_missing",
        message: "Key press blocked: deckd.app needs Accessibility permission.",
      },
      { type: "widget_state", deck: "gimp", widgets: [{ id: "paintbrush", face: 1, active: true }] },
      { type: "error", reason: "screen_locked" },
    ];
    for (const frame of frames) act(() => ws.onmessage?.({ data: JSON.stringify(frame) }));
    expect(onMessage.mock.calls.slice(-frames.length).map((c) => c[0])).toEqual(frames);
  });

  it("handles an unauthorized rejection itself instead of forwarding it", async () => {
    const onMessage = vi.fn();
    const { result, ws } = await openWith(onMessage);
    onMessage.mockClear();
    act(() => ws.onmessage?.({ data: JSON.stringify({ type: "error", reason: "unauthorized" }) }));
    expect(result.current.status).toBe("unauthorized");
    expect(onMessage).not.toHaveBeenCalled();
  });

  it("a refused bare hello is not a rejected password", async () => {
    const { result, ws } = await openWith(noop);
    act(() => ws.onmessage?.({ data: JSON.stringify({ type: "error", reason: "unauthorized" }) }));
    expect(result.current.status).toBe("unauthorized");
    expect(result.current.passwordRejected).toBe(false);
  });

  it("flags a rejected password only once the daemon refuses that attempt", async () => {
    const { result, ws: bare } = await openWith(noop);
    act(() => bare.onmessage?.({ data: JSON.stringify({ type: "error", reason: "unauthorized" }) }));

    for (const [i, password] of ["wrong", "also-wrong"].entries()) {
      act(() => result.current.authenticate(password));
      expect(result.current.passwordRejected).toBe(false);
      await waitFor(() => expect(FakeWebSocket.instances.length).toBe(i + 2));
      const attempt = FakeWebSocket.instances[i + 1];
      act(() => attempt.open());
      act(() => attempt.fail(WS_CLOSE_UNAUTHORIZED));
      expect(result.current.status).toBe("unauthorized");
      expect(result.current.passwordRejected).toBe(true);
    }
  });

  it("a new onMessage identity neither reconnects nor loses frames", async () => {
    const first = vi.fn();
    const { rerender, ws } = await openWith(first);
    const second = vi.fn();
    rerender({ cb: second });
    expect(FakeWebSocket.instances.length).toBe(1);
    const frame = { type: "chrome_media", available: true, playing: true, playing_count: 1 };
    act(() => ws.onmessage?.({ data: JSON.stringify(frame) }));
    expect(second).toHaveBeenCalledWith(frame);
    expect(first).not.toHaveBeenCalledWith(frame);
  });

  it("a new connection resets health to empty before the daemon's replay", async () => {
    // A healthy daemon sends no ``health`` frame on connect, so an issue that
    // cleared while disconnected must not leave a stale banner.
    const onMessage = vi.fn();
    const { ws } = await openWith(onMessage);
    expect(onMessage).toHaveBeenLastCalledWith({ type: "health", issues: [] });
    const frame = { type: "health", issues: [{ id: "x" }] };
    act(() => ws.onmessage?.({ data: JSON.stringify(frame) }));
    expect(onMessage).toHaveBeenLastCalledWith(frame);
  });

  it("a rejected socket's late unauthorized close doesn't hijack the connection authenticate() opened", async () => {
    const { result, ws: rejected } = await openWith(noop);
    act(() => rejected.onmessage?.({ data: JSON.stringify({ type: "error", reason: "unauthorized" }) }));
    expect(result.current.status).toBe("unauthorized");

    act(() => result.current.authenticate("hunter2"));
    await waitFor(() => expect(FakeWebSocket.instances.length).toBe(2));
    act(() => rejected.fail(WS_CLOSE_UNAUTHORIZED));
    expect(result.current.status).toBe("connecting");

    const current = FakeWebSocket.instances[1];
    act(() => current.open());
    expect(result.current.status).toBe("open");
    expect(JSON.parse(current.sent[0])).toMatchObject({ type: "hello", password: "hunter2" });

    // The daemon restarts: the new connection must still reconnect.
    act(() => current.fail(1006));
    expect(result.current.retrying).toBe(true);
    await waitFor(() => expect(FakeWebSocket.instances.length).toBe(3), { timeout: 2000 });
  });

  it("ignores frames from a socket that has been replaced", async () => {
    const onMessage = vi.fn();
    const { result, ws: old } = await openWith(onMessage);
    act(() => result.current.retryNow());
    await waitFor(() => expect(FakeWebSocket.instances.length).toBe(2));
    onMessage.mockClear();
    act(() => old.onmessage?.({ data: JSON.stringify({ type: "error", reason: "unauthorized" }) }));
    act(() => old.onmessage?.({ data: JSON.stringify({ type: "health", issues: [] }) }));
    expect(onMessage).not.toHaveBeenCalled();
    expect(result.current.status).toBe("connecting");
  });

  it("cancel stops the retry loop; retry resumes it", async () => {
    const { result } = renderHook(() => useDeckdSocket(noop));
    await waitFor(() => expect(FakeWebSocket.instances.length).toBe(1));
    act(() => FakeWebSocket.instances[0].open());
    act(() => FakeWebSocket.instances[0].fail(1006));

    act(() => result.current.cancelReconnect());
    expect(result.current.cancelled).toBe(true);

    // No new socket while cancelled, even after the backoff window.
    await new Promise((resolve) => setTimeout(resolve, 700));
    expect(FakeWebSocket.instances.length).toBe(1);

    act(() => result.current.retryNow());
    await waitFor(
      () => expect(FakeWebSocket.instances.length).toBe(2),
      { timeout: 2000 },
    );
    expect(result.current.cancelled).toBe(false);
  });
});

describe("useDeckdSocket — liveness ping (issue #317)", () => {
  beforeEach(() => {
    FakeWebSocket.instances = [];
    vi.stubGlobal("WebSocket", FakeWebSocket);
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.resolve(new Response(null, { status: 200 }))),
    );
    window.history.replaceState(null, "", "/");
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  async function openSocket() {
    const hook = renderHook(() => useDeckdSocket(noop));
    await waitFor(() => expect(FakeWebSocket.instances.length).toBe(1));
    vi.useFakeTimers();
    const ws = FakeWebSocket.instances[0];
    act(() => ws.open());
    return { ...hook, ws };
  }

  const pings = (ws: FakeWebSocket) =>
    ws.sent.filter((frame) => JSON.parse(frame).type === "ping").length;

  it("stays open while the daemon answers", async () => {
    const { result, ws } = await openSocket();
    act(() => vi.advanceTimersByTime(PING_INTERVAL_MS));
    expect(pings(ws)).toBe(1);
    act(() => ws.onmessage?.({ data: JSON.stringify({ type: "pong" }) }));
    act(() => vi.advanceTimersByTime(PONG_TIMEOUT_MS));
    expect(result.current.status).toBe("open");
    expect(FakeWebSocket.instances.length).toBe(1);
  });

  it("a missed pong drops the socket and reconnects", async () => {
    const { result, ws } = await openSocket();
    act(() => vi.advanceTimersByTime(PING_INTERVAL_MS + PONG_TIMEOUT_MS));
    expect(result.current.status).toBe("closed");
    expect(result.current.retrying).toBe(true);
    expect(result.current.lastError).toBe("no response from daemon");
    expect(ws.readyState).toBe(3);

    act(() => vi.advanceTimersByTime(500));
    expect(FakeWebSocket.instances.length).toBe(2);
  });

  it("pings at once when the page becomes visible", async () => {
    const { ws } = await openSocket();
    act(() => document.dispatchEvent(new Event("visibilitychange")));
    expect(pings(ws)).toBe(1);
  });

  it("stops pinging after unmount", async () => {
    const { unmount, ws } = await openSocket();
    unmount();
    act(() => vi.advanceTimersByTime(PING_INTERVAL_MS * 3));
    expect(pings(ws)).toBe(0);
  });
});
