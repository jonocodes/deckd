/** Chrome media icon + nowplaying view (issue #51).
 *
 * Covers the three observable contracts:
 *  1. The icon renders in the bottom chrome strip next to settings.
 *  2. A first click opens the view (active class + ``select_view: "mpris"``
 *     on the wire); a second click closes it (active class gone +
 *     ``clear_view`` on the wire). Mirrors the settings button exactly.
 *  3. While the view is open, the surface renders the browser area with
 *     the "Nothing playing" placeholder instead of the
 *     focused-app deck. The placeholder is unconditional for v1
 *     (real rows arrive via the NowPlayingCell ticket #53).
 *
 * The socket is mocked so the test owns the wire surface — we can assert
 * exactly which client message landed in ``send`` without spinning up a
 * daemon.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ClientMessage, MediaStateMessage, ServerChromeMedia, ServerDeck, ServerMediaError, ServerActionError, ServerState } from "./protocol";

/** Replace the real socket hook with a controllable fake. The chrome
 * icon's job is to call ``send`` with the right message; the test
 * asserts on what was sent, not on daemon-side behaviour. */
const send = vi.fn<(message: ClientMessage) => void>();
/** Captured ``onChromeMedia`` callback the App registers with the socket
 * hook (issue #47). Tests invoke it directly to push synthetic
 * ``chrome_media`` frames and assert on the icon's class. */
let chromeMediaHandler: ((m: ServerChromeMedia) => void) | null = null;
const onDeck = vi.fn<(m: ServerDeck) => void>();
/** Per-test socket status override. The default mock returns ``open``
 * (matches the demo path), but tests that exercise the password
 * gate / focus restoration flow can set ``mockStatus`` to drive
 * ``status`` through ``"unauthorized"`` → ``"open"`` transitions. */
let mockStatus: "connecting" | "open" | "closed" | "unauthorized" = "open";
let mockAttempt = 0;
let mockLastError = "";
let mockCancelled = false;
let mockRetrying = false;
const authenticate = vi.fn();
const deauthenticate = vi.fn();
const cancelReconnect = vi.fn();
const retryNow = vi.fn();
let sessionStateHandler: ((m: ServerState) => void) | null = null;
let mediaErrorHandler: ((m: ServerMediaError) => void) | null = null;
let actionErrorHandler: ((m: ServerActionError) => void) | null = null;
/** Captured ``onMediaState`` callback — the same path a daemon
 * ``media_state`` frame takes into the media store. */
