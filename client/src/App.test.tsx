import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ClientMessage, MediaStateMessage, ServerChromeMedia, ServerDeck, ServerMediaError, ServerActionError, ServerMessage, ServerState, ServerWidgetUpdate } from "./protocol";

const send = vi.fn<(message: ClientMessage) => void>();
let chromeMediaHandler: ((m: ServerChromeMedia) => void) | null = null;
const onDeck = vi.fn<(m: ServerDeck) => void>();
// Read through getters in the mock, so a test can change these between renders.
let mockStatus: "connecting" | "open" | "closed" | "unauthorized" = "open";
let mockAttempt = 0;
let mockLastError = "";
let mockCancelled = false;
let mockRetrying = false;
let mockPasswordRejected = false;
const authenticate = vi.fn();
const deauthenticate = vi.fn();
const cancelReconnect = vi.fn();
const retryNow = vi.fn();
let sessionStateHandler: ((m: ServerState) => void) | null = null;
let mediaErrorHandler: ((m: ServerMediaError) => void) | null = null;
let actionErrorHandler: ((m: ServerActionError) => void) | null = null;
let mediaStateHandler: ((m: MediaStateMessage) => void) | null = null;
let widgetUpdateHandler: ((m: ServerWidgetUpdate) => void) | null = null;
vi.mock("./socket", () => ({
  useDeckdSocket: (onMessage: (m: ServerMessage) => void, _options: unknown) => {
    onDeck.mockImplementation(onMessage);
    widgetUpdateHandler = onMessage;
    mediaStateHandler = onMessage;
    chromeMediaHandler = onMessage;
    sessionStateHandler = onMessage;
    mediaErrorHandler = onMessage;
    actionErrorHandler = onMessage;
    return {
      get status() {
        return mockStatus;
      },
      send,
      authenticate,
      deauthenticate,
      hasPassword: false,
      get passwordRejected() {
        return mockPasswordRejected;
      },
      get attempt() {
        return mockAttempt;
      },
      get lastError() {
        return mockLastError;
      },
      get cancelled() {
        return mockCancelled;
      },
      get retrying() {
        return mockRetrying;
      },
      cancelReconnect,
      retryNow,
    };
  },
}));

import App from "./playground/MockApp";

// Module-level mock state is shared by every describe; reset it so a drop
// simulated in one test can't leak a connection overlay into the next.
beforeEach(() => {
  mockStatus = "open";
  mockAttempt = 0;
  mockLastError = "";
  mockCancelled = false;
  mockRetrying = false;
  mockPasswordRejected = false;
});

describe("App — chrome media icon", () => {
  afterEach(cleanup);
  beforeEach(() => {
    send.mockReset();
    // A demo URL makes the initial deck deterministic and keeps the socket disabled.
    window.history.replaceState(null, "", "/?demo=default");
  });

  it("renders the media icon in the bottom chrome", () => {
    render(<App />);
    expect(screen.getByRole("button", { name: /now playing/i })).toBeTruthy();
  });

  it("sends select_view on first click and applies the active class", () => {
    render(<App />);
    const button = screen.getByRole("button", { name: /now playing/i });
    expect(button.className).not.toContain("chrome-btn-active");
    fireEvent.pointerDown(button);
    expect(send).toHaveBeenCalledWith({ type: "select_view", view: "mpris" });
    expect(button.className).toContain("chrome-btn-active");
    expect(window.location.pathname).toBe("/now-playing");
  });

  it("sends clear_view on a second click and removes the active class", () => {
    render(<App />);
    const button = screen.getByRole("button", { name: /now playing/i });
    fireEvent.pointerDown(button); // open
    fireEvent.pointerDown(button); // close
    expect(send.mock.calls.map((c) => c[0])).toEqual([
      { type: "select_view", view: "mpris" },
      { type: "clear_view" },
    ]);
    expect(button.className).not.toContain("chrome-btn-active");
    expect(window.location.pathname).toBe("/");
  });

  it("opens a view from its URL and responds to browser history", () => {
    window.history.replaceState(null, "", "/settings?demo=default");
    render(<App />);
    expect(screen.getByRole("heading", { name: /settings/i })).toBeTruthy();

    window.history.pushState(null, "", "/trackpad?demo=default");
    act(() => window.dispatchEvent(new PopStateEvent("popstate")));
    expect(screen.getByRole("heading", { name: /manual control/i })).toBeTruthy();
  });

  it("no longer renders an editor button in the bottom chrome", () => {
    // Settings carries the editor launcher, keeping the chrome uncluttered on portrait phones.
    render(<App />);
    expect(screen.queryByRole("button", { name: "deck editor" })).toBeNull();
  });

  it("launches the editor from Settings and sends select_view", () => {
    render(<App />);
    fireEvent.keyDown(window, { key: "3" }); // open settings
    fireEvent.click(screen.getByRole("button", { name: /edit deck/i }));
    expect(send).toHaveBeenCalledWith({ type: "select_view", view: "editor" });
    expect(screen.getByRole("region", { name: "deck editor" })).toBeTruthy();
  });

  it("renders the browser placeholder in place of the focused-app deck while open", () => {
    render(<App />);
    const button = screen.getByRole("button", { name: /now playing/i });
    fireEvent.pointerDown(button);
    // The default demo seeds no players, so the view shows the placeholder.
    expect(screen.getByText("Nothing playing")).toBeTruthy();
  });
});

