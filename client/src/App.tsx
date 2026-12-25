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
import { PlaygroundAppSwitcher } from "./playground/PlaygroundAppSwitcher";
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

/** The daemon only book-keeps pad / jog ids, so these can't collide with deck widgets. */
const CHROME_JOG_ID = "__chrome__";
const TRACKPAD_ID = "__trackpad__";

const CHROME_JOG_HANDLE: JogHandle = { id: CHROME_JOG_ID };

const STATUS_LABEL: Record<SocketStatus, string> = {
  open: "live",
  connecting: "reconnecting",
  closed: "disconnected",
  // Not "locked": that word means the desktop session ("Screen locked").
  unauthorized: "sign-in needed",
};

/** Named in the lock takeover so a phone driving two machines knows which one to unlock. */
const HOSTNAME = (() => {
  try {
    return window.location.hostname || "your computer";
  } catch {
    return "your computer";
  }
})();

export function App() {
  const demoDeck = getDemoDeck();
  const isPlayground = useMemo(
    () => typeof window !== "undefined" && new URLSearchParams(window.location.search).has("playground"),
    [],
  );
  const [deck, setDeck] = useState<ServerDeck | null>(demoDeck);
  const [view, setView] = useState<View>(() => {
    const demoView = getDemoView();
    return demoView === "deck" ? viewFromPath(window.location.pathname) : demoView;
  });
  // A popstate onto the routed path is a sub-view's own history entry (the
  // expanded player), not a view change. Re-routing it would also break
  // ``?demo=`` mode, where the URL stays "/" while a chrome view is open.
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
  // Keyed by deck so a late frame for the deck we just left never restyles the new one.
  const [widgetFaces, setWidgetFaces] = useState<WidgetFaces | null>(() => {
    const seeded = getDemoWidgetState();
    return seeded ? facesFromMessage(seeded) : null;
  });
  const onWidgetState = useCallback((m: ServerWidgetState) => setWidgetFaces(facesFromMessage(m)), []);
  // So the meter store can drop readings that are no longer on screen.
  const activeMeterSources = useMemo(() => {
    const sources = new Set<string>();
    if (deck) {
      // The wire protocol relays widgets opaquely.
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
  // The daemon enumerates now-playing rows (``mpris.<suffix>``) at runtime, so match by prefix.
  const activeMediaPrefixes = useMemo(
    () => new Set((deck?.widgets ?? []).filter((w) => w.kind === "nowplaying").map(() => "mpris.")),
    [deck],
  );
  const nowPlayingWidget = useMemo(
    () =>
      (deck?.widgets as unknown as Widget[] | undefined ?? []).find(
        (w) => w.kind === "nowplaying",
      ) ?? null,
    [deck],
  );
  const media = useMediaStore(activeMediaIds, activeMediaPrefixes);
  // Depend on the stable ``meter.onUpdate``, never ``meter``: its fresh identity each render would reconnect the socket in a loop.
  const pushReading = meter.onUpdate;
  const onWidgetUpdate = pushReading;
  const onMediaState = media.onUpdate;
  const [chromeMedia, setChromeMedia] = useState<ServerChromeMedia | null>(null);
  const onChromeMedia = useCallback((m: ServerChromeMedia) => setChromeMedia(m), []);
  // macOS has no session bus. No frame yet, or a daemon without the field, reads as supported.
  const mediaUnsupported = chromeMedia?.supported === false;
  const [runningWindows, setRunningWindows] = useState<WindowListEntry[] | undefined>(undefined);
  const onRunningWindows = useCallback((m: ServerRunningWindows) => setRunningWindows(m.windows), []);
  const [sessionState, setSessionState] = useState<ServerState | null>(null);
  const onSessionState = useCallback((m: ServerState) => setSessionState(m), []);
  const [mediaError, setMediaError] = useState<ServerMediaError | null>(null);
  // ``media_error`` doesn't echo the command, so remember the last one per id for Retry.
  const lastMediaCommandRef = useRef<
    Record<string, { command: MediaCommandMessage["command"]; value?: number }>
  >({});
  // Both toasts sit in the same spot, so the newer failure replaces the older one.
  const [actionError, setActionError] = useState<ServerActionError | null>(null);
  const onMediaError = useCallback((m: ServerMediaError) => {
    setActionError(null);
    setMediaError(m);
  }, []);
  const onActionError = useCallback((m: ServerActionError) => {
    setMediaError(null);
    setActionError(m);
  }, []);
  const [healthIssues, setHealthIssues] = useState<HealthIssue[]>([]);
  const onHealth = useCallback((m: ServerHealth) => setHealthIssues(m.issues), []);
  // Held here, not in the banner, so a lock takeover (which unmounts it) doesn't bring them back.
  const [dismissedHealth, setDismissedHealth] = useState<ReadonlySet<string>>(() => new Set());
  const dismissHealth = useCallback(
    (id: string) => setDismissedHealth((prev) => new Set(prev).add(id)),
    [],
  );
  // Demo mode has no socket, so seed the stores with fixture readings.
  const isDemo = demoDeck !== null;
  useEffect(() => {
    if (!isDemo) return;
    for (const state of MEDIA_DEMO_STATES) onMediaState(state);
    for (const state of getDemoMediaStates()) onMediaState(state);
    for (const [source, seed] of Object.entries(METER_DEMO_SEEDS)) {
      onWidgetUpdate({ type: "widget_update", id: source, source, value: seed.value, unit: seed.unit });
    }
  }, [isDemo, onMediaState, onWidgetUpdate]);
  const [pendingConfirm, setPendingConfirm] = useState<
    { confirmId: string; widgetId: string } | null
  >(null);
  const onConfirmRequest = useCallback(
    (m: ConfirmRequestMessage) =>
      setPendingConfirm({ confirmId: m.confirm_id, widgetId: m.widget_id }),
    [],
  );
  // Both hooks always run (rules of hooks); only the enabled one connects.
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
  const markMetersStale = meter.markAllStale;
  useEffect(() => {
    if (status !== "open") markMetersStale();
  }, [status, markMetersStale]);
  // Blanked-but-unlocked keeps presses enabled so the first tap wakes the machine.
  const screenLocked = sessionState?.locked ?? false;
  const screenBlanked = !screenLocked && (sessionState?.blanked ?? false);
  // The daemon sends only the widget id; if the deck changed since the
  // press, a stub still lets the prompt name something.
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
  // Once we've submitted a password, the gate reappearing means it was rejected.
  const [attemptedAuth, setAttemptedAuth] = useState(false);
  const scroll = useScrollSettings();
  const trackpad = useTrackpadSettings();
  const wakeLock = useWakeLockSetting();
  const contentScale = useContentScale();
  const cellBand = useCellBand();
  const overflowPref = useOverflowPreference();
  // Lets the gallery tune each demo frame's band independently.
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
  // A surface with no daemon behind it has no reason to keep the screen on.
  useWakeLock(wakeLock.enabled && status === "open");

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
  const nowPlayingCommand = (id: string, command: NowPlayingCommand) => {
    lastMediaCommandRef.current[id] = { command };
    send({ type: "media_command", id, command });
  };
  // Clear the toast first so the retry is visibly a fresh attempt.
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
  // Opening another chrome view deliberately doesn't ``clear_view``, so the
  // daemon keeps this view pinned across a brief settings detour.
  const toggleNowPlaying = useCallback(() => {
    if (view === "nowplaying") {
      navigate("deck");
      send({ type: "clear_view" });
    } else {
      navigate("nowplaying");
      send({ type: "select_view", view: MPRIS_VIEW_ID });
    }
  }, [navigate, view, send]);
  const toggleEditor = useCallback(() => {
    if (view === "editor") {
      navigate("deck");
      send({ type: "clear_view" });
    } else {
      navigate("editor");
      send({ type: "select_view", view: EDITOR_VIEW_ID });
    }
  }, [navigate, view, send]);
  const toggleWindows = useCallback(() => {
    if (view === "windows") {
      navigate("deck");
      send({ type: "clear_view" });
    } else {
      navigate("windows");
      send({ type: "select_view", view: WINDOWS_VIEW_ID });
    }
  }, [navigate, view, send]);
  // Shared by the running-programs rows and the Playground app switcher.
  const raiseWindow = useCallback(
    (windowId: string) => send({ type: "raise_window", window_id: windowId }),
    [send],
  );
  const openTrackpad = useCallback(
    () => navigate(view === "trackpad" ? "deck" : "trackpad"),
    [navigate, view],
  );
  const openSettings = useCallback(
    () => navigate(view === "settings" ? "deck" : "settings"),
    [navigate, view],
  );

  const lastChromeFocus = useRef<HTMLElement | null>(null);
  const surfaceRef = useRef<HTMLDivElement | null>(null);
  const trackpadBtnRef = useRef<HTMLButtonElement | null>(null);
  const fullscreenBtnRef = useRef<HTMLButtonElement | null>(null);
  const settingsBtnRef = useRef<HTMLButtonElement | null>(null);
  const mediaBtnRef = useRef<HTMLButtonElement | null>(null);
  const windowsBtnRef = useRef<HTMLButtonElement | null>(null);
  // A window-level Escape targets the body, so remember which button opened the view.
  const viewOriginRef = useRef<HTMLElement | null>(null);
  // A view opened on load or by touch shouldn't paint a focus ring on its first control.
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
      const target = viewOriginRef.current ?? lastChromeFocus.current;
      viewOriginRef.current = null;
      lastChromeFocus.current = null;
      // Deferred: on the first paint after a view switch the button isn't in the DOM yet.
      const id = window.setTimeout(() => {
        moveFocus(target);
      }, 0);
      return () => window.clearTimeout(id);
    }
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

  // When the password gate unmounts, focus drops to the body; move it to the surface.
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

  useEffect(() => {
    if (status === "unauthorized") return;
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      // The trackpad IME needs the character keys.
      if (target && isTypingTarget(target)) return;
      if (e.key === "Escape" && view !== "deck") {
        e.preventDefault();
        navigate("deck");
        if (view === "nowplaying" || view === "editor" || view === "windows") send({ type: "clear_view" });
        return;
      }
      if (e.altKey || e.ctrlKey || e.metaKey) return;
      // While locked, these views are gated; don't invite the user into a dead view.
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
        // The editor button lives inside Settings, so focus returns to the settings button.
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

  const connected = status === "open";
  // ``available``, not ``playing``, so the button doesn't flicker away on pause.
  // No frame yet, or a daemon without the field, reads as available.
  const showMediaButton = connected && chromeMedia?.available !== false;

  // On a focus-driven fallback deck, name the focused program: "Home (xterm)".
  const programSuffix = (() => {
    const focused = deck?.focused_app;
    if (deck?.is_default !== true || !focused) return "";
    const id = focused.wm_class?.trim() || focused.app_id?.trim();
    return id ? ` (${id})` : "";
  })();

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

  // Announce only genuine transitions, so a screen reader doesn't double-read the initial page.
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
  // So a screen reader learns why the lock takeover replaced the grid.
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

  const appName = screenLocked
    ? "Screen locked"
    : deck
    ? (deck.display_name?.trim() || deck.app) + programSuffix
    : "deckd";
  const appTheme = deck?.theme?.trim() || null;
  const appIcon: IconRef | null = deck?.icon ?? null;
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

  // Only views that target the focused window are taken over: MPRIS still works
  // behind the lock, settings are device-local, and the editor writes to disk.
  // The windows list shows its own locked empty state.
  const lockBlockedView = view === "deck" || view === "trackpad";
  const renderLockTakeover = screenLocked && lockBlockedView;
  const renderBlankBanner = screenBlanked && !screenLocked && view === "deck";
  // Only once there's actual trouble, so the initial dial doesn't flash an overlay.
  const reconnecting = !cancelled && (status === "connecting" || retrying);
  const showConnectionOverlay =
    !screenLocked && (retrying || status === "closed" || !!lastError);
  // The mock's running-windows frame is MRU-ordered, so its front is the focused app.
  const playgroundApps = isPlayground ? wireWindowsToServer(runningWindows) : undefined;

  return (
    <>
      <span role="status" className="sr-only">{liveText}</span>
      <div className={appClass}>
      <div className="chrome-page">
        {/* Scale only the deck area; the sibling jogstrip and bottom bar stay fixed. */}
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
          {/* Over the last-rendered surface, so the stale grid stays visible behind it. */}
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
              {/* A browser has no OS focus, so the visitor taps a chip to fake a frontmost app. */}
              {view === "deck" && playgroundApps && playgroundApps.length > 0 ? (
                <PlaygroundAppSwitcher apps={playgroundApps} onSelect={raiseWindow} />
              ) : null}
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
            // On an unsupported host "Nothing playing" would invite the user to
            // play something that can never show up.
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
            <RunningWindowsList
              windows={wireWindowsToServer(runningWindows)}
              lockedHost={screenLocked ? HOSTNAME : null}
              onRowTap={(windowId) => {
                // The daemon raises fire-and-forget, so don't wait before closing.
                raiseWindow(windowId);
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
                  // Reachable while a chrome view is pinned, so clear it too.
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
              {/* So playback state isn't conveyed by the dot's colour alone. */}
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
      {/* Auto-dismisses with the daemon's backstop, so a visible prompt is always live. */}
      {pendingConfirm && pendingWidget ? (
        <ConfirmModal
          confirmId={pendingConfirm.confirmId}
          widget={pendingWidget}
          onConfirm={onConfirm}
          onCancel={onCancel}
        />
      ) : null}
      {/* Non-blocking: the deck stays usable behind the toast. */}
      {mediaError ? (
        <MediaErrorToast
          player={mediaError.player || mediaError.id}
          message={mediaError.message}
          retryable={mediaError.retryable ?? true}
          onRetry={retryMedia}
          onDismiss={() => setMediaError(null)}
        />
      ) : null}
      {/* The health banner has the fix steps; this says what just happened. */}
      {actionError ? (
        <ActionErrorToast
          message={actionError.message}
          onDismiss={() => setActionError(null)}
        />
      ) : null}
    </>
  );
}