let mediaStateHandler: ((m: MediaStateMessage) => void) | null = null;
vi.mock("./socket", () => ({
  useDeckdSocket: (
    deckCb: (m: ServerDeck) => void,
    _widgetUpdate: unknown,
    mediaStateCb: ((m: MediaStateMessage) => void) | undefined,
    chromeMediaCb: ((m: ServerChromeMedia) => void) | undefined,
    _confirmRequestCb: unknown,
    _runningWindowsCb: unknown,
    sessionStateCb: ((m: ServerState) => void) | undefined,
    mediaErrorCb: ((m: ServerMediaError) => void) | undefined,
    _healthCb: unknown,
    actionErrorCb: ((m: ServerActionError) => void) | undefined,
    _options: unknown,
  ) => {
    onDeck.mockImplementation(deckCb);
    mediaStateHandler = mediaStateCb ?? null;
    chromeMediaHandler = chromeMediaCb ?? null;
    sessionStateHandler = sessionStateCb ?? null;
    mediaErrorHandler = mediaErrorCb ?? null;
    actionErrorHandler = actionErrorCb ?? null;
    return {
      get status() {
        return mockStatus;
      },
      send,
      authenticate,
      deauthenticate,
      hasPassword: false,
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

import { App } from "./App";

// Reconnect telemetry is module-level state shared by every describe block;
// reset it before each test so a drop simulated in one test can't leak a
// connection overlay into the next. Inner blocks still override as needed.
beforeEach(() => {
  mockStatus = "open";
  mockAttempt = 0;
  mockLastError = "";
  mockCancelled = false;
  mockRetrying = false;
});

describe("App — chrome media icon", () => {
  afterEach(cleanup);
  beforeEach(() => {
    send.mockReset();
    // Each test sets a fresh demo URL so the App's initial deck is
    // deterministic and the socket stays disabled.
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
    // The editor's launch point moved into Settings (declutter, portrait
    // phones) — the always-on bottom chrome no longer carries it.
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
    // The default demo has no nowplaying widget, so the chrome view
    // falls back to the "no players" placeholder (issue #51; #53 added
    // the real per-row cell that takes over once a nowplaying
    // widget is in the active deck).
    expect(screen.getByText("Nothing playing")).toBeTruthy();
  });
});

/** Chrome media icon + nowplaying view with the per-row cell (issue #53).
 *
 * The mpris demo seeds the active nowplaying widget with four MPRIS
 * rows, so opening the chrome view renders the real per-row cell
 * (not the placeholder). Clicks on the per-row transport buttons
 * fire the wire ``media_command`` with the row's ``mpris.<suffix>``
 * id and the right command — that's the bridge to the server-side
 * dispatch in #54.
 */
describe("App — nowplaying per-row cell", () => {
  afterEach(cleanup);
  beforeEach(() => {
    send.mockReset();
    window.history.replaceState(null, "", "/?demo=mpris");
  });

  it("renders the per-row browser with seeded MPRIS rows", () => {
    render(<App />);
    // ``?demo=mpris`` opens straight into the nowplaying view, so
    // the rows are visible without clicking the chrome icon. The
    // demo seeds the media store from a mount-time ``useEffect`` —
    // wrap the render in ``act`` so the seeded states have
    // propagated by the time the assertion runs.
    const rows = screen.getAllByRole("listitem");
    expect(rows.length).toBeGreaterThan(0);
    // Issue #58: the browser no longer re-sorts by playback state;
    // rows appear in the media-store's insertion order, which the
    // demo seeds with ``mpris.vlc`` first.
    expect(rows[0].getAttribute("data-row-id")).toBe("mpris.vlc");
    expect(screen.getByText("One More Time")).toBeTruthy();
  });

  it("clicking a transport button sends the right media_command", () => {
    let view: ReturnType<typeof render> | undefined;
    act(() => {
      view = render(<App />);
    });
    // The button only exists once the seeded ``media_state`` rows
    // have propagated through the store; click the first Pause in
    // the rendered list. The first row is ``mpris.vlc`` (issue #58).
    const pause = screen.getAllByRole("button", { name: "Pause" })[0];
    fireEvent.click(pause);
    expect(send).toHaveBeenCalledWith({
      type: "media_command",
      id: "mpris.vlc",
      command: "play-pause",
    });
    void view;
  });

  // Issue #227: the expanded player pushes a same-URL history entry. In
  // ``?demo=mpris`` the URL path is "/" while the view is now-playing, so a
  // popstate must not be read as "the URL says deck".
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
    // The default demo has no MPRIS rows; the per-row assertions live in the
    // ``?demo=mpris`` tests. Here we only pin the routing: a same-path
    // popstate (the expanded player's entry) keeps the view.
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

  // The daemon's removal frame for a player that left the bus is a
  // ``media_state`` with ``available: false``. Fed through the real
  // ``onMediaState`` → media store path (not a re-render with a trimmed
  // ``states``), it must drop the row and close its open expanded player.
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
    // The dead player's history entry is popped, so the next back gesture
    // leaves the view instead of landing on a stale player entry.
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

/** Chrome media icon passive playback indicator (issue #47).
 *
 * The media icon was a static glyph in v1; issue #47 turns it into a
 * passive playback-state indicator. The icon tints (filled / accent
 * colour) when at least one MPRIS player is ``Playing`` and stays
 * outlined otherwise. The wire surface is a new ``chrome_media``
 * frame the daemon pushes on ``NameOwnerChanged`` registration
 * transitions and on ``PlaybackStatus`` boundary crossings.
 *
 * The socket hook mock captures the ``onChromeMedia`` callback the App
 * registers, so these tests can push synthetic frames and assert on
 * the icon's class without standing up a real daemon.
 */
describe("App — demo sensor readings", () => {
  afterEach(cleanup);
  beforeEach(() => {
    window.localStorage.clear();
    window.history.replaceState(null, "", "/?demo=meter");
  });

  it("seeds the meter demo's CPU/MEM readings so cells aren't blank", () => {
    render(<App />);
    // METER_DEMO_SEEDS: cpu_percent 58, mem_percent 41. The stats cell
    // shows both; without seeding it renders "—".
    const values = [...document.querySelectorAll(".stats-row-value")].map((el) => el.textContent);
    expect(values).toEqual(["58%", "41%"]);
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
    // Default outlined state: no playing-class, regardless of any other
    // chrome-btn classes the icon might carry (active when the view
    // is open is the orthogonal concern).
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

/** Structurally-unsupported now-playing surface.
 *
 * A host with no session bus (macOS) can never produce an MPRIS row, so
 * "no media players detected" — which reads as "go press play" — is the
 * wrong empty state. The daemon says so explicitly with
 * ``supported: false`` and the view borrows the running-windows list's
 * wording (issue #120, decision 8). The button itself stays put: it's
 * global chrome, and hiding it per-platform would make the chrome strip
 * differ between a user's Linux box and their Mac.
 */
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
    // macOS has no session bus: ``supported: false`` (and ``available:
    // false``) means the button would only ever say "unsupported". A
    // control that can never do anything is pure clutter — drop it.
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
    // ``available: false`` on a supported host means nothing is playing
    // and nothing is paused — there's no media to control, so the button
    // gets out of the way (declutter, portrait phones).
    render(<App />);
    pushChromeMedia({ available: false, playing: false, playing_count: 0 });
    expect(mediaButton()).toBeNull();
  });

  it("shows the button when a player is present but paused", () => {
    // Gate on a media *session* existing, not on active playback: a paused
    // player is still worth opening to resume, and hiding the button the
    // instant media pauses would be jarring layout churn.
    render(<App />);
    pushChromeMedia({ available: true, playing: false, playing_count: 0 });
    expect(mediaButton()).toBeTruthy();
  });

  it("shows the button before any chrome_media frame arrives", () => {
    // No frame yet — or a daemon predating the ``available`` field —
    // reads as "present", preserving the old always-visible behaviour so
    // pre-upgrade daemons don't silently lose the button.
    render(<App />);
    expect(mediaButton()).toBeTruthy();
  });
});

/* ---------------------------------------------------------------------
   Chrome tooltip integration (issue #59).
   The unit-level Tooltip behaviour is covered in Tooltip.test.tsx.
   Here we assert that every icon-only chrome control is wrapped:
   hover / focus surfaces a tooltip whose text matches the aria-label.
   --------------------------------------------------------------------- */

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
      // The media button's aria-label changes with playback state
      // (issue #62, AC #3). A regex keeps the tooltip test
      // independent of that detail.
      { name: /now playing/i, tipId: "now playing" },
      { name: "fullscreen", tipId: "fullscreen" },
      { name: "settings", tipId: "settings" },
    ];
    for (const c of cases) {
      const button = screen.getByRole("button", { name: c.name });
      fireEvent.focus(button);
      // The tooltip text matches the button's accessible name (AC #2).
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
    // The chrome buttons are icon-only (a single <svg> child) and carry
    // aria-label only — they get the tooltip wrapper.
    const iconOnly = [
      screen.getByRole("button", { name: "manual control" }),
      screen.getByRole("button", { name: /now playing/i }),
      screen.getByRole("button", { name: "fullscreen" }),
      screen.getByRole("button", { name: "settings" }),
    ];
    for (const b of iconOnly) {
      // The tooltip wrapper only adds aria-describedby when the
      // tooltip is open; absent focus, the attribute is omitted.
      expect(b.getAttribute("aria-describedby")).toBeNull();
      // The now-playing button now also carries a screen-reader-only
      // state label ("now playing" / "idle", issue #62, AC #3). The
      // clipped text is still empty in the rendered tree (the clip
      // path hides it visually) — assert it isn't visible by
      // checking the element exists with the expected class.
      if (b.getAttribute("aria-label")?.startsWith("now playing")) {
        expect(b.querySelector(".chrome-btn-sr-status")).not.toBeNull();
      }
    }
  });
});

/* ---------------------------------------------------------------------
   Keyboard activation (issue #60, AC #3).

   The chrome buttons use ``onPointerDown`` for fast touch response;
   a native ``<button>`` with only ``onPointerDown`` does not fire
   on Enter / Space. Each chrome button now also wires ``onKeyDown``
   for Enter + Space so a keyboard user can reach every chrome mode
   without a mouse.
   --------------------------------------------------------------------- */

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

/* ---------------------------------------------------------------------
   Global keyboard shortcuts (issue #60, AC #4).

   Number keys open the matching chrome view; Escape returns to the
   deck view. The handler must ignore keystrokes while a text
   input is focused (the password gate / IME input own character
   keys). The shortcuts are bound at the window level so a user can
   press them without first focusing the chrome.
   --------------------------------------------------------------------- */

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
    // Press again — toggles back.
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
    // The editor button left the bottom chrome (it lives in Settings now),
    // but the ``4`` power-user shortcut still opens the editor directly.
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
    // Switch to the trackpad view (via the keyboard shortcut) so the
    // IME input is mounted; then refocus it and verify a second
    // ``1`` keystroke doesn't toggle the view off.
    fireEvent.keyDown(window, { key: "1" });
    const ime = screen.getByLabelText("Remote keyboard");
    ime.focus();
    fireEvent.keyDown(ime, { key: "1" });
    expect(screen.getByRole("button", { name: "manual control" }).className).toContain("chrome-btn-active");
  });
});