describe("App — nowplaying per-row cell", () => {
  afterEach(cleanup);
  beforeEach(() => {
    send.mockReset();
    window.history.replaceState(null, "", "/?demo=mpris");
  });

  it("renders the per-row browser with seeded MPRIS rows", () => {
    render(<App />);
    // ``?demo=mpris`` opens straight into the now-playing view; no click needed.
    const rows = screen.getAllByRole("listitem");
    expect(rows.length).toBeGreaterThan(0);
    // Rows keep the media store's insertion order (not sorted by playback
    // state); the demo seeds ``mpris.vlc`` first.
    expect(rows[0].getAttribute("data-row-id")).toBe("mpris.vlc");
    expect(screen.getByText("One More Time")).toBeTruthy();
  });

  it("clicking a transport button sends the right media_command", () => {
    let view: ReturnType<typeof render> | undefined;
    act(() => {
      view = render(<App />);
    });
    // The first row is ``mpris.vlc``, the demo's first seed.
    const pause = screen.getAllByRole("button", { name: "Pause" })[0];
    fireEvent.click(pause);
    expect(send).toHaveBeenCalledWith({
      type: "media_command",
      id: "mpris.vlc",
      command: "play-pause",
    });
    void view;
  });

  // The expanded player pushes a same-URL history entry. In ``?demo=mpris``
  // the path is "/" while the view is now-playing, so a popstate must not be
  // read as "the URL says deck".
  it("‹ Players returns to the list without leaving the now-playing view", async () => {
    render(<App />);
    fireEvent.click(screen.getAllByRole("button", { name: /^Open / })[0]);
    expect(screen.getByRole("region", { name: "VLC media player player" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Back to players" }));
    await waitFor(() => expect(window.history.state).toBeNull());
    expect(screen.queryByRole("region", { name: "VLC media player player" })).toBeNull();
    expect(screen.getByRole("region", { name: "now playing" })).toBeTruthy();
    expect(screen.getAllByRole("listitem").length).toBeGreaterThan(0);
  });

  it("the back gesture closes the expanded player, then a second back leaves the view", async () => {
    window.history.replaceState(null, "", "/?demo=default");
    render(<App />);
    fireEvent.pointerDown(screen.getByRole("button", { name: /now playing/i }));
    expect(window.location.pathname).toBe("/now-playing");
    // Routing only: a same-path popstate (the expanded player's entry) keeps the view.
    act(() => {
      window.history.pushState({ nowPlayingPlayer: "mpris.vlc" }, "");
    });
    act(() => {
      window.history.back();
    });
    await waitFor(() => expect(window.history.state).toBeNull());
    expect(screen.getByRole("region", { name: "now playing" })).toBeTruthy();
    act(() => {
      window.history.back();
    });
    await waitFor(() => expect(window.location.pathname).toBe("/"));
    await waitFor(() => expect(screen.queryByRole("region", { name: "now playing" })).toBeNull());
  });

  // A player leaving the bus arrives as ``media_state`` with ``available: false``;
  // feed it through the real ``onMediaState`` path, not a trimmed re-render.
  it("a player quitting while its expanded view is open drops back to the list", async () => {
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: /^Open VLC media player/ }));
    expect(screen.getByRole("region", { name: "VLC media player player" })).toBeTruthy();
    act(() => {
      mediaStateHandler?.({ type: "media_state", id: "mpris.vlc", available: false, stale: false });
    });
    expect(screen.queryByRole("region", { name: "VLC media player player" })).toBeNull();
    expect(screen.getByRole("region", { name: "now playing" })).toBeTruthy();
    const ids = screen.getAllByRole("listitem").map((li) => li.getAttribute("data-row-id"));
    expect(ids.length).toBeGreaterThan(0);
    expect(ids).not.toContain("mpris.vlc");
    // The dead player's history entry is popped, so the next back leaves the view.
    await waitFor(() => expect(window.history.state).toBeNull());
  });

  it("leaving the now-playing view and coming back shows the list", () => {
    render(<App />);
    fireEvent.click(screen.getAllByRole("button", { name: /^Open / })[0]);
    expect(screen.getByRole("region", { name: "VLC media player player" })).toBeTruthy();
    const chrome = screen.getByRole("button", { name: /now playing/i });
    fireEvent.pointerDown(chrome); // leave to the deck
    expect(screen.queryByRole("region", { name: "now playing" })).toBeNull();
    fireEvent.pointerDown(chrome); // and back
    expect(screen.getByRole("region", { name: "now playing" })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "VLC media player player" })).toBeNull();
    expect(screen.getAllByRole("listitem").length).toBeGreaterThan(0);
  });
});

describe("App — demo sensor readings", () => {
  afterEach(cleanup);
  beforeEach(() => {
    window.localStorage.clear();
    window.history.replaceState(null, "", "/?demo=meter");
  });

  it("seeds the meter demo's CPU/MEM readings so cells aren't blank", () => {
    render(<App />);
    // METER_DEMO_SEEDS: cpu_percent 58, mem_percent 41; unseeded cells render "—".
    const values = [...document.querySelectorAll(".stats-row-value")].map((el) => el.textContent);
    expect(values).toEqual(["58%", "41%"]);
  });
});

describe("App — meter staleness follows the connection", () => {
  afterEach(cleanup);
  beforeEach(() => {
    window.localStorage.clear();
    window.history.replaceState(null, "", "/");
  });

  it("greys a live meter when the socket drops", () => {
    const { container, rerender } = render(<App />);
    act(() => {
      onDeck({
        type: "deck",
        app: "test-app",
        jogstrip_enabled: true,
        widgets: [{ id: "cpu", kind: "meter", source: "cpu_percent" }],
      } as ServerDeck);
      widgetUpdateHandler?.({
        type: "widget_update",
        id: "cpu",
        source: "cpu_percent",
        value: 12,
        unit: "%",
        stale: false,
      });
    });
    expect(container.querySelector(".cell-meter")?.classList.contains("cell-meter-stale")).toBe(false);
    mockStatus = "closed";
    rerender(<App />);
    expect(container.querySelector(".cell-meter")?.classList.contains("cell-meter-stale")).toBe(true);
  });
});

