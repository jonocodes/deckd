import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Lock as LockIcon, Moon as MoonIcon, Settings as SettingsIcon, Globe as GlobeIcon, Maximize as MaximizeIcon, Minimize as MinimizeIcon } from "lucide-react";
import { LayoutGrid as LayoutGridIcon, Music as MusicIcon, PointerIcon } from "lucide-react";
import { useDeckdSocket } from "./socket";
import { ButtonGrid } from "./ButtonGrid";
import { JogStrip } from "./JogStrip";
import { ManualControl } from "./ManualControl";
import { NowPlayingCell, type NowPlayingCommand } from "./NowPlayingCell";
import { RunningWindowsList } from "./RunningWindowsList";
import { Tooltip } from "./Tooltip";
import { PasswordGate } from "./PasswordGate";
import { Settings } from "./Settings";
import { useMeterStore } from "./meter-store";
import { facesForDeck, facesFromMessage } from "./widget-state";
import type { WidgetFaces } from "./widget-state";
import { useMediaStore } from "./media-store";
import {
  clampCellSize,
  useCellBand,
  useOverflowPreference,
  useBottomScale,
  useContentScale,
  useJogWidth,
  useLabelScale,
  useLargerControls,
  useHighContrast,
  useReduceMotion,
  useShowKeyHints,
  useScrollSettings,
  useTrackpadSettings,
  useWakeLockSetting,
} from "./settings-store";
import type { CSSProperties } from "react";
import { useWakeLock } from "./wake-lock";
import { useFullscreen } from "./fullscreen";
import { getDemoDeck, getDemoView, getDemoMediaStates, getDemoWidgetState, MEDIA_DEMO_STATES, METER_DEMO_SEEDS, EDITOR_DEMO_DECKS } from "./demo";
import { usePlaygroundDaemon } from "./playground/usePlaygroundDaemon";
import { Icon } from "./Icon";
import type { JogHandle } from "./JogStrip";
import type {
  Icon as IconRef,
  ServerChromeMedia,
  ServerDeck,
  HealthIssue,
  ServerHealth,
  ServerMediaError,
  ServerActionError,
  ServerRunningWindows,
  ServerState,
  WindowListEntry,
} from "./protocol";
import { EDITOR_VIEW_ID, MPRIS_VIEW_ID, WINDOWS_VIEW_ID } from "./protocol";
import { isTypingTarget, onActivate } from "./a11y";
import { Editor } from "./Editor";
import { ReflowHelp } from "./ReflowHelp";
import { ConfirmModal } from "./ConfirmModal";
import { ConnectionOverlay } from "./ConnectionOverlay";
import { MediaErrorToast } from "./MediaErrorToast";
import { ActionErrorToast } from "./ActionErrorToast";
import { HealthBanner } from "./HealthBanner";
import type { Widget, ConfirmRequestMessage, MediaCommandMessage, ServerWidgetState } from "./protocol";
import { wireWindowsToServer } from "./protocol";
import { pathForView, viewFromPath, type View } from "./view-routing";

type SocketStatus = "connecting" | "open" | "closed" | "unauthorized";

/** Sentinel ids for the always-on chrome widgets. The daemon's pad / jog
 * paths ignore ids for emission (they're just book-keeping keys), so these
 * never collide with real deck widgets. */
const CHROME_JOG_ID = "__chrome__";
const TRACKPAD_ID = "__trackpad__";

const CHROME_JOG_HANDLE: JogHandle = { id: CHROME_JOG_ID };

const STATUS_LABEL: Record<SocketStatus, string> = {
  open: "live",
  connecting: "reconnecting",
  closed: "disconnected",
  // Issue #160 naming collision fix: "locked" now belongs to the
  // *desktop session* state ("Screen locked"). The deckd-password gate
  // is "sign-in needed".
  unauthorized: "sign-in needed",
};

/** The host the socket is driving. Matters under lock (issue #160) when
 *  one phone drives two machines: the takeover names which screen needs
 *  unlocking. The page host is the daemon (served directly or proxied). */
const HOSTNAME = (() => {
  try {
    return window.location.hostname || "your computer";
  } catch {
    return "your computer";
  }
})();