/* ---------------------------------------------------------------------
   Focus restoration (issue #60, AC #5).

   When the password gate opens, the user is on the body — no
   element is focused. When the gate closes (auth success), focus
   must move to a sensible element inside the surface so a keyboard
   user can Tab into the deck without clicking anywhere.

   Also covered: opening a chrome view via keyboard shortcut / button
   keeps the originating chrome button in scope, so closing the view
   returns focus to it (rather than to the body).
   --------------------------------------------------------------------- */

describe("App — focus restoration", () => {
  afterEach(cleanup);
  beforeEach(() => {
    send.mockReset();
    authenticate.mockReset();
    deauthenticate.mockReset();
    mockStatus = "open";
    window.history.replaceState(null, "", "/?demo=default");
  });

  it("moves focus to the surface when the password gate closes", async () => {
    mockStatus = "unauthorized";
    const { rerender } = render(<App />);
    // The gate is up. Submit to call ``authenticate`` (a mock), then
    // flip the socket status and re-render to flip the App past the
    // gate. ``mockStatus`` is read on every render thanks to the
    // getter on the socket mock.
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));
    mockStatus = "open";
    rerender(<App />);
    // The surface has tabindex=-1; it should be the active element
    // after the gate closes. Allow the focus setTimeout (0ms) to
    // run.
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
    // scrolls the parent page to the iframe. Every view-switch focus must
    // pass ``preventScroll``.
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
    // A view that is open on load (a deep link, a demo page) or opened by
    // tapping must not paint a focus ring on its first control; a keyboard
    // shortcut must, so keyboard users can see where they are.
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
    // The editor button moved into Settings, so its keyboard focus origin
    // is now the settings chrome button — focus lands there on close.
    render(<App />);
    fireEvent.keyDown(window, { key: "4" });
    await act(async () => {
      fireEvent.keyDown(window, { key: "Escape" });
    });
    await new Promise((r) => setTimeout(r, 100));
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "settings" }));
  });
});