describe("App — chrome media icon passive indicator", () => {
  afterEach(cleanup);
  beforeEach(() => {
    send.mockReset();
    onDeck.mockReset();
    chromeMediaHandler = null;
    window.history.replaceState(null, "", "/?demo=default");
  });

  function pushChromeMedia(state: {
    available: boolean;
    playing: boolean;
    playing_count: number;
    supported?: boolean;
  }) {
    act(() => {
      chromeMediaHandler?.({ type: "chrome_media", ...state });
    });
  }

  it("starts outlined when no chrome_media frame has arrived", () => {
    render(<App />);
    const button = screen.getByRole("button", { name: /now playing/i });
    expect(button.className).not.toContain("chrome-btn-playing");
  });

  it("tints the icon when a chrome_media frame reports playing=true", () => {
    render(<App />);
    pushChromeMedia({ available: true, playing: true, playing_count: 1 });
    const button = screen.getByRole("button", { name: /now playing/i });
    expect(button.className).toContain("chrome-btn-playing");
  });

  it("removes the tint when playing flips back to false", () => {
    render(<App />);
    pushChromeMedia({ available: true, playing: true, playing_count: 1 });
    pushChromeMedia({ available: true, playing: false, playing_count: 0 });
    const button = screen.getByRole("button", { name: /now playing/i });
    expect(button.className).not.toContain("chrome-btn-playing");
  });

  it("stays outlined when players are available but none are playing", () => {
    render(<App />);
    pushChromeMedia({ available: true, playing: false, playing_count: 0 });
    const button = screen.getByRole("button", { name: /now playing/i });
    expect(button.className).not.toContain("chrome-btn-playing");
  });
});

describe("App — now playing button visibility", () => {
  afterEach(cleanup);
  beforeEach(() => {
    send.mockReset();
    onDeck.mockReset();
    chromeMediaHandler = null;
    window.history.replaceState(null, "", "/?demo=default");
  });

  function pushChromeMedia(state: {
    available: boolean;
    playing: boolean;
    playing_count: number;
    supported?: boolean;
  }) {
    act(() => {
      chromeMediaHandler?.({ type: "chrome_media", ...state });
    });
  }

  const mediaButton = () =>
    screen.queryByRole("button", { name: /now playing/i });

  it("hides the button when the host has no media support", () => {
    // macOS has no session bus, so the button could never do anything.
    render(<App />);
    pushChromeMedia({
      available: false,
      playing: false,
      playing_count: 0,
      supported: false,
    });
    expect(mediaButton()).toBeNull();
  });

  it("hides the button when no player is present", () => {
    // Nothing playing or paused means nothing to control; frees chrome on portrait phones.
    render(<App />);
    pushChromeMedia({ available: false, playing: false, playing_count: 0 });
    expect(mediaButton()).toBeNull();
  });

  it("shows the button when a player is present but paused", () => {
    // Gate on a session existing, not on playback: a paused player is worth
    // opening to resume, and hiding on pause would churn the layout.
    render(<App />);
    pushChromeMedia({ available: true, playing: false, playing_count: 0 });
    expect(mediaButton()).toBeTruthy();
  });

  it("shows the button before any chrome_media frame arrives", () => {
    // No frame yet, or a daemon predating ``available``, reads as present
    // so older daemons don't silently lose the button.
    render(<App />);
    expect(mediaButton()).toBeTruthy();
  });
});

describe("App — chrome button tooltips", () => {
  afterEach(cleanup);
  beforeEach(() => {
    send.mockReset();
    window.history.replaceState(null, "", "/?demo=default");
  });

  it("every icon-only chrome button shows its tooltip text on focus", async () => {
    render(<App />);
    const cases: Array<{ name: RegExp | string; tipId: string }> = [
      { name: "manual control", tipId: "manual control" },
      // The media button's aria-label changes with playback state.
      { name: /now playing/i, tipId: "now playing" },
      { name: "fullscreen", tipId: "fullscreen" },
      { name: "settings", tipId: "settings" },
    ];
    for (const c of cases) {
      const button = screen.getByRole("button", { name: c.name });
      fireEvent.focus(button);
      const tooltip = await screen.findByRole("tooltip");
      expect(tooltip.textContent).toBe(c.tipId);
      expect(button.getAttribute("aria-describedby")).toBe(tooltip.id);
      // Hide so the next iteration starts clean.
      fireEvent.blur(button);
      await waitFor(() => expect(screen.queryByRole("tooltip")).toBeNull());
    }
  });

  it("chrome buttons without a visible label get a tooltip; buttons with a label do not", () => {
    render(<App />);
    const iconOnly = [
      screen.getByRole("button", { name: "manual control" }),
      screen.getByRole("button", { name: /now playing/i }),
      screen.getByRole("button", { name: "fullscreen" }),
      screen.getByRole("button", { name: "settings" }),
    ];
    for (const b of iconOnly) {
      // aria-describedby is only set while the tooltip is open.
      expect(b.getAttribute("aria-describedby")).toBeNull();
      // The now-playing button also carries a visually hidden state label.
      if (b.getAttribute("aria-label")?.startsWith("now playing")) {
        expect(b.querySelector(".chrome-btn-sr-status")).not.toBeNull();
      }
    }
  });
});

// Chrome buttons act on pointerdown for touch latency, which Enter/Space
// never fire, so they wire onKeyDown separately.

describe("App — chrome keyboard activation", () => {
  afterEach(cleanup);
  beforeEach(() => {
    send.mockReset();
    window.history.replaceState(null, "", "/?demo=default");
  });

  it("Enter activates the manual control button", () => {
    render(<App />);
    const button = screen.getByRole("button", { name: "manual control" });
    expect(button.className).not.toContain("chrome-btn-active");
    fireEvent.keyDown(button, { key: "Enter" });
    expect(button.className).toContain("chrome-btn-active");
  });

  it("Space activates the manual control button", () => {
    render(<App />);
    const button = screen.getByRole("button", { name: "manual control" });
    fireEvent.keyDown(button, { key: " " });
    expect(button.className).toContain("chrome-btn-active");
  });

  it("Enter activates the settings button", () => {
    render(<App />);
    const button = screen.getByRole("button", { name: "settings" });
    fireEvent.keyDown(button, { key: "Enter" });
    expect(button.className).toContain("chrome-btn-active");
  });

  it("Enter activates the now-playing button and sends select_view", () => {
    render(<App />);
    const button = screen.getByRole("button", { name: /now playing/i });
    fireEvent.keyDown(button, { key: "Enter" });
    expect(button.className).toContain("chrome-btn-active");
    expect(send).toHaveBeenCalledWith({ type: "select_view", view: "mpris" });
  });

  it("non-activation keys do not toggle the chrome view", () => {
    render(<App />);
    const button = screen.getByRole("button", { name: "settings" });
    fireEvent.keyDown(button, { key: "a" });
    expect(button.className).not.toContain("chrome-btn-active");
  });

  it("chrome buttons advertise aria-pressed to match the active class", () => {
    render(<App />);
    const manual = screen.getByRole("button", { name: "manual control" });
    const settings = screen.getByRole("button", { name: "settings" });
    const media = screen.getByRole("button", { name: /now playing/i });
    expect(manual.getAttribute("aria-pressed")).toBe("false");
    expect(settings.getAttribute("aria-pressed")).toBe("false");
    expect(media.getAttribute("aria-pressed")).toBe("false");
    fireEvent.keyDown(manual, { key: "Enter" });
    expect(manual.getAttribute("aria-pressed")).toBe("true");
  });
});

