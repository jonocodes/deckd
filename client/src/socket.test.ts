import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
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

function hookArgs() {
  // Stable identities: a fresh callback per render would re-run the hook's
  // connect effect and spin up a feedback loop of sockets.
  return [noop, noop, noop] as const;
}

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
    const { result } = renderHook(() => useDeckdSocket(...hookArgs()));
    await waitFor(() =>
      expect(result.current.lastError).toBe("daemon not reachable"),
    );
    expect(result.current.attempt).toBe(1);
    expect(result.current.retrying).toBe(true);
    expect(FakeWebSocket.instances.length).toBe(0);
  });

  it("resets attempt on open and records the last error on close", async () => {
    const { result } = renderHook(() => useDeckdSocket(...hookArgs()));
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
    const { result } = renderHook(() => useDeckdSocket(...hookArgs()));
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

  it("routes a health frame to onHealth (issue #195)", async () => {
    const onHealth = vi.fn();
    renderHook(() =>
      useDeckdSocket(noop, noop, noop, undefined, undefined, undefined, undefined, undefined, onHealth),
    );
    await waitFor(() => expect(FakeWebSocket.instances.length).toBe(1));
    const ws = FakeWebSocket.instances[0];
    act(() => ws.open());
    const frame = { type: "health", issues: [] };
    act(() => ws.onmessage?.({ data: JSON.stringify(frame) }));
    expect(onHealth).toHaveBeenCalledWith(frame);
  });

  it("routes an action_error frame to onActionError (issue #196)", async () => {
    const onActionError = vi.fn();
    renderHook(() =>
      useDeckdSocket(
        noop, noop, noop, undefined, undefined, undefined, undefined, undefined, undefined, onActionError,
      ),
    );
    await waitFor(() => expect(FakeWebSocket.instances.length).toBe(1));
    const ws = FakeWebSocket.instances[0];
    act(() => ws.open());
    const frame = {
      type: "action_error",
      id: "new-window",
      reason: "permission_denied",
      issue_id: "accessibility_missing",
      message: "Key press blocked: deckd.app needs Accessibility permission.",
    };
    act(() => ws.onmessage?.({ data: JSON.stringify(frame) }));
    expect(onActionError).toHaveBeenCalledWith(frame);
  });

  it("routes a widget_state frame to options.onWidgetState (ADR-0015)", async () => {
    const onWidgetState = vi.fn();
    renderHook(() =>
      useDeckdSocket(
        noop, noop, noop, undefined, undefined, undefined, undefined, undefined, undefined, undefined,
        { onWidgetState },
      ),
    );
    await waitFor(() => expect(FakeWebSocket.instances.length).toBe(1));
    const ws = FakeWebSocket.instances[0];
    act(() => ws.open());
    const frame = { type: "widget_state", deck: "gimp", widgets: [{ id: "paintbrush", face: 1, active: true }] };
    act(() => ws.onmessage?.({ data: JSON.stringify(frame) }));
    expect(onWidgetState).toHaveBeenCalledWith(frame);
  });

  it("a new connection resets health to empty before the daemon's replay", async () => {
    // A healthy daemon sends no ``health`` frame on connect, so an issue that
    // cleared while disconnected must not leave a stale banner.
    const onHealth = vi.fn();
    renderHook(() =>
      useDeckdSocket(noop, noop, noop, undefined, undefined, undefined, undefined, undefined, onHealth),
    );
    await waitFor(() => expect(FakeWebSocket.instances.length).toBe(1));
    const ws = FakeWebSocket.instances[0];
    act(() => ws.open());
    expect(onHealth).toHaveBeenLastCalledWith({ type: "health", issues: [] });
    const frame = { type: "health", issues: [{ id: "x" }] };
    act(() => ws.onmessage?.({ data: JSON.stringify(frame) }));
    expect(onHealth).toHaveBeenLastCalledWith(frame);
  });

  it("cancel stops the retry loop; retry resumes it", async () => {
    const { result } = renderHook(() => useDeckdSocket(...hookArgs()));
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
    const hook = renderHook(() => useDeckdSocket(...hookArgs()));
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