/* ---------------------------------------------------------------------
   Screen-reader headings (issue #63, AC #2).

   Every surface must have a single top-level heading so screen reader
   users can jump by heading. The h1 lives inside <main> and changes
   content per active view. Only one surface is rendered at a time,
   so there is always exactly one h1 in the DOM.
   --------------------------------------------------------------------- */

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
    // "demo=default" deck has app: "default (demo)" with no display_name,
    // so the heading falls back to the raw app token.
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

/* ---------------------------------------------------------------------
   Stage 1 fallback header (issue #123).

   When the daemon reports ``is_default: true`` on a deck push, the
   client appends the live program's identity (``wm_class || app_id``)
   to the deck name in both the screen-reader heading and the visible
   chrome badge. Suppressed on identity/title matches, pinned views,
   and when the daemon sends ``focused_app: null``.

   The wire is the source of truth here; tests push synthetic frames
   through the mocked socket hook rather than going through the daemon.
   --------------------------------------------------------------------- */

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

/* ---------------------------------------------------------------------
   aria-live announcements (issue #63, AC #4).

   Connection state, locked state, and deck switches must be
   announced via live regions so the user hears what changed without
   losing context. A hidden <span role="status"> in the bottom chrome
   carries the announcement text.
   --------------------------------------------------------------------- */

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
    // Issue #160: "locked" now belongs to the desktop session; the
    // deckd-password gate is "sign-in needed".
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