describe("App — keyboard shortcuts", () => {
  afterEach(cleanup);
  beforeEach(() => {
    send.mockReset();
    window.history.replaceState(null, "", "/?demo=default");
  });

  it("pressing 1 toggles the trackpad view", () => {
    render(<App />);
    fireEvent.keyDown(window, { key: "1" });
    expect(screen.getByRole("button", { name: "manual control" }).className).toContain("chrome-btn-active");
    fireEvent.keyDown(window, { key: "1" });
    expect(screen.getByRole("button", { name: "manual control" }).className).not.toContain("chrome-btn-active");
  });

  it("pressing 2 opens the now-playing view and sends select_view", () => {
    render(<App />);
    fireEvent.keyDown(window, { key: "2" });
    expect(screen.getByRole("button", { name: /now playing/i }).className).toContain("chrome-btn-active");
    expect(send).toHaveBeenCalledWith({ type: "select_view", view: "mpris" });
  });

  it("pressing 3 opens the settings view", () => {
    render(<App />);
    fireEvent.keyDown(window, { key: "3" });
    expect(screen.getByRole("button", { name: "settings" }).className).toContain("chrome-btn-active");
  });

  it("pressing 4 opens the editor view and sends select_view", () => {
    // The editor has no chrome button, but the ``4`` shortcut still opens it.
    render(<App />);
    fireEvent.keyDown(window, { key: "4" });
    expect(screen.getByRole("region", { name: "deck editor" })).toBeTruthy();
    expect(send).toHaveBeenCalledWith({ type: "select_view", view: "editor" });
  });

  it("Escape returns to the deck view and clears the now-playing view", () => {
    render(<App />);
    fireEvent.keyDown(window, { key: "2" });
    expect(screen.getByRole("button", { name: /now playing/i }).className).toContain("chrome-btn-active");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.getByRole("button", { name: /now playing/i }).className).not.toContain("chrome-btn-active");
    expect(send.mock.calls.map((c) => c[0])).toContainEqual({ type: "clear_view" });
  });

  it("Escape clears the editor view and sends clear_view", () => {
    render(<App />);
    fireEvent.keyDown(window, { key: "4" });
    expect(screen.getByRole("region", { name: "deck editor" })).toBeTruthy();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("region", { name: "deck editor" })).toBeNull();
    expect(send.mock.calls.map((c) => c[0])).toContainEqual({ type: "clear_view" });
  });

  it("shortcuts are suppressed when an input is focused", () => {
    render(<App />);
    // Open the trackpad so the IME input mounts, then type ``1`` into it.
    fireEvent.keyDown(window, { key: "1" });
    const ime = screen.getByLabelText("Remote keyboard");
    ime.focus();
    fireEvent.keyDown(ime, { key: "1" });
    expect(screen.getByRole("button", { name: "manual control" }).className).toContain("chrome-btn-active");
  });
});