export function App() {
  // Demo mode (``?demo=<name>``): render a fixture deck with the socket
  // disabled, so the client can be viewed without a daemon. Null in normal
  // daemon-backed operation.
  const demoDeck = getDemoDeck();
  // Playground spike (#149): ``?playground`` swaps the WebSocket for an
  // in-browser MockDaemon (virtual apps ticking on a clock), so a visitor
  // experiences the press→feedback loop with no backend at all.
  const isPlayground = useMemo(
    () => typeof window !== "undefined" && new URLSearchParams(window.location.search).has("playground"),
    [],
  );
  const [deck, setDeck] = useState<ServerDeck | null>(demoDeck);
  // A view demo (``?demo=settings`` / ``?demo=trackpad``) opens straight into
  // that chrome view; otherwise start on the deck grid.
  const [view, setView] = useState<View>(() => {
    const demoView = getDemoView();
    return demoView === "deck" ? viewFromPath(window.location.pathname) : demoView;
  });
  // The path the current view was routed from. A popstate that lands on the
  // same path is a sub-view's own history entry (the now-playing expanded
  // player, #227) — not a view change — so it must not re-route. That matters
  // in ``?demo=`` mode, where the URL stays "/" while the view is a chrome
  // view: reading that "/" as "deck" would kick the user out of the view.
  const routedPathRef = useRef(window.location.pathname);
  const navigate = useCallback((nextView: View) => {
    setView(nextView);
    const path = pathForView(nextView);
    if (window.location.pathname !== path) {
      window.history.pushState(null, "", `${path}${window.location.search}`);
    }
    routedPathRef.current = window.location.pathname;
  }, []);

  useEffect(() => {
    const onPopState = () => {
      const path = window.location.pathname;
      if (path === routedPathRef.current) return;
      routedPathRef.current = path;
      setView(viewFromPath(path));
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);
  const onDeck = useCallback((m: ServerDeck) => setDeck(m), []);
  // App-mirrored button faces (ADR-0015). Keyed by deck so a late frame for
  // the deck we just left never restyles the new one.
  // A demo starts from its seeded faces (the GIMP tool in use), since there's
  // no daemon to send them.
  const [widgetFaces, setWidgetFaces] = useState<WidgetFaces | null>(() => {
    const seeded = getDemoWidgetState();
    return seeded ? facesFromMessage(seeded) : null;
  });
  const onWidgetState = useCallback((m: ServerWidgetState) => setWidgetFaces(facesFromMessage(m)), []);
  // Track every sensor source the active deck references (from ``meter``
  // widgets and each ``stats`` widget's metrics) so the meter store can drop
  // readings that are no longer on screen — without this, a source would
  // keep its last reading in memory forever, and a deck switch that hides
  // meters would still remember them across reloads.
  const activeMeterSources = useMemo(() => {
    const sources = new Set<string>();
    if (deck) {
      // ``widgets`` arrives over the wire as an opaque blob; cast at
      // the boundary to the schema-layer Widget type (#76 — the wire
      // protocol relays widgets opaquely).
      for (const w of deck.widgets as unknown as Widget[]) {
        if (w.kind === "meter" && w.source) sources.add(w.source);
        if (w.kind === "stats" && w.metrics) {
          for (const m of w.metrics) if (m.source) sources.add(m.source);
        }
      }
    }
    return sources;
  }, [deck]);
  const meter = useMeterStore(activeMeterSources);
  const activeMediaIds = useMemo(() => new Set((deck?.widgets ?? []).filter((w) => w.kind === "media").map((w) => w.id)), [deck]);
  // Now-playing rows arrive with ids of the form ``mpris.<suffix>`` —
  // the daemon enumerates them at runtime, so the client can't list
  // them up front. The media store accepts a set of prefixes alongside
  // the exact-id set; adding the bus-prefix here keeps the rows
  // visible to the cell without leaking the VLC media widget's id
  // into the now-playing surface.
  const activeMediaPrefixes = useMemo(
    () => new Set((deck?.widgets ?? []).filter((w) => w.kind === "nowplaying").map(() => "mpris.")),
    [deck],
  );
  // The single nowplaying widget in the active deck is the
  // configuration source for the chrome view; the chrome view has
  // nowhere else to learn about ``empty_state``. Hoist the lookup out
  // of the render path so the JSX stays declarative.
  const nowPlayingWidget = useMemo(
    () =>
      (deck?.widgets as unknown as Widget[] | undefined ?? []).find(
        (w) => w.kind === "nowplaying",
      ) ?? null,
    [deck],
  );
  const media = useMediaStore(activeMediaIds, activeMediaPrefixes);
  // Pull out the store's ``onUpdate`` (a stable useCallback) and feed
  // widget_update frames straight to it. Depending on the whole ``meter``
  // object instead would be a bug: it gets a fresh identity on every render
  // (and on every 1Hz readings push), so any effect keyed on it — notably the
  // socket effect below — would re-fire and tear down + reconnect the
  // WebSocket in a tight loop. The connection would never stay open long
  // enough to authenticate, so the password gate would never show.
  const pushReading = meter.onUpdate;
  const onWidgetUpdate = pushReading;
  const onMediaState = media.onUpdate;
  // Chrome media icon passive playback indicator (issue #47). The
  // daemon pushes a ``chrome_media`` frame on event-type transitions
  // (NameOwnerChanged registration transitions and PlaybackStatus
  // boundary crossings) plus a snapshot on connect; we mirror the
  // latest snapshot in state and apply a ``chrome-btn-playing``
  // class on the media icon when ``playing`` flips true. The default
  // outlined state holds until the first frame arrives — matches the
  // daemon's "no players" default on a fresh session.
  const [chromeMedia, setChromeMedia] = useState<ServerChromeMedia | null>(null);
  const onChromeMedia = useCallback((m: ServerChromeMedia) => setChromeMedia(m), []);
  // Structural, not transient: the host can't run MPRIS at all (macOS
  // has no session bus). Only an explicit ``false`` counts — no frame
  // yet, or a daemon predating the field, both read as supported and
  // keep the existing "no players detected" behaviour.
  const mediaUnsupported = chromeMedia?.supported === false;
  // Stage 2 running-windows list (issues #120 / #126). The daemon
  // pushes ``running_windows`` frames globally — every connected
  // session holds a fresh snapshot regardless of which view it has
  // pinned, so a view switch is instant. ``undefined`` until the
  // first frame lands; the chrome view shows the "unsupported on this
  // platform" empty state in the meantime (issue #120 decision 8).
  const [runningWindows, setRunningWindows] = useState<WindowListEntry[] | undefined>(undefined);
  const onRunningWindows = useCallback((m: ServerRunningWindows) => setRunningWindows(m.windows), []);
  // Two-state session screen awareness (issue #160). ``null`` until the
  // first ``state`` frame arrives — both halves read false, which is
  // exactly what a daemon without lock detection ever pushes. ``locked``
  // drives the lock takeover + daemon-side gated refusals; ``blanked``
  // (without lock) drives only the soft "asleep" banner and keeps
  // presses enabled so the first tap wakes the machine.
  const [sessionState, setSessionState] = useState<ServerState | null>(null);
  const onSessionState = useCallback((m: ServerState) => setSessionState(m), []);
  // Media-command failure feedback (issue #64). The daemon answers a
  // failed media command with a ``media_error`` frame naming the player;
  // we hold the most recent one and render a toast. The *command* itself
  // isn't echoed back, so the client remembers the last command it sent
  // per id (``lastMediaCommandRef``) to make Retry possible.
  const [mediaError, setMediaError] = useState<ServerMediaError | null>(null);
  const lastMediaCommandRef = useRef<
    Record<string, { command: MediaCommandMessage["command"]; value?: number }>
  >({});
  // Action refused by the OS (issue #196): a key press macOS blocked for
  // want of Accessibility / Automation. Both toasts sit in the same spot,
  // so the newer failure replaces the older one, whichever kind it is.
  const [actionError, setActionError] = useState<ServerActionError | null>(null);
  const onMediaError = useCallback((m: ServerMediaError) => {
    setActionError(null);
    setMediaError(m);
  }, []);
  const onActionError = useCallback((m: ServerActionError) => {
    setMediaError(null);
    setActionError(m);
  }, []);
  // Daemon health issues (issue #195): missing OS permissions that make
  // input fail silently. The daemon pushes the full list on change, so
  // the latest frame is the whole truth; empty means healthy.
  const [healthIssues, setHealthIssues] = useState<HealthIssue[]>([]);
  const onHealth = useCallback((m: ServerHealth) => setHealthIssues(m.issues), []);
  // Dismissed issue ids, for the page session. Held here rather than in the
  // banner so a lock takeover (which unmounts it) doesn't bring them back.
  const [dismissedHealth, setDismissedHealth] = useState<ReadonlySet<string>>(() => new Set());
  const dismissHealth = useCallback(
    (id: string) => setDismissedHealth((prev) => new Set(prev).add(id)),
    [],
  );
  // Demo mode has no socket, so seed the media store once on mount with the
  // fixture readings — otherwise a media widget renders as "unavailable".
  const isDemo = demoDeck !== null;
  useEffect(() => {
    if (!isDemo) return;
    for (const state of MEDIA_DEMO_STATES) onMediaState(state);
    // The mpris demo seeds the same MPRIS rows the daemon would
    // push; the now-playing cell filters to ``mpris.*`` ids so the VLC
    // fixture doesn't leak into the now-playing surface.
    for (const state of getDemoMediaStates()) onMediaState(state);
    // Sensor readings too, so meter / stats cells aren't blank ("—").
    for (const [source, seed] of Object.entries(METER_DEMO_SEEDS)) {
      onWidgetUpdate({ type: "widget_update", id: source, source, value: seed.value, unit: seed.unit });
    }
  }, [isDemo, onMediaState, onWidgetUpdate]);
  // Confirmation handshake state (issues #69 / #107). The daemon
  // sends ``confirm_request`` instead of running a ``confirm: true``
  // action; this state holds the pending prompt and drives a modal
  // that names the widget, with Enter=Confirm / Esc=Cancel (Variant
  // A). The ~30 s auto-dismiss lives on ``ConfirmModal`` itself —
  // it matches the daemon's backstop so a visible prompt is always
  // a live one.
  const [pendingConfirm, setPendingConfirm] = useState<
    { confirmId: string; widgetId: string } | null
  >(null);
  const onConfirmRequest = useCallback(
    (m: ConfirmRequestMessage) =>
      setPendingConfirm({ confirmId: m.confirm_id, widgetId: m.widget_id }),
    [],
  );
  // Both hooks are called unconditionally (rules of hooks); only the enabled
  // one connects. The real socket steps aside for demo fixtures and for the
  // playground; the MockDaemon runs only under ``?playground``.
  const realSocket = useDeckdSocket(
    onDeck,
    onWidgetUpdate,
    onMediaState,
    onChromeMedia,
    onConfirmRequest,
    onRunningWindows,
    onSessionState,
    onMediaError,
    onHealth,
    onActionError,
    { enabled: !demoDeck && !isPlayground, onWidgetState },
  );
  const playgroundSocket = usePlaygroundDaemon(
    onDeck,
    onWidgetUpdate,
    onMediaState,
    onChromeMedia,
    onConfirmRequest,
    onRunningWindows,
    { enabled: isPlayground },
  );
  const {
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
  } = isPlayground ? playgroundSocket : realSocket;
  // Derived two-state (issue #160). ``locked`` requires credentials —
  // full takeover of focus-targeting surfaces. ``blanked`` without
  // ``locked`` is the soft "asleep, press anything to wake" state.
  const screenLocked = sessionState?.locked ?? false;
  const screenBlanked = !screenLocked && (sessionState?.blanked ?? false);
  // Look the pressed widget up in the active deck so the modal
  // can show its label / icon (the daemon doesn't send command text
  // on the wire). If the deck has rotated away between the press
  // and the modal showing, fall back to a synthetic widget with
  // just the id so the prompt still names something concrete.
  const pendingWidget: Widget | null = pendingConfirm
    ? (deck?.widgets as unknown as Widget[] | undefined)?.find(
        (w) => w.id === pendingConfirm.widgetId,
      ) ?? {
        id: pendingConfirm.widgetId,
        kind: "button",
        confirm: true,
      }
    : null;
  const onConfirmResponse = useCallback(
    (confirmId: string, decision: "confirm" | "cancel") => {
      send({ type: "confirm_response", confirm_id: confirmId, decision });
      // The modal closes on its own dispatch; the next server-side
      // ``confirm_request`` (or the timer firing) sets a fresh entry.
      setPendingConfirm(null);
    },
    [send, setPendingConfirm],
  );
  const onConfirm = useCallback(
    (confirmId: string) => onConfirmResponse(confirmId, "confirm"),
    [onConfirmResponse],
  );
  const onCancel = useCallback(
    (confirmId: string) => onConfirmResponse(confirmId, "cancel"),
    [onConfirmResponse],
  );
  // Track whether we've already handed the socket a password this session, so
  const [attemptedAuth, setAttemptedAuth] = useState(false);
  const scroll = useScrollSettings();
  const trackpad = useTrackpadSettings();
  const wakeLock = useWakeLockSetting();
  const contentScale = useContentScale();
  const cellBand = useCellBand();
  const overflowPref = useOverflowPreference();
  // In demo mode, allow the gallery (or any URL-driven caller) to override the
  // band via query param so each frame can be tuned independently.
  const effectiveBand = useMemo(() => {
    if (!isDemo) return cellBand;
    const p = new URLSearchParams(window.location.search);
    const urlMin = p.get("minCell");
    const urlMax = p.get("maxCell");
    if (urlMin === null && urlMax === null) return cellBand;
    return {
      ...cellBand,
      minCell: urlMin === null ? cellBand.minCell : clampCellSize(Number(urlMin)),
      maxCell: urlMax === null ? cellBand.maxCell : clampCellSize(Number(urlMax)),
    };
  }, [isDemo, cellBand]);
  const jogWidth = useJogWidth();
  const bottomScale = useBottomScale();
  const labelScale = useLabelScale();
  const largerControls = useLargerControls();
  const highContrast = useHighContrast();
  const reduceMotion = useReduceMotion();
  const showKeyHints = useShowKeyHints();
  // Hold the wake lock while the user wants it AND the socket is live;
  // a stale surface with no daemon behind it has no reason to keep the
  // screen on. Visibility is handled inside the hook.
  useWakeLock(wakeLock.enabled && status === "open");

  // Fullscreen toggle (hides browser chrome on phone/desktop). The
  // ``fullscreenchange`` sync inside the hook keeps the icon honest when
  // the browser exits fullscreen on its own (back gesture, Esc).
  const [isFullscreen, toggleFullscreen] = useFullscreen();

  const press = (id: string) => send({ type: "press", id });
  const jog = (id: string, delta: number) => send({ type: "jog", id, delta });
  const jogEnd = (id: string, velocity: number) => send({ type: "jog_end", id, velocity });
  const pad = (dx: number, dy: number) => send({ type: "pad", id: TRACKPAD_ID, dx, dy });
  const padTap = (fingers: number) => send({ type: "pad_tap", id: TRACKPAD_ID, fingers });
  const padDrag = (state: "start" | "end") => send({ type: "pad_drag", id: TRACKPAD_ID, state });
  const typeText = (text: string) => send({ type: "type", text });
  const keyCombo = (combo: string) => send({ type: "key", combo });
  const mediaCommand = (id: string, command: "volume" | "seek" | "rate", value: number) => {
    lastMediaCommandRef.current[id] = { command, value };
    send({ type: "media_command", id, command, value });
  };
  // Now-playing per-row transport (issue #54): the cell sends
  // value-less commands — ``play-pause`` / ``next`` / ``previous`` and
  // the ±10 s ``seek-back`` / ``seek-forward`` — keyed by the row's ``mpris.<suffix>`` id. The server routes the
  // ``mpris.`` prefix to the MPRIS backend and the rest of the
  // ``media_command`` family keeps going to the VLC path. This
  // callback is the only thing the cell needs to know about the
  // wire surface. The expanded player's value-bearing controls (the
  // scrubber's absolute ``seek``, #228, and the speed chips' ``rate``,
  // #230) reuse ``mediaCommand`` above — the same ``media_command`` +
  // ``value`` the VLC widget sends.
  const nowPlayingCommand = (id: string, command: NowPlayingCommand) => {
    lastMediaCommandRef.current[id] = { command };
    send({ type: "media_command", id, command });
  };
  // Retry re-sends the last command issued for the failed id (issue #64).
  // The toast is cleared first so the retry is visibly a fresh attempt; a
  // second failure re-opens it with the daemon's latest message.
  const retryMedia = useCallback(() => {
    const failed = mediaError;
    setMediaError(null);
    if (!failed) return;
    const last = lastMediaCommandRef.current[failed.id];
    if (!last) return;
    send(
      last.value === undefined
        ? { type: "media_command", id: failed.id, command: last.command }
        : { type: "media_command", id: failed.id, command: last.command, value: last.value },
    );
  }, [mediaError, send]);
  // Chrome view toggle (issue #51): the media icon mirrors the existing
  // trackpad / settings buttons. When opened it sends ``select_view``
  // so the daemon pushes the mpris deck; when closed it sends
  // ``clear_view`` so the daemon reverts to the focused-app deck.
  // The icon does not auto-close when the user picks another chrome view
  // (settings, trackpad) — that's intentional, mirroring how the
  // existing buttons don't reset each other, and keeps the daemon-side
  // view pinned across a brief settings detour.
  const toggleNowPlaying = useCallback(() => {
    if (view === "nowplaying") {
      navigate("deck");
      send({ type: "clear_view" });
    } else {
      navigate("nowplaying");
      send({ type: "select_view", view: MPRIS_VIEW_ID });
    }
  }, [navigate, view, send]);
  // Editor view toggle (issue #100): the edit button in the bottom chrome
  // sends ``select_view: "editor"`` so the daemon pushes the editor deck;
  // on close it sends ``clear_view`` to revert to the focused-app deck.
  const toggleEditor = useCallback(() => {
    if (view === "editor") {
      navigate("deck");
      send({ type: "clear_view" });
    } else {
      navigate("editor");
      send({ type: "select_view", view: EDITOR_VIEW_ID });
    }
  }, [navigate, view, send]);
  // Running-windows view toggle (issues #120 / #126): the deck-grid
  // button in the bottom chrome sends ``select_view: "windows"`` so the
  // daemon pushes the running-windows deck; on close it sends
  // ``clear_view`` to revert to the focused-app deck. Same handshake
  // as the now-playing and editor — chrome-view carve-out per ADR-0008.
  const toggleWindows = useCallback(() => {
    if (view === "windows") {
      navigate("deck");
      send({ type: "clear_view" });
    } else {
      navigate("windows");
      send({ type: "select_view", view: WINDOWS_VIEW_ID });
    }
  }, [navigate, view, send]);
  // Trackpad / settings openers: kept named so the keyboard-shortcut
  // effect below can call them without duplicating the toggle logic.
  const openTrackpad = useCallback(
    () => navigate(view === "trackpad" ? "deck" : "trackpad"),
    [navigate, view],
  );
  const openSettings = useCallback(
    () => navigate(view === "settings" ? "deck" : "settings"),
    [navigate, view],
  );

  // Focus restoration (issue #60, AC #5). When the user opens a
  // chrome view via the keyboard, focus jumps to the first interactive
  // element inside the new view (the IME-toggle button in trackpad,
  // the first slider in settings, etc.). On close, focus returns to
  // the chrome button that opened the view — so a keyboard user can
  // Tab back into the bottom chrome without losing their place.
  const lastChromeFocus = useRef<HTMLElement | null>(null);
  const surfaceRef = useRef<HTMLDivElement | null>(null);
  // Refs to the chrome buttons themselves, so focus restoration knows
  // where to land when a view closes.
  const trackpadBtnRef = useRef<HTMLButtonElement | null>(null);
  const fullscreenBtnRef = useRef<HTMLButtonElement | null>(null);
  const settingsBtnRef = useRef<HTMLButtonElement | null>(null);
  const mediaBtnRef = useRef<HTMLButtonElement | null>(null);
  const windowsBtnRef = useRef<HTMLButtonElement | null>(null);
  // Remember the chrome button that opened the current view so a
  // window-level Escape (where ``e.target`` is the body, not a
  // button) can still hand focus back to the right place.
  const viewOriginRef = useRef<HTMLElement | null>(null);
  // Whether the last input was a key (vs. a tap / click, or nothing yet).
  // Programmatic focus only shows a ring when it was: a view open on load or
  // opened by touch shouldn't paint one on its first control.
  const keyboardInputRef = useRef(false);
  useEffect(() => {
    const onKey = () => (keyboardInputRef.current = true);
    const onPointer = () => (keyboardInputRef.current = false);
    window.addEventListener("keydown", onKey, true);
    window.addEventListener("pointerdown", onPointer, true);
    return () => {
      window.removeEventListener("keydown", onKey, true);
      window.removeEventListener("pointerdown", onPointer, true);
    };
  }, []);
  // ``preventScroll``: an embedded client (the homepage) must not scroll its
  // host page. ``focusVisible`` isn't in TS's DOM lib yet; browsers that
  // don't know it ignore it.
  const moveFocus = (el: HTMLElement | null | undefined) =>
    el?.focus({ preventScroll: true, focusVisible: keyboardInputRef.current } as FocusOptions);

  useEffect(() => {
    if (view === "deck") {
      // Returning to the deck view: hand focus back to whichever
      // chrome button opened the overlay (or the app badge if no
      // overlay is in play). Prefer the view-origin button so a
      // window-level Escape still finds its target; fall back to
      // the lastChromeFocus capture for the pointer path.
      const target = viewOriginRef.current ?? lastChromeFocus.current;
      viewOriginRef.current = null;
      lastChromeFocus.current = null;
      // Defer so the deck area is rendered before we hand focus
      // back — otherwise focus lands on a button that isn't in the
      // DOM yet on the very first paint after a view switch.
      const id = window.setTimeout(() => {
        moveFocus(target);
      }, 0);
      return () => window.clearTimeout(id);
    }
    // Switching into a chrome view: snap focus to the view's primary control
    // (marked ``data-autofocus``, e.g. play/pause), else the first focusable
    // child of the surface (slider, trackpad, etc.).
    const id = window.setTimeout(() => {
      const surface = surfaceRef.current;
      if (!surface) return;
      const focusable = surface.querySelector<HTMLElement>("[data-autofocus]:not([disabled])") ?? surface.querySelector<HTMLElement>(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      );
      moveFocus(focusable);
    }, 0);
    return () => window.clearTimeout(id);
  }, [view]);

  // Focus restoration when the password gate closes (issue #60,
  // AC #5). The gate is its own component and grabs focus via
  // ``autoFocus``; on a successful submit it unmounts and focus
  // drops to the body. Move focus to the surface so a keyboard
  // user can Tab into the deck without first clicking anywhere.
  // Only fires on the unauthorized → other transition, not on
  // every status update.
  const wasUnauthorized = useRef(status === "unauthorized");
  useEffect(() => {
    const isUnauthorized = status === "unauthorized";
    if (wasUnauthorized.current && !isUnauthorized) {
      const id = window.setTimeout(() => {
        surfaceRef.current?.focus();
      }, 0);
      wasUnauthorized.current = false;
      return () => window.clearTimeout(id);
    }
    wasUnauthorized.current = isUnauthorized;
  }, [status]);

  // Global keyboard shortcuts (issue #60, AC #4). Number keys open
  // the matching chrome view; Escape returns to the deck. The
  // handler ignores keystrokes while focus is inside a text input —
  // the password gate and the trackpad IME both rely on the
  // character keys landing in their target, so the shortcut layer
  // has to yield when one of them is focused.
  useEffect(() => {
    if (status === "unauthorized") return;
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (target && isTypingTarget(target)) return;
      if (e.key === "Escape" && view !== "deck") {
        e.preventDefault();
        navigate("deck");
        if (view === "nowplaying" || view === "editor" || view === "windows") send({ type: "clear_view" });
        return;
      }
      if (e.altKey || e.ctrlKey || e.metaKey) return;
      // Issue #160: while locked, the surfaces these two shortcuts
      // open (trackpad manual injection, running-windows raise) are
      // gated — don't invite the user into a dead view.
      if (screenLocked && (e.key === "1" || e.key === "5")) return;
      if (e.key === "1") {
        e.preventDefault();
        viewOriginRef.current = trackpadBtnRef.current;
        lastChromeFocus.current = trackpadBtnRef.current;
        openTrackpad();
      } else if (e.key === "2") {
        e.preventDefault();
        viewOriginRef.current = mediaBtnRef.current;
        lastChromeFocus.current = mediaBtnRef.current;
        toggleNowPlaying();
      } else if (e.key === "3") {
        e.preventDefault();
        viewOriginRef.current = settingsBtnRef.current;
        lastChromeFocus.current = settingsBtnRef.current;
        openSettings();
      } else if (e.key === "4") {
        e.preventDefault();
        // The editor button now lives inside Settings (not the bottom
        // chrome), so its focus origin is the settings button — that's
        // where focus returns when the editor closes via the keyboard.
        viewOriginRef.current = settingsBtnRef.current;
        lastChromeFocus.current = settingsBtnRef.current;
        toggleEditor();
      } else if (e.key === "5") {
        e.preventDefault();
        viewOriginRef.current = windowsBtnRef.current;
        lastChromeFocus.current = windowsBtnRef.current;
        toggleWindows();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [navigate, view, openTrackpad, openSettings, toggleNowPlaying, toggleEditor, toggleWindows, send, status, screenLocked]);

  const jogstripEnabled = deck?.jogstrip_enabled ?? true;
  const statusLabel = STATUS_LABEL[status];

  // Bottom-chrome button visibility (declutter, portrait phones). The
  // manual-control, now-playing and running-programs buttons all act on a
  // live daemon connection — with no ``open`` socket there's nothing to
  // drive, so they're hidden until the connection is back. ``unauthorized``
  // never reaches here (PasswordGate takes the whole screen above), so the
  // only non-connected states are ``connecting`` / ``closed``.
  const connected = status === "open";
  // Now-playing button appears only when a media *session* actually exists.
  // Gate on ``available`` (a player is present, even if paused) rather than
  // ``playing`` so the button doesn't flicker away every time media pauses —
  // a paused player is still worth opening to resume. ``null`` (no frame yet
  // / a daemon predating the field) reads as present, preserving the old
  // always-visible behaviour; only an explicit ``available: false`` — no
  // player, or a host without media support — hides it.
  const showMediaButton = connected && chromeMedia?.available !== false;

  // Stage 1 fallback header (issue #123): when the daemon reports this
  // push is a genuine focus-driven default fallback (``is_default``),
  // append the live program identity (``wm_class || app_id``) to the
  // deck name so users see ``Home (xterm)`` instead of bare ``Home``.
  // The daemon suppresses ``is_default`` on identity / title matches,
  // pinned views, and the auto-ignore hold — so the suffix only appears
  // for genuine fallback. Both the aria-live heading and the visible
  // chrome badge read the same suffix.
  const programSuffix = (() => {
    const focused = deck?.focused_app;
    if (deck?.is_default !== true || !focused) return "";
    const id = focused.wm_class?.trim() || focused.app_id?.trim();
    return id ? ` (${id})` : "";
  })();

  // Screen-reader heading per surface (issue #63, AC #2).
  // Each view is mutually exclusive — only one h1 is in the DOM
  // at a time — so the heading level stays correct.
  const headingText = useMemo(() => {
    if (view === "trackpad") return "Manual control";
    if (view === "nowplaying") return "Now playing";
    if (view === "settings") return "Settings";
    if (view === "help") return "Button layout help";
    if (view === "editor") return "Deck editor";
    if (view === "windows") return "Running programs";
    if (deck?.error) return "Deck error";
    if (deck)
      return (deck.display_name?.trim() || deck.app || "deckd") + programSuffix;
    return "deckd";
  }, [view, deck, programSuffix]);

  // aria-live announcements for connection state, locked state,
  // and deck switches (issue #63, AC #4). Each effect fires
  // only on a genuine transition — not on the initial render —
  // so the screen reader doesn't double-read the initial page.
  const [liveText, setLiveText] = useState("");
  const prevStatus = useRef(status);
  const prevDeck = useRef(deck);
  useEffect(() => {
    if (prevStatus.current === status) return;
    prevStatus.current = status;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (status === "open") setLiveText("Connected");
    else if (status === "connecting") setLiveText("Reconnecting");
    else if (status === "closed") setLiveText("Disconnected");
    else if (status === "unauthorized") setLiveText("Sign-in needed");
  }, [status]);
  // Gesture... issue #160: announce lock / wake transitions so a screen
  // reader learns the takeover replaced the grid and why.
  const prevSessionState = useRef(sessionState);
  useEffect(() => {
    if (prevSessionState.current === sessionState) return;
    prevSessionState.current = sessionState;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (sessionState?.locked === true) setLiveText("Screen locked");
    else if (sessionState?.blanked === true) setLiveText("Screen asleep");
    else if (sessionState != null) setLiveText("Home");
  }, [sessionState]);
  useEffect(() => {
    if (prevDeck.current === deck) return;
    prevDeck.current = deck;
    if (!deck) return;
    if (deck.error) {
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setLiveText(`Deck error: ${deck.error_deck || "unknown deck"}`);
      return;
    }
    const app = deck.display_name?.trim() || deck.app || "deckd";
    setLiveText(`Deck: ${app}${programSuffix}`);
  }, [deck, programSuffix]);
  // Announce a failed media command (issue #64) — same live region, so a
  // screen reader hears the toast without a separate focus move.
  useEffect(() => {
    if (!mediaError) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setLiveText(`Media error: ${mediaError.player || mediaError.id}`);
  }, [mediaError]);
  useEffect(() => {
    if (!actionError) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setLiveText(actionError.message);
  }, [actionError]);

  // Chrome app-identity badge (ADR-0007): the daemon relays an
  // optional ``display_name`` / ``theme`` / ``icon`` per deck; the
  // client renders a branded pill in the always-on bottom strip from
  // them. The chrome keeps working with no schema present: an absent
  // display_name falls back to the raw match token (``app``), and an
  // absent theme leaves the badge on the default chrome treatment. A
  // deck declaring neither an icon nor a theme renders the chrome
  // unchanged (bold text, no pill) so existing decks look identical.
  // Issue #160: while the session is locked the badge reads "Screen
  // locked" in place of the app name.
  const appName = screenLocked
    ? "Screen locked"
    : deck
    ? (deck.display_name?.trim() || deck.app) + programSuffix
    : "deckd";
  const appTheme = deck?.theme?.trim() || null;
  const appIcon: IconRef | null = deck?.icon ?? null;
  // Web-app marker: the daemon resolved this deck by matching the focused
  // browser's window title. Shown as a small globe on the badge to signal
  // the buttons target the current website (and depend on the page, not a
  // text field, having focus).
  const isWebApp = deck?.web_app === true;
  const hasBadge = appTheme !== null || appIcon !== null;
  const badgeClass = hasBadge ? `app-badge${appTheme ? " app-badge-themed" : ""}` : "app-name";
  const a11yClass = [
    largerControls.enabled && "a11y-larger-controls",
    highContrast.enabled && "a11y-high-contrast",
    reduceMotion.enabled && "a11y-reduce-motion",
  ].filter(Boolean).join(" ");
  const appClass = `app${a11yClass ? ` ${a11yClass}` : ""}`;
  const bottomVars = {
    "--bottom-scale": bottomScale.scale,
    ...(appTheme ? { "--badge-theme": appTheme } : {}),
  } as CSSProperties;

  if (status === "unauthorized") {
    return (
      <>
        <span role="status" className="sr-only">{liveText}</span>
        <PasswordGate
          retry={attemptedAuth}
          onSubmit={(password) => {
            setAttemptedAuth(true);
            authenticate(password);
          }}
        />
      </>
    );
  }

  // Issue #160: per-capability gate, not a global switch. While the
  // session is locked, the surfaces that target the focused window
  // (grid, jogstrip, trackpad) are replaced by the lock takeover;
  // now playing, settings, and the deck editor keep working (MPRIS
  // is alive behind the shield, settings are device-local, the editor
  // writes YAML to disk). The running-windows view is NOT in the
  // takeover set: its chrome button is disabled while locked, but a
  // session already on the view renders the list's lock-specific
  // empty state rather than dead rows (issue #160).
  const lockBlockedView = view === "deck" || view === "trackpad";
  const renderLockTakeover = screenLocked && lockBlockedView;
  const renderBlankBanner = screenBlanked && !screenLocked && view === "deck";
  // Reconnect / disconnected overlay (issue #64). Shown only once there's
  // actual trouble — a drop, a recorded error, or an active retry loop — so
  // the initial dial doesn't flash an overlay over the first paint. Demo and
  // playground report an ``open`` socket with no retry, so they never show
  // it; the lock takeover outranks it.
  const reconnecting = !cancelled && (status === "connecting" || retrying);
  const showConnectionOverlay =
    !screenLocked && (retrying || status === "closed" || !!lastError);

  return (
    <>
      <span role="status" className="sr-only">{liveText}</span>
      <div className={appClass}>
      <div className="chrome-page">
        {/* The content-scale var is set here on the deck area only, so grid
            content (buttons + in-grid jogstrip) scales while the persistent
            chrome — the sibling jogstrip and the bottom bar — stays fixed. */}
        <main
          ref={surfaceRef}
          className="surface"
          tabIndex={-1}
          style={
            {
              "--content-scale": contentScale.scale,
              "--label-scale": labelScale.scale,
              "--cell-size": `${effectiveBand.minCell}px`,
            } as CSSProperties
          }
        >
          <h1 className="sr-only">{headingText}</h1>
          {/* Reconnect / disconnected overlay (issue #64). Sits over the
              last-rendered surface so a stale grid stays visible behind it
              while naming the attempt count and last error. Never shown
              while locked (the lock takeover owns the surface then). */}
          {showConnectionOverlay && (
            <ConnectionOverlay
              reconnecting={reconnecting}
              attempt={attempt}
              lastError={lastError}
              onCancel={cancelReconnect}
              onRetry={retryNow}
            />
          )}
          {renderLockTakeover ? (
            <div className="lock-takeover" role="status" aria-live="polite">
              <LockIcon className="lock-takeover-glyph" size={42} aria-hidden />
              <span className="lock-takeover-title">Screen locked</span>
              <span className="lock-takeover-cause">
                {`Screensaver or lock screen active on ${HOSTNAME}`}
              </span>
              <span className="lock-takeover-sub">
                {`Input is held until you unlock ${HOSTNAME}`}
              </span>
            </div>
          ) : (
            <>
              <HealthBanner
                issues={healthIssues}
                dismissed={dismissedHealth}
                onDismiss={dismissHealth}
              />
              {renderBlankBanner && (
                <div className="lock-banner" role="status" aria-live="polite">
                  <MoonIcon size={16} aria-hidden />
                  <span>
                    {`Screen asleep — press anything to wake ${HOSTNAME} (suspend or display blank)`}
                  </span>
                </div>
              )}
              {view === "trackpad" ? (
            <ManualControl
              onPad={pad}
              onTap={padTap}
              onDrag={padDrag}
              onType={typeText}
              onKey={keyCombo}
              sensitivity={trackpad.sensitivity}
            />
          ) : view === "nowplaying" ? (
            // Per-player now-playing surface (issue #53). The cell filters
            // the shared media cache down to ``mpris.*`` ids in the order
            // the daemon reports them (session bus ``ListNames``
            // reply — matching GNOME Shell, issue #58), and gates the
            // prev/next transport on each row's capabilities. The
            // single nowplaying widget in the active deck is the
            // configuration source; ``null`` falls back to the
            // "Nothing playing" placeholder so the chrome view still
            // renders something when the daemon hasn't pushed a
            // nowplaying deck (e.g. a transient race during a
            // view switch).
            //
            // ``supported: false`` short-circuits both paths: the host
            // can never produce a row (macOS has no session bus), so
            // "Nothing playing" would tell the user to go play something
            // that will never show up. Same wording as the
            // running-windows list's empty state — one vocabulary for
            // "this platform can't do it" (issue #120, decision 8).
            <div className="nowplaying" role="region" aria-label="now playing">
              {mediaUnsupported ? (
                <div className="nowplaying-empty">
                  now playing: unsupported on this platform
                </div>
              ) : nowPlayingWidget ? (
                <NowPlayingCell
                  widget={nowPlayingWidget}
                  states={media.states}
                  onCommand={nowPlayingCommand}
                  onValueCommand={mediaCommand}
                />
              ) : (
                <div className="nowplaying-empty">Nothing playing</div>
              )}
            </div>
          ) : view === "settings" ? (
            <Settings
              deck={deck}
              status={status}
              scrollScale={scroll.scale}
              scrollInvert={scroll.invert}
              onScrollScaleChange={scroll.setScale}
              onScrollInvertChange={scroll.setInvert}
              trackpadSensitivity={trackpad.sensitivity}
              onTrackpadSensitivityChange={trackpad.setSensitivity}
              wakeLockEnabled={wakeLock.enabled}
              onWakeLockChange={wakeLock.setEnabled}
              contentScale={contentScale.scale}
              onContentScaleChange={contentScale.setScale}
              minCell={effectiveBand.minCell}
              onMinCellChange={effectiveBand.setMinCell}
              maxCell={effectiveBand.maxCell}
              onMaxCellChange={effectiveBand.setMaxCell}
              overflow={overflowPref.overflow}
              onOverflowChange={overflowPref.setOverflow}
              deckOverflow={deck?.overflow ?? "clip"}
              jogWidth={jogWidth.width}
              onJogWidthChange={jogWidth.setWidth}
              bottomScale={bottomScale.scale}
              onBottomScaleChange={bottomScale.setScale}
              labelScale={labelScale.scale}
              onLabelScaleChange={labelScale.setScale}
              canDeauthenticate={hasPassword}
              onDeauthenticate={() => {
                setAttemptedAuth(false);
                navigate("deck");
                deauthenticate();
              }}
              largerControls={largerControls.enabled}
              onLargerControlsChange={largerControls.setEnabled}
              highContrast={highContrast.enabled}
              onHighContrastChange={highContrast.setEnabled}
              reduceMotion={reduceMotion.enabled}
              onReduceMotionChange={reduceMotion.setEnabled}
              showKeyHints={showKeyHints.enabled}
              onShowKeyHintsChange={showKeyHints.setEnabled}
              onOpenHelp={() => navigate("help")}
              onOpenEditor={toggleEditor}
            />
          ) : view === "help" ? (
            // User-facing explainer for the grid geometry (ADR-0011). Opened
            // from Settings and seeded with this device's live band, so the
            // sandbox starts where the user actually is. Applying writes the
            // same two preferences the Settings sliders write.
            <ReflowHelp
              minCell={effectiveBand.minCell}
              maxCell={effectiveBand.maxCell}
              overflow={overflowPref.overflow ?? deck?.overflow ?? "clip"}
              onApply={({ minCell, maxCell }) => {
                effectiveBand.setMinCell(minCell);
                effectiveBand.setMaxCell(maxCell);
              }}
              onClose={() => navigate("settings")}
            />
          ) : view === "editor" ? (
            <Editor
              deck={deck}
              send={send}
              onExit={() => navigate("deck")}
              mockDecks={isDemo ? EDITOR_DEMO_DECKS : undefined}
            />
          ) : view === "windows" ? (
            // Running-windows chrome list (issues #120 / #126).
            // The list is the *entire* surface of this view — no
            // per-widget state, ADR-0005 stays deferred. The actual
            // rows arrive via the ``running_windows`` wire frame the
            // daemon broadcasts globally; this view just hosts them.
            // ``undefined`` is the "no snapshot yet" branch which the
            // list renders as the "unsupported on this platform"
            // empty state — same treatment as the now-playing
            // "Nothing playing" placeholder (decision 8).
            <RunningWindowsList
              windows={wireWindowsToServer(runningWindows)}
              lockedHost={screenLocked ? HOSTNAME : null}
              onRowTap={(windowId) => {
                // Stage 3 (#122): raise the tapped window, then close
                // the overlay back to the focused-app deck. Same
                // clear_view handshake ``toggleWindows`` uses; the
                // daemon raises fire-and-forget, so we don't wait.
                send({ type: "raise_window", window_id: windowId });
                navigate("deck");
                send({ type: "clear_view" });
              }}
            />
          ) : deck?.error ? (
            <div className="deck-error" role="alert">
              <span className="deck-error-title">Deck error</span>
              {(deck.error_deck || deck.error_widget) && (
                <span className="deck-error-summary">
                  {deck.error_deck
                    ? `Couldn't load the "${deck.error_deck}" deck.`
                    : "Couldn't load a deck."}
                  {deck.error_widget
                    ? ` Widget "${deck.error_widget}" is invalid.`
                    : ""}
                </span>
              )}
              {deck.error === "view not found" && (
                <span className="deck-error-summary">
                  That view isn&apos;t available on this daemon.
                </span>
              )}
              <pre className="deck-error-body">{deck.error}</pre>
              <button
                className="deck-error-return"
                onClick={() => {
                  // The error path can be reached while a chrome view is
                  // pinned; clearing returns to the focused-app surface.
                  navigate("deck");
                  send({ type: "clear_view" });
                }}
              >
                Return to focused app
              </button>
            </div>
          ) : deck ? (
            <ButtonGrid
              widgets={deck.widgets}
              overflow={overflowPref.overflow ?? deck.overflow ?? "clip"}
              minCell={effectiveBand.minCell}
              maxCell={effectiveBand.maxCell}
              onPress={press}
              onJog={jog}
              onJogEnd={jogEnd}
              scrollScale={scroll.scale}
              scrollInvert={scroll.invert}
              meterReadings={meter.readings ?? undefined}
              mediaStates={media.states}
              onMediaCommand={mediaCommand}
              labelScale={labelScale.scale}
              showKeyHints={showKeyHints.enabled}
              hostPlatform={deck.host_platform ?? "linux"}
              widgetFaces={facesForDeck(widgetFaces, deck.app)}
            />
          ) : (
            <div className="empty">waiting for daemon…</div>
          )}
            </>
          )}
        </main>
        {jogstripEnabled && !renderLockTakeover && view !== "settings" && view !== "nowplaying" && view !== "editor" && view !== "windows" && (
          <aside
            className="chrome-jogstrip"
            style={{ "--jog-width": jogWidth.width } as CSSProperties}
          >
            <JogStrip
              widget={CHROME_JOG_HANDLE}
              variant="chrome"
              scale={scroll.scale}
              invert={scroll.invert}
              onJog={jog}
              onJogEnd={jogEnd}
            />
          </aside>
        )}
      </div>
      <footer className="chrome-bottom" style={bottomVars}>
        <span className={badgeClass}>
          {appIcon ? <Icon icon={appIcon} className="app-badge-icon" /> : null}
          <span className="app-badge-name">{appName}</span>
          {isWebApp ? (
            <GlobeIcon
              className="app-badge-webapp"
              size={14}
              aria-label="web app (matched by browser tab title)"
            />
          ) : null}
        </span>
        <span className={`connection connection-${status}`}>
          <span className="connection-dot" />
          <span className="connection-label">{statusLabel}</span>
        </span>
        {connected && (
          <Tooltip ref={trackpadBtnRef} label="manual control">
            <button
              className={`chrome-btn${view === "trackpad" ? " chrome-btn-active" : ""}`}
              aria-label="manual control"
              aria-pressed={view === "trackpad"}
              disabled={screenLocked}
              onPointerDown={() => {
                if (screenLocked) return;
                viewOriginRef.current = trackpadBtnRef.current;
                lastChromeFocus.current = trackpadBtnRef.current;
                openTrackpad();
              }}
              onKeyDown={onActivate(() => {
                if (screenLocked) return;
                viewOriginRef.current = trackpadBtnRef.current;
                lastChromeFocus.current = trackpadBtnRef.current;
                openTrackpad();
              })}
            >
              <PointerIcon size={18} />
            </button>
          </Tooltip>
        )}
        {showMediaButton && (
          <Tooltip ref={mediaBtnRef} label="now playing">
            <button
              className={`chrome-btn${view === "nowplaying" ? " chrome-btn-active" : ""}${chromeMedia?.playing ? " chrome-btn-playing" : ""}`}
              aria-label="now playing"
              aria-pressed={view === "nowplaying"}
              onPointerDown={() => {
                viewOriginRef.current = mediaBtnRef.current;
                lastChromeFocus.current = mediaBtnRef.current;
                toggleNowPlaying();
              }}
              onKeyDown={onActivate(() => {
                viewOriginRef.current = mediaBtnRef.current;
                lastChromeFocus.current = mediaBtnRef.current;
                toggleNowPlaying();
              })}
            >
              <MusicIcon size={18} />
              {/* The pulsing green dot is a colour-only state carrier (issue
                  #62, AC #3). The screen-reader-only text below gives
                  assistive tech the same info a sighted user gets from the
                  dot, so the playback state isn't conveyed by colour alone. */}
              <span className="chrome-btn-sr-status">
                {chromeMedia?.playing ? "now playing" : "idle"}
              </span>
            </button>
          </Tooltip>
        )}
        {connected && (
          <Tooltip ref={windowsBtnRef} label={screenLocked ? "running programs (locked)" : "running programs"}>
            <button
              className={`chrome-btn${view === "windows" ? " chrome-btn-active" : ""}`}
              aria-label={screenLocked ? "running programs (locked)" : "running programs"}
              aria-pressed={view === "windows"}
              disabled={screenLocked}
              onPointerDown={() => {
                if (screenLocked) return;
                viewOriginRef.current = windowsBtnRef.current;
                lastChromeFocus.current = windowsBtnRef.current;
                toggleWindows();
              }}
              onKeyDown={onActivate(() => {
                if (screenLocked) return;
                viewOriginRef.current = windowsBtnRef.current;
                lastChromeFocus.current = windowsBtnRef.current;
                toggleWindows();
              })}
            >
              <LayoutGridIcon size={18} />
            </button>
          </Tooltip>
        )}
        <Tooltip ref={fullscreenBtnRef} label={isFullscreen ? "exit fullscreen" : "fullscreen"}>
          <button
            className="chrome-btn"
            aria-label={isFullscreen ? "exit fullscreen" : "fullscreen"}
            aria-pressed={isFullscreen}
            onPointerDown={toggleFullscreen}
            onKeyDown={onActivate(toggleFullscreen)}
          >
            {isFullscreen ? <MinimizeIcon size={18} /> : <MaximizeIcon size={18} />}
          </button>
        </Tooltip>
        <Tooltip ref={settingsBtnRef} label="settings">
          <button
            className={`chrome-btn${view === "settings" || view === "help" ? " chrome-btn-active" : ""}`}
            aria-label="settings"
            aria-pressed={view === "settings" || view === "help"}
            onPointerDown={() => {
              viewOriginRef.current = settingsBtnRef.current;
              lastChromeFocus.current = settingsBtnRef.current;
              openSettings();
            }}
            onKeyDown={onActivate(() => {
              viewOriginRef.current = settingsBtnRef.current;
              lastChromeFocus.current = settingsBtnRef.current;
              openSettings();
            })}
          >
            <SettingsIcon size={18} />
          </button>
        </Tooltip>
        </footer>
      </div>
      {/* Confirmation modal for ``confirm: true`` widgets (issues #69
          / #109 Variant A). Sits over the chrome on a dim+blur
          backdrop so the user can't miss it; the modal auto-dismisses
          in sync with the daemon's backstop so a visible prompt is
          always a live one. The modal renders only while a request is
          pending — between requests the surface returns to its normal
          grid view. */}
      {pendingConfirm && pendingWidget ? (
        <ConfirmModal
          confirmId={pendingConfirm.confirmId}
          widget={pendingWidget}
          onConfirm={onConfirm}
          onCancel={onCancel}
        />
      ) : null}
      {/* Failed-media-command toast (issue #64). Non-blocking: the deck
          stays usable and the toast names the player with Retry / Dismiss. */}
      {mediaError ? (
        <MediaErrorToast
          player={mediaError.player || mediaError.id}
          message={mediaError.message}
          retryable={mediaError.retryable ?? true}
          onRetry={retryMedia}
          onDismiss={() => setMediaError(null)}
        />
      ) : null}
      {/* Key press refused by the OS (issue #196). The health banner has
          the fix steps; this says what just happened. */}
      {actionError ? (
        <ActionErrorToast
          message={actionError.message}
          onDismiss={() => setActionError(null)}
        />
      ) : null}
    </>
  );
}