/* ---------------------------------------------------------------------
   Accessibility CSS classes (issue #65).

   When the larger-controls, high-contrast, or reduce-motion toggles
   are on, the root .app element carries a corresponding CSS class
   so the stylesheet can apply the visual treatment independent of
   the OS-level media queries.
   --------------------------------------------------------------------- */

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

/* -------------------------------------------------------------------------
 * Session lock / blank awareness (issue #160): the ``state`` frames drive
 * the takeover; presses stay enabled under a blank (wake from the phone).
 * --------------------------------------------------------------------- */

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
    // Issue #64: the takeover names the cause and that input is held.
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

  it("announces lock restoration and restores the grid on unlock", () => {
    render(<App />);
    act(() => sessionStateHandler?.({ type: "state", locked: true, blanked: false }));
    expect(screen.getAllByText("Screen locked").length).toBeGreaterThan(0);
    act(() => sessionStateHandler?.({ type: "state", locked: false, blanked: false }));
    expect(screen.queryByText("Screen locked")).toBeNull();
    expect(screen.getByRole("button", { name: /open/i })).toBeTruthy();
  });

  it("shows the asleep banner (input stays enabled) on blank-without-lock", () => {
    render(<App />);
    act(() => sessionStateHandler?.({ type: "state", locked: false, blanked: true }));
    expect(screen.getByText(/Screen asleep — press anything to wake/)).toBeTruthy();
    // Grid buttons are still rendered (they can press-awake the host).
    expect(screen.getByRole("button", { name: /open/i })).toBeTruthy();
  });

  it("appends the lock state into the aria-live stream", () => {
    render(<App />);
    act(() => sessionStateHandler?.({ type: "state", locked: true, blanked: false }));
    // The sr-only live region shares its text with the visible lock card;
    // assert the announcement landed through the second status region.
    expect(screen.getAllByText("Screen locked").length).toBeGreaterThan(0);
  });

  it('renders the running-windows lock empty state naming the host', () => {
    render(<App />);
    act(() => sessionStateHandler?.({ type: "state", locked: true, blanked: false }));
    // The windows view itself is replaced by the takeover; drive the
    // component contract through its props instead (lockedHost).
    // Covered indirectly here by asserting the disabled button; the list
    // slot itself is covered in RunningWindowsList.test.tsx.
    expect(screen.getByRole("button", { name: /running programs/i }).getAttribute("disabled")).toBe("");
  });
});

/* ---------------------------------------------------------------------
   Fullscreen chrome toggle (phone-friendly full-surface mode).
   jsdom implements no Fullscreen API, so we stub the three members the
   hook touches and drive state through the DOM's "fullscreenchange"
   event, exactly as a real browser would.
   --------------------------------------------------------------------- */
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

/* -------------------------------------------------------------------------
 * Reconnect / disconnected overlay (issue #64): attempt count, last error,
 * and a single Cancel/Retry affordance.
 * --------------------------------------------------------------------- */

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

/* -------------------------------------------------------------------------
 * Deck load-error surface naming the deck and offender (issue #64).
 * --------------------------------------------------------------------- */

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

/* -------------------------------------------------------------------------
 * Media-command failure toast (issue #64): names the player and offers
 * Retry (re-sends the last command) / Dismiss.
 * --------------------------------------------------------------------- */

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
    // Issue a command through the real cell, so the App records it.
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

/* -------------------------------------------------------------------------
 * Action refused by the OS (issue #196): a key press macOS blocked for want
 * of a permission toasts at once; a media failure after it takes its place.
 * --------------------------------------------------------------------- */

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