describe("App — focus restoration", () => {
  afterEach(cleanup);
  beforeEach(() => {
    send.mockReset();
    authenticate.mockReset();
    deauthenticate.mockReset();
    mockStatus = "open";
    window.history.replaceState(null, "", "/?demo=default");
  });

  it("the gate says the password was wrong only once the daemon refuses it", () => {
    mockStatus = "unauthorized";
    const { rerender } = render(<App />);
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "wrong" } });
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));
    expect(authenticate).toHaveBeenCalledWith("wrong");
    expect(screen.queryByText("Incorrect password. Try again.")).toBeNull();

    mockPasswordRejected = true;
    rerender(<App />);
    expect(screen.getByText("Incorrect password. Try again.")).not.toBeNull();
  });

  it("moves focus to the surface when the password gate closes", async () => {
    mockStatus = "unauthorized";
    const { rerender } = render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));
    mockStatus = "open";
    rerender(<App />);
    // Let the 0ms focus timeout run.
    await new Promise((r) => setTimeout(r, 10));
    const surface = document.querySelector(".surface");
    expect(surface).not.toBeNull();
    expect(document.activeElement).toBe(surface);
  });

  it("returns focus to the trackpad button after closing the trackpad view", async () => {
    render(<App />);
    fireEvent.keyDown(window, { key: "1" });
    expect(screen.getByRole("button", { name: "manual control" }).className).toContain("chrome-btn-active");
    await act(async () => {
      fireEvent.keyDown(window, { key: "Escape" });
    });
    await new Promise((r) => setTimeout(r, 100));
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "manual control" }));
  });

  it("returns focus to the settings button after closing the settings view", async () => {
    render(<App />);
    fireEvent.keyDown(window, { key: "3" });
    await act(async () => {
      fireEvent.keyDown(window, { key: "Escape" });
    });
    await new Promise((r) => setTimeout(r, 10));
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "settings" }));
  });

  it("moves focus without scrolling, so an embedded client can't scroll its host page", async () => {
    // The homepage embeds the client in iframes; a plain focus() there
    // scrolls the parent page to the iframe.
    const focus = vi.spyOn(HTMLElement.prototype, "focus");
    try {
      render(<App />);
      fireEvent.keyDown(window, { key: "1" });
      await new Promise((r) => setTimeout(r, 10));
      await act(async () => {
        fireEvent.keyDown(window, { key: "Escape" });
      });
      await new Promise((r) => setTimeout(r, 10));
      expect(focus.mock.calls.length).toBeGreaterThanOrEqual(2);
      for (const call of focus.mock.calls) expect(call[0]).toMatchObject({ preventScroll: true });
    } finally {
      focus.mockRestore();
    }
  });

  it("lands focus on play/pause, not Previous, when now playing opens", async () => {
    // The primary control of a view is marked ``data-autofocus``; the
    // first focusable (the Previous skip button) is only the fallback.
    window.history.replaceState(null, "", "/?demo=mpris");
    render(<App />);
    await new Promise((r) => setTimeout(r, 10));
    expect(document.activeElement?.className).toContain("nowplaying-play");
  });

  it("shows the focus ring only when the view was reached by keyboard", async () => {
    // Open on load (deep link, demo) or by tap: no ring. By keyboard: ring.
    const focus = vi.spyOn(HTMLElement.prototype, "focus");
    try {
      window.history.replaceState(null, "", "/?demo=mpris");
      render(<App />);
      await new Promise((r) => setTimeout(r, 10));
      expect(focus.mock.calls.at(-1)?.[0]).toMatchObject({ focusVisible: false });
      cleanup();
      focus.mockClear();

      window.history.replaceState(null, "", "/?demo=default");
      render(<App />);
      fireEvent.keyDown(window, { key: "1" });
      await new Promise((r) => setTimeout(r, 10));
      expect(focus.mock.calls.at(-1)?.[0]).toMatchObject({ focusVisible: true });
    } finally {
      focus.mockRestore();
    }
  });

  it("returns focus to the settings button after closing the editor view", async () => {
    // The editor is launched from Settings, so that is its focus origin.
    render(<App />);
    fireEvent.keyDown(window, { key: "4" });
    await act(async () => {
      fireEvent.keyDown(window, { key: "Escape" });
    });
    await new Promise((r) => setTimeout(r, 100));
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "settings" }));
  });
});

describe("App — screen-reader headings", () => {
  afterEach(cleanup);
  beforeEach(() => {
    send.mockReset();
    window.history.replaceState(null, "", "/?demo=default");
  });

  it("renders an h1 at the top of the main landmark", () => {
    render(<App />);
    const heading = screen.getByRole("heading", { level: 1 });
    expect(heading).not.toBeNull();
    expect(heading.closest("main")).not.toBeNull();
  });

  it("shows the app name as the heading in deck view", () => {
    render(<App />);
    // The default demo deck has no display_name, so the raw app token shows.
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
      "default (demo)",
    );
  });

  it("shows display_name as the heading when the deck has one", () => {
    window.history.replaceState(null, "", "/?demo=firefox");
    render(<App />);
    // Firefox demo has display_name: "Firefox".
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
      "Firefox",
    );
  });

  it("heading changes to Settings when the settings view opens", () => {
    render(<App />);
    fireEvent.keyDown(window, { key: "3" });
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
      "Settings",
    );
  });

  it("heading changes to Manual control when the trackpad view opens", () => {
    render(<App />);
    fireEvent.keyDown(window, { key: "1" });
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
      "Manual control",
    );
  });

  it("heading changes to Now playing when the media view opens", () => {
    render(<App />);
    fireEvent.keyDown(window, { key: "2" });
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
      "Now playing",
    );
  });

  it("heading changes to Deck editor when the editor view opens", () => {
    render(<App />);
    fireEvent.keyDown(window, { key: "4" });
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
      "Deck editor",
    );
  });

  it("heading returns to the app name when returning to the deck", () => {
    render(<App />);
    fireEvent.keyDown(window, { key: "3" });
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
      "Settings",
    );
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
      "default (demo)",
    );
  });
});

describe("App — stage 1 fallback header suffix", () => {
  afterEach(cleanup);
  beforeEach(() => {
    send.mockReset();
    onDeck.mockReset();
    mockStatus = "open";
    window.history.replaceState(null, "", "/?demo=default");
  });

  it("appends (wm_class) to the heading when is_default is true", () => {
    render(<App />);
    act(() => {
      onDeck({
        type: "deck",
        app: "default",
        display_name: "Home",
        jogstrip_enabled: true,
        widgets: [],
        focused_app: {
          app_id: "org.xfce.Terminal",
          wm_class: "xterm",
          title: "xterm",
          is_browser: false,
        },
        is_default: true,
      });
    });
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
      "Home (xterm)",
    );
  });

  it("appends (app_id) to the heading when wm_class is null", () => {
    render(<App />);
    act(() => {
      onDeck({
        type: "deck",
        app: "default",
        display_name: "Home",
        jogstrip_enabled: true,
        widgets: [],
        focused_app: {
          app_id: "org.kde.dolphin",
          wm_class: null,
          title: null,
          is_browser: false,
        },
        is_default: true,
      });
    });
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
      "Home (org.kde.dolphin)",
    );
  });

  it("does not append a suffix when is_default is false", () => {
    render(<App />);
    act(() => {
      onDeck({
        type: "deck",
        app: "firefox",
        display_name: "Firefox",
        jogstrip_enabled: true,
        widgets: [],
        focused_app: {
          app_id: "firefox",
          wm_class: "firefox",
          title: "Mozilla",
          is_browser: true,
        },
        is_default: false,
      });
    });
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
      "Firefox",
    );
  });

  it("does not append a suffix when focused_app is null", () => {
    render(<App />);
    act(() => {
      onDeck({
        type: "deck",
        app: "default",
        display_name: "Home",
        jogstrip_enabled: true,
        widgets: [],
        focused_app: null,
        is_default: true,
      });
    });
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
      "Home",
    );
  });

  it("appends the suffix to the aria-live deck announcement", () => {
    render(<App />);
    act(() => {
      onDeck({
        type: "deck",
        app: "default",
        display_name: "Home",
        jogstrip_enabled: true,
        widgets: [],
        focused_app: {
          app_id: "xterm",
          wm_class: "xterm",
          title: "xterm",
          is_browser: false,
        },
        is_default: true,
      });
    });
    expect(screen.getByRole("status").textContent).toBe(
      "Deck: Home (xterm)",
    );
  });

  it("appends the suffix to the visible chrome badge", () => {
    const { container } = render(<App />);
    act(() => {
      onDeck({
        type: "deck",
        app: "default",
        display_name: "Home",
        jogstrip_enabled: true,
        widgets: [],
        focused_app: {
          app_id: "xterm",
          wm_class: "xterm",
          title: "xterm",
          is_browser: false,
        },
        is_default: true,
      });
    });
    expect(
      container.querySelector(".app-badge-name")?.textContent,
    ).toBe("Home (xterm)");
  });
});

describe("App — aria-live announcements", () => {
  afterEach(cleanup);
  beforeEach(() => {
    send.mockReset();
    onDeck.mockReset();
    mockStatus = "open";
    window.history.replaceState(null, "", "/?demo=default");
  });

  it("renders a role=status live region in the chrome", () => {
    render(<App />);
    const status = screen.getByRole("status");
    expect(status).not.toBeNull();
  });

  it("announces a connection status change from open to closed", () => {
    const { rerender } = render(<App />);
    mockStatus = "closed";
    rerender(<App />);
    expect(screen.getByRole("status").textContent).toBe("Disconnected");
  });

  it("announces a connection status change to reconnecting", () => {
    const { rerender } = render(<App />);
    mockStatus = "connecting";
    rerender(<App />);
    expect(screen.getByRole("status").textContent).toBe("Reconnecting");
  });

  it("announces a sign-in-needed status change (issue #160 rename)", () => {
    const { rerender } = render(<App />);
    mockStatus = "unauthorized";
    rerender(<App />);
    // "Locked" means the desktop session; the deckd password gate is "sign-in needed".
    expect(screen.getByRole("status").textContent).toBe("Sign-in needed");
  });

  it("announces connected when returning from closed", () => {
    mockStatus = "closed";
    const { rerender } = render(<App />);
    mockStatus = "open";
    rerender(<App />);
    expect(screen.getByRole("status").textContent).toBe("Connected");
  });

  it("announces a deck switch", () => {
    const { rerender } = render(<App />);
    act(() => {
      onDeck({
        type: "deck",
        app: "test-app",
        display_name: "Test App",
        jogstrip_enabled: true,
        widgets: [],
      });
    });
    rerender(<App />);
    expect(screen.getByRole("status").textContent).toBe("Deck: Test App");
  });

  it("falls back to the raw app token when the deck has no display_name", () => {
    render(<App />);
    act(() => {
      onDeck({
        type: "deck",
        app: "generic-app",
        jogstrip_enabled: true,
        widgets: [],
      });
    });
    expect(screen.getByRole("status").textContent).toBe("Deck: generic-app");
  });

  it("does not announce on the initial render", () => {
    render(<App />);
    expect(screen.getByRole("status").textContent).toBe("");
  });
});

describe("App — accessibility CSS classes", () => {
  afterEach(cleanup);
  beforeEach(() => {
    send.mockReset();
  });

  it("applies a11y-larger-controls class when larger controls is on", () => {
    window.history.replaceState(null, "", "/?demo=default&largerControls=1");
    render(<App />);
    const app = document.querySelector(".app");
    expect(app?.classList.contains("a11y-larger-controls")).toBe(true);
  });

  it("applies a11y-high-contrast class when high contrast is on", () => {
    window.history.replaceState(null, "", "/?demo=default&highContrast=1");
    render(<App />);
    const app = document.querySelector(".app");
    expect(app?.classList.contains("a11y-high-contrast")).toBe(true);
  });

  it("applies a11y-reduce-motion class when reduce motion is on", () => {
    window.history.replaceState(null, "", "/?demo=default&reduceMotion=1");
    render(<App />);
    const app = document.querySelector(".app");
    expect(app?.classList.contains("a11y-reduce-motion")).toBe(true);
  });

  it("does not apply a11y classes when toggles are off", () => {
    window.history.replaceState(null, "", "/?demo=default");
    render(<App />);
    const app = document.querySelector(".app");
    expect(app?.classList.contains("a11y-larger-controls")).toBe(false);
    expect(app?.classList.contains("a11y-high-contrast")).toBe(false);
    expect(app?.classList.contains("a11y-reduce-motion")).toBe(false);
  });

  it("applies all three classes when all toggles are on", () => {
    window.history.replaceState(null, "", "/?demo=default&largerControls=1&highContrast=1&reduceMotion=1");
    render(<App />);
    const app = document.querySelector(".app");
    expect(app?.classList.contains("a11y-larger-controls")).toBe(true);
    expect(app?.classList.contains("a11y-high-contrast")).toBe(true);
    expect(app?.classList.contains("a11y-reduce-motion")).toBe(true);
  });
});

describe("App — session lock takeover", () => {
  afterEach(cleanup);
  beforeEach(() => {
    send.mockReset();
    sessionStateHandler = null;
    mockStatus = "open";
    window.history.replaceState(null, "", "/?demo=default");
  });

  it("replaces the grid with the lock takeover when locked", () => {
    render(<App />);
    expect(screen.getByRole("button", { name: /open/i })).toBeTruthy();
    act(() => sessionStateHandler?.({ type: "state", locked: true, blanked: false }));
    expect(screen.getAllByText("Screen locked").length).toBeGreaterThan(0);
    expect(screen.getByText(/Screensaver or lock screen/)).toBeTruthy();
    expect(screen.getByText(/Input is held until you unlock/)).toBeTruthy();
  });

  it("names the host in the lock copy", () => {
    render(<App />);
    act(() => sessionStateHandler?.({ type: "state", locked: true, blanked: false }));
    expect(screen.getAllByText(/localhost/).length).toBeGreaterThan(0);
  });

  it("keeps the connection dot's 'live' status while locked", () => {
    render(<App />);
    act(() => sessionStateHandler?.({ type: "state", locked: true, blanked: false }));
    expect(screen.getByText("live")).toBeTruthy();
  });

  it("reads 'Screen locked' on the app badge while locked", () => {
    render(<App />);
    act(() => sessionStateHandler?.({ type: "state", locked: true, blanked: false }));
    const badge = document.querySelector(".app-badge-name, .app-name");
    expect(badge?.textContent).toBe("Screen locked");
  });

  it("disables the running-programs and trackpad chrome buttons while locked", () => {
    render(<App />);
    act(() => sessionStateHandler?.({ type: "state", locked: true, blanked: false }));
    const windowsBtn = screen.getByRole("button", { name: /running programs/i });
    const trackpadBtn = screen.getByRole("button", { name: /manual control/i });
    expect(windowsBtn.getAttribute("disabled")).toBe("");
    expect(trackpadBtn.getAttribute("disabled")).toBe("");
  });

  it("while locked, the trackpad and running-programs shortcuts do nothing but now playing still opens", () => {
    render(<App />);
    act(() => sessionStateHandler?.({ type: "state", locked: true, blanked: false }));
    for (const key of ["1", "5"]) {
      const event = new KeyboardEvent("keydown", { key, cancelable: true });
      act(() => {
        window.dispatchEvent(event);
      });
      expect(event.defaultPrevented).toBe(false);
    }
    fireEvent.pointerDown(screen.getByRole("button", { name: /manual control/i }));
    expect(window.location.pathname).toBe("/");
    expect(send).not.toHaveBeenCalled();
    fireEvent.keyDown(window, { key: "2" });
    expect(send).toHaveBeenCalledWith({ type: "select_view", view: "mpris" });
  });

  it("announces the lock and the unlock in the live region, and restores the grid", () => {
    render(<App />);
    const liveRegion = () => document.querySelector('span.sr-only[role="status"]');
    act(() => sessionStateHandler?.({ type: "state", locked: true, blanked: false }));
    expect(liveRegion()?.textContent).toBe("Screen locked");
    act(() => sessionStateHandler?.({ type: "state", locked: false, blanked: false }));
    expect(liveRegion()?.textContent).toBe("Home");
    expect(screen.queryByText("Screen locked")).toBeNull();
    expect(screen.getByRole("button", { name: /open/i })).toBeTruthy();
  });

  it("shows the asleep banner (input stays enabled) on blank-without-lock", () => {
    render(<App />);
    act(() => sessionStateHandler?.({ type: "state", locked: false, blanked: true }));
    expect(screen.getByText(/Screen asleep — press anything to wake/)).toBeTruthy();
    // Grid buttons stay so a press can wake the host.
    expect(screen.getByRole("button", { name: /open/i })).toBeTruthy();
  });

  it("shows the running-programs locked empty state, naming the host, when the lock lands on that view", () => {
    render(<App />);
    fireEvent.pointerDown(screen.getByRole("button", { name: "running programs" }));
    act(() => sessionStateHandler?.({ type: "state", locked: true, blanked: false }));
    expect(screen.getByText("Screen locked — unlock localhost to switch windows.")).toBeTruthy();
  });
});

// jsdom has no Fullscreen API: stub what the hook touches and drive state
// through "fullscreenchange", as a browser would.
describe("App — fullscreen toggle", () => {
  afterEach(cleanup);
  beforeEach(() => {
    send.mockReset();
    window.history.replaceState(null, "", "/?demo=default");
  });
  afterEach(() => {
    const doc = document as unknown as Record<string, unknown>;
    delete doc.fullscreenEnabled;
    delete doc.fullscreenElement;
    delete (document.documentElement as unknown as Record<string, unknown>).requestFullscreen;
    delete doc.exitFullscreen;
  });

  it("requests fullscreen on tap, then exits on the second tap", async () => {
    render(<App />);
    const button = screen.getByRole("button", { name: "fullscreen" });
    expect(button.getAttribute("aria-pressed")).toBe("false");

    const doc = document as unknown as Record<string, unknown>;
    doc.fullscreenEnabled = true;

    const requestFullscreen = vi.fn(() => Promise.resolve());
    (document.documentElement as unknown as Record<string, unknown>).requestFullscreen =
      requestFullscreen;

    fireEvent.pointerDown(button);
    await waitFor(() => expect(requestFullscreen).toHaveBeenCalledTimes(1));

    // A real browser flips fullscreenElement then fires the event.
    doc.fullscreenElement = document.documentElement;
    fireEvent(document, new Event("fullscreenchange"));
    const pressed = screen.getByRole("button", { name: "exit fullscreen" });
    expect(pressed.getAttribute("aria-pressed")).toBe("true");

    const exitFullscreen = vi.fn(() => Promise.resolve());
    (document as unknown as Record<string, unknown>).exitFullscreen = exitFullscreen;

    fireEvent.pointerDown(pressed);
    await waitFor(() => expect(exitFullscreen).toHaveBeenCalledTimes(1));

    doc.fullscreenElement = null;
    fireEvent(document, new Event("fullscreenchange"));
    expect(screen.getByRole("button", { name: "fullscreen" }).getAttribute("aria-pressed")).toBe("false");
  });

  it("is a no-op when the Fullscreen API is unavailable", () => {
    render(<App />);
    // No stubs installed: fullscreenEnabled is undefined.
    fireEvent.pointerDown(screen.getByRole("button", { name: "fullscreen" }));
    expect(screen.getByRole("button", { name: "fullscreen" }).getAttribute("aria-pressed")).toBe("false");
  });
});

describe("App — reconnect overlay", () => {
  afterEach(cleanup);
  beforeEach(() => {
    send.mockReset();
    cancelReconnect.mockReset();
    retryNow.mockReset();
    mockStatus = "open";
    mockAttempt = 0;
    mockLastError = "";
    mockCancelled = false;
    mockRetrying = false;
    window.history.replaceState(null, "", "/?demo=default");
  });

  it("hides itself when the socket is open", () => {
    render(<App />);
    expect(screen.queryByText(/Reconnecting/)).toBeNull();
    expect(screen.queryByText("Disconnected")).toBeNull();
  });

  it("shows attempt count and last error while reconnecting", () => {
    mockStatus = "connecting";
    mockAttempt = 2;
    mockLastError = "daemon not reachable";
    render(<App />);
    expect(screen.getByText("Reconnecting…")).toBeTruthy();
    expect(screen.getByText(/Attempt 2 — daemon not reachable/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Cancel reconnecting" })).toBeTruthy();
  });

  it("cancels the retry loop", () => {
    mockStatus = "connecting";
    mockAttempt = 1;
    mockRetrying = true;
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Cancel reconnecting" }));
    expect(cancelReconnect).toHaveBeenCalledTimes(1);
  });

  it("offers Retry once cancelled and re-arms the connection", () => {
    mockStatus = "closed";
    mockCancelled = true;
    mockLastError = "connection lost (code 1006)";
    render(<App />);
    expect(screen.getByText("Disconnected")).toBeTruthy();
    expect(screen.getByText("connection lost (code 1006)")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Retry connection" }));
    expect(retryNow).toHaveBeenCalledTimes(1);
  });
});

describe("App — deck error feedback", () => {
  afterEach(cleanup);
  beforeEach(() => {
    send.mockReset();
    onDeck.mockReset();
    mockStatus = "open";
    window.history.replaceState(null, "", "/?demo=default");
  });

  it("names the deck and offending widget, and returns to the focused app", () => {
    render(<App />);
    act(() => {
      onDeck({
        type: "deck",
        app: "default",
        jogstrip_enabled: true,
        widgets: [],
        error: "1 validation error for Deck",
        error_deck: "firefox",
        error_widget: "back",
      });
    });
    expect(screen.getByText(/Couldn't load the "firefox" deck/)).toBeTruthy();
    expect(screen.getByText(/Widget "back" is invalid/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /return to focused app/i }));
    expect(send).toHaveBeenCalledWith({ type: "clear_view" });
  });

  it("announces the deck error via the live region", () => {
    render(<App />);
    act(() => {
      onDeck({
        type: "deck",
        app: "default",
        jogstrip_enabled: true,
        widgets: [],
        error: "1 validation error for Deck",
        error_deck: "firefox",
      });
    });
    expect(screen.getByRole("status").textContent).toBe("Deck error: firefox");
  });
});

describe("App — media error toast", () => {
  afterEach(cleanup);
  beforeEach(() => {
    send.mockReset();
    mediaErrorHandler = null;
    mockStatus = "open";
    window.history.replaceState(null, "", "/?demo=mpris");
  });

  it("surfaces a media_error frame naming the player", () => {
    render(<App />);
    act(() =>
      mediaErrorHandler?.({
        type: "media_error",
        id: "mpris.vlc",
        player: "VLC media player",
        message: "player disappeared",
        retryable: true,
      }),
    );
    // The now-playing rows also name the player; the toast is the only
    // element carrying the failure message.
    expect(screen.getByText(/player disappeared/)).toBeTruthy();
    expect(screen.getAllByText("VLC media player").length).toBeGreaterThan(0);
  });

  it("retries by re-sending the last command for that id", () => {
    render(<App />);
    // Send through the real cell so the App records it as the last command.
    fireEvent.click(screen.getAllByLabelText("Next")[0]);
    const sent = send.mock.calls[send.mock.calls.length - 1][0];
    if (sent.type !== "media_command") throw new Error("expected media_command");

    act(() =>
      mediaErrorHandler?.({
        type: "media_error",
        id: sent.id,
        player: "VLC media player",
        message: "player rejected the command",
        retryable: true,
      }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(send.mock.calls[send.mock.calls.length - 1][0]).toEqual(sent);
  });

  it("dismisses without re-sending", () => {
    render(<App />);
    const before = send.mock.calls.length;
    act(() =>
      mediaErrorHandler?.({
        type: "media_error",
        id: "mpris.vlc",
        player: "VLC media player",
        message: "player disappeared",
        retryable: true,
      }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText(/player disappeared/)).toBeNull();
    expect(send.mock.calls.length).toBe(before);
  });
});

describe("App — action error toast", () => {
  afterEach(cleanup);
  beforeEach(() => {
    send.mockReset();
    actionErrorHandler = null;
    mediaErrorHandler = null;
    mockStatus = "open";
    window.history.replaceState(null, "", "/?demo=mpris");
  });

  const blocked: ServerActionError = {
    type: "action_error",
    id: "new-window",
    reason: "permission_denied",
    issue_id: "automation_system_events_missing",
    message: "Key press blocked: deckd.app needs Automation permission to control System Events.",
  };

  it("shows the message and announces it", () => {
    render(<App />);
    act(() => actionErrorHandler?.(blocked));
    expect(screen.getAllByText(blocked.message).length).toBeGreaterThan(0);
    expect(screen.getByRole("status").textContent).toBe(blocked.message);
  });

  it("dismisses", () => {
    render(<App />);
    act(() => actionErrorHandler?.(blocked));
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(document.querySelector(".media-error-toast")).toBeNull();
  });

  it("the newer failure replaces the older toast", () => {
    render(<App />);
    act(() => actionErrorHandler?.(blocked));
    act(() =>
      mediaErrorHandler?.({
        type: "media_error",
        id: "mpris.vlc",
        player: "VLC media player",
        message: "player disappeared",
        retryable: true,
      }),
    );
    expect(document.querySelectorAll(".media-error-toast").length).toBe(1);
    expect(screen.getByText(/player disappeared/)).toBeTruthy();
    act(() => actionErrorHandler?.(blocked));
    expect(document.querySelectorAll(".media-error-toast").length).toBe(1);
    expect(screen.queryByText(/player disappeared/)).toBeNull();
  });
});
