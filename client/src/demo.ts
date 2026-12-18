import type { MediaState, ServerDeck, ServerWidgetState } from "./protocol";

/** Backend-free demo fixtures. Activated with a ``?demo=<name>`` URL param
 * (e.g. ``/?demo=firefox``): the app renders the fixture deck and skips the
 * WebSocket entirely, so the client can be viewed / screenshotted / iterated
 * on without a running daemon. Dev-only affordance; adds no runtime cost when
 * the param is absent. */

const FIREFOX: ServerDeck = {
  type: "deck",
  app: "Firefox (demo)",
  display_name: "Firefox",
  theme: "#ff7139",
  icon: { source: "simple-icons", name: "firefox" },
  jogstrip_enabled: true,
  widgets: [
    { id: "new-tab", kind: "button", label: "New tab", icon: { source: "lucide", name: "plus" }, action: { key: "ctrl+t" } },
    { id: "new-window", kind: "button", label: "New window", icon: { source: "lucide", name: "app-window" }, action: { key: "ctrl+n" } },
    { id: "back", kind: "button", label: "Back", icon: { source: "lucide", name: "arrow-left" }, color: "#1e3a8a", action: { key: "alt+left" } },
    { id: "forward", kind: "button", label: "Forward", icon: { source: "lucide", name: "arrow-right" }, color: "#1e3a8a", action: { key: "alt+right" } },
    { id: "reload", kind: "button", label: "Reload", icon: { source: "lucide", name: "refresh-cw" }, action: { key: "ctrl+r" } },
    { id: "focus-url", kind: "button", label: "URL bar", icon: { source: "lucide", name: "link" }, action: { key: "ctrl+l" } },
    { id: "find", kind: "button", label: "Find", icon: { source: "lucide", name: "search" }, action: { key: "ctrl+f" } },
    { id: "close-tab", kind: "button", label: "Close tab", icon: { source: "lucide", name: "x" }, action: { key: "ctrl+w" } },
  ],
};

// A web-app fixture (title-matched site in a browser): the daemon would set
// ``web_app: true`` so the badge shows a globe. Mirrors decks/youtube.yaml.
const YOUTUBE: ServerDeck = {
  type: "deck",
  app: "YouTube (demo)",
  display_name: "YouTube",
  theme: "#ff0000",
  icon: { source: "simple-icons", name: "youtube" },
  web_app: true,
  jogstrip_enabled: true,
  widgets: [
    { id: "play-pause", kind: "button", label: "Play/Pause", icon: { source: "lucide", name: "play" }, color: "#ff0000", size: [2, 1], action: { key: "k" } },
    { id: "mute", kind: "button", label: "Mute", icon: { source: "lucide", name: "volume-x" }, action: { key: "m" } },
    { id: "fullscreen", kind: "button", label: "Fullscreen", icon: { source: "lucide", name: "maximize" }, action: { key: "f" } },
    { id: "back-10", kind: "button", label: "-10s", icon: { source: "lucide", name: "rewind" }, action: { key: "j" } },
    { id: "fwd-10", kind: "button", label: "+10s", icon: { source: "lucide", name: "fast-forward" }, action: { key: "l" } },
    { id: "captions", kind: "button", label: "Captions", icon: { source: "lucide", name: "captions" }, action: { key: "c" } },
    { id: "next", kind: "button", label: "Next video", icon: { source: "lucide", name: "skip-forward" }, action: { key: "shift+n" } },
  ],
};

const DEFAULT: ServerDeck = {
  type: "deck",
  app: "default (demo)",
  jogstrip_enabled: true,
  widgets: [
    { id: "open-url", kind: "button", label: "Open example.com", icon: { source: "lucide", name: "globe" } },
    { id: "audio-toggle", kind: "button", label: "VLC Play/Pause", icon: { source: "lucide", name: "play" } },
    { id: "xterm", kind: "button", label: "xterm", icon: { source: "lucide", name: "terminal" } },
    { id: "send-key", kind: "button", label: "Send Ctrl+T", icon: { source: "lucide", name: "keyboard" }, action: { key: "ctrl+t" } },
  ],
};

// Exercises both renderers and edge cases in one view: Lucide glyphs, a
// per-button colour, brand logos via the lazily-loaded Simple Icons set, and
// an intentionally-unknown icon to show the missing-placeholder.
const SHOWCASE: ServerDeck = {
  type: "deck",
  app: "showcase (demo)",
  display_name: "Showcase",
  // A non-brand theme colour so the chrome badge reads themed even without
  // a brand logo, exercising the no-icon themed-badge path.
  theme: "#6d28d9",
  jogstrip_enabled: true,
  widgets: [
    { id: "firefox", kind: "button", label: "Firefox", icon: { source: "simple-icons", name: "firefox" }, color: "#b5651d" },
    { id: "vscode", kind: "button", label: "VS Code", icon: { source: "simple-icons", name: "vscodium" }, color: "#1e3a8a" },
    { id: "signal", kind: "button", label: "Signal", icon: { source: "simple-icons", name: "signal" } },
    { id: "search", kind: "button", label: "Search", icon: { source: "lucide", name: "search" } },
    { id: "plain", kind: "button", label: "No icon" },
    { id: "colored", kind: "button", label: "Accent", icon: { source: "lucide", name: "sparkles" }, color: "#6d28d9" },
    { id: "danger", kind: "button", label: "Danger", icon: { source: "lucide", name: "trash-2" }, color: "#7f1d1d" },
    { id: "confirm-rm", kind: "button", label: "Confirm remove", icon: { source: "lucide", name: "alert-triangle" }, color: "#7f1d1d", confirm: true, action: { key: "Delete" } },
    { id: "missing", kind: "button", label: "Missing", icon: { source: "lucide", name: "not-a-real-icon" } },
  ],
};

// Backend-free meter demo (issue #40). Mirrors what the daemon would
// push for a real CPU%/MEM% source — a couple of realistic values so
// the bar's color-graded fill renders across the spectrum. App pushes
// METER_DEMO_SEEDS into the meter store on mount for every demo, so
// ``/?demo=meter`` lands with pre-populated values and no daemon.
const METER: ServerDeck = {
  type: "deck",
  app: "meter (demo)",
  display_name: "Meter demo",
  theme: "#1d4ed8",
  jogstrip_enabled: true,
  widgets: [
    {
      id: "cpu_percent",
      kind: "meter",
      label: "CPU",
      icon: { source: "lucide", name: "cpu" },
      source: "cpu_percent",
      min: 0,
      max: 100,
      size: [2, 1],
    },
    {
      id: "mem_percent",
      kind: "meter",
      label: "MEM",
      icon: { source: "lucide", name: "memory-stick" },
      source: "mem_percent",
      min: 0,
      max: 100,
      size: [2, 1],
    },
    { id: "open-url", kind: "button", label: "example.com", icon: { source: "simple-icons", name: "firefox" } },
    { id: "tilix", kind: "button", label: "Tilix", icon: { source: "lucide", name: "square-terminal" } },
    { id: "audio-toggle", kind: "button", label: "VLC", icon: { source: "lucide", name: "play" } },
    // Combined stats cell — reads the same cpu_percent/mem_percent seeds as
    // the bar meters above (readings are keyed by source), so it renders
    // without its own seed entry.
    {
      id: "system",
      kind: "stats",
      label: "System",
      metrics: [
        { source: "cpu_percent", label: "CPU" },
        { source: "mem_percent", label: "MEM" },
      ],
    },
  ],
};

// Seed sensor readings, keyed by source. App pushes these into the meter
// store on mount for every demo page, so any meter or stats cell (the meter
// demo, the home launcher's CPU/MEM cell) renders realistic values.
export const METER_DEMO_SEEDS: Record<string, { value: number; unit: string }> = {
  cpu_percent: { value: 58, unit: "%" },
  mem_percent: { value: 41, unit: "%" },
  swap_percent: { value: 12, unit: "%" },
  disk_percent: { value: 72, unit: "%" },
};

// Backend-free VLC media demo. A single full-width media cell, matching the
// shipping ``decks/vlc.yaml`` footprint, so ``/?demo=vlc`` shows the player
// card in the real app chrome. Its playback state is seeded from
// MEDIA_DEMO_STATES below (App pushes it into the media store on mount).
const VLC: ServerDeck = {
  type: "deck",
  app: "VLC (demo)",
  display_name: "VLC",
  theme: "#ff8c00",
  icon: { source: "simple-icons", name: "vlcmediaplayer" },
  jogstrip_enabled: true,
  widgets: [
    {
      id: "vlc-media",
      kind: "media",
      label: "VLC",
      size: [4, 2],
      controls: ["play", "previous", "next", "volume", "position", "speed"],
    },
  ],
};

/** Seed readings for the VLC demo, keyed by widget id via ``id``. App pushes
 * these into the media store on mount when a demo deck is active, so the
 * card renders populated (art, metadata, live seek/volume) without a daemon. */
export const MEDIA_DEMO_STATES: MediaState[] = [
  {
    type: "media_state",
    id: "vlc-media",
    available: true,
    stale: false,
    playing: true,
    position: 73,
    duration: 225,
    volume: 65,
    rate: 1,
    title: "One More Time",
    artist: "Daft Punk",
    album: "Discovery",
    art_token: "id:demo",
  },
];

// Backend-free MPRIS now-playing demo (issue #53). A single
// ``nowplaying`` widget, matching the shipping ``decks/mpris.yaml``
// footprint, so ``/?demo=mpris`` opens the chrome view with seeded
// MPRIS rows already in the media store — the same surface a real
// daemon would render after the first ``media_state`` push. Rows
// playing, paused and stopped, a live stream (no length, #244), one with
// no capabilities and a view-only one, so the art-slot fallback and
// capability gating exercise in one view.
// Row order is the media-store insertion order — issue #58 dropped
// the per-widget ``ordering`` knob and the client no longer re-sorts
// by playback state.
const MPRIS: ServerDeck = {
  type: "deck",
  app: "Media (demo)",
  display_name: "Media",
  theme: "#22c55e",
  icon: { source: "lucide", name: "music" },
  jogstrip_enabled: true,
  view: "mpris",
  widgets: [
    {
      id: "browser",
      kind: "nowplaying",
      size: [4, 2],
    },
  ],
};

/** Seed MPRIS rows for the browser demo, with the
 * ``mpris.<suffix>`` ids the daemon would emit. Mixed playback states
 * and capabilities so the art-fallback and gating acceptance criteria
 * have something to render, including a view-only (``CanControl = false``)
 * player. ``can_raise`` is false on the unknown player and the view-only
 * kiosk, whose expanded headers then have no bring-to-front button (#233).
 * (Issue #58 removed the ``ordering`` knob; the client no longer re-sorts
 * by playback state.) */
export const MPRIS_DEMO_STATES: MediaState[] = [
  {
    type: "media_state",
    id: "mpris.vlc",
    available: true,
    stale: false,
    playing: true,
    title: "One More Time",
    artist: "Daft Punk",
    album: "Discovery",
    track_number: 1,
    app_name: "VLC media player",
    desktop_entry: "vlc",
    position: 83,
    duration: 320,
    rate: 1,
    // VLC's real MPRIS rate range: its expanded player shows every
    // speed chip (#230). Firefox below publishes none, so it gets none.
    minimum_rate: 0.032,
    maximum_rate: 32,
    volume: 70,
    can_go_next: true,
    can_go_previous: true,
    can_seek: true,
    can_control: true,
    can_play: true,
    can_pause: true,
    can_raise: true,
  },
  {
    type: "media_state",
    id: "mpris.spotify",
    available: true,
    stale: false,
    playing: false,
    title: "Intro",
    artist: "The xx",
    album: "xx",
    track_number: 1,
    app_name: "Spotify",
    desktop_entry: "spotify",
    position: 41,
    duration: 128,
    rate: 1,
    volume: 55,
    can_go_next: true,
    can_go_previous: false,
    can_seek: true,
    can_control: true,
    can_play: true,
    can_pause: true,
    can_raise: true,
  },
  {
    type: "media_state",
    id: "mpris.firefox",
    available: true,
    stale: false,
    playing: true,
    title: "A podcast episode",
    artist: "Tiled Topics",
    app_name: "Firefox",
    desktop_entry: "firefox",
    position: 2016,
    duration: 2406,
    rate: 1,
    can_go_next: true,
    can_go_previous: true,
    can_seek: true,
    can_control: true,
    can_play: true,
    can_pause: true,
    can_raise: true,
  },
  // A YouTube live stream in Chrome (#244): Chromium publishes a huge
  // sentinel ``mpris:length`` for live media, which the daemon maps to no
  // ``duration``. So no progress line, the expanded player shows LIVE and
  // hides ±10 s (just prev / play-pause / next), and, as a browser, no volume.
  {
    type: "media_state",
    id: "mpris.chromium.instance4242",
    available: true,
    stale: false,
    playing: true,
    title: "lofi hip hop radio — beats to relax/study to",
    artist: "Lofi Girl",
    app_name: "Google Chrome",
    desktop_entry: "google-chrome",
    rate: 1,
    minimum_rate: 1,
    maximum_rate: 1,
    can_go_next: false,
    can_go_previous: false,
    can_seek: false,
    can_control: true,
    can_play: true,
    can_pause: true,
    can_raise: true,
  },
  // The Firefox row carries no ``volume``: the daemon hides it for browser
  // players (#229). Unknown desktop entry exercises the disc-icon fallback
  // in the art slot, and with no ``duration`` (a live stream) it draws no
  // progress line.
  {
    type: "media_state",
    id: "mpris.mystery",
    available: true,
    stale: false,
    playing: false,
    title: "Stopped",
    artist: "Unknown player",
    desktop_entry: null,
    can_go_next: false,
    can_go_previous: false,
    can_seek: false,
    can_control: true,
    can_play: true,
    can_pause: true,
    can_raise: false,
  },
  // ``CanControl = false`` (#232): a view-only player. The row shows a
  // "view only" tag, the expanded player a banner, and every control is
  // disabled — like the mockup's kiosk player.
  {
    type: "media_state",
    id: "mpris.kiosk",
    available: true,
    stale: false,
    playing: true,
    title: "Lobby loop",
    artist: "Signage",
    app_name: "Kiosk player",
    desktop_entry: null,
    position: 95,
    duration: 600,
    rate: 1,
    volume: 50,
    can_go_next: false,
    can_go_previous: false,
    can_seek: false,
    can_control: false,
    can_play: false,
    can_pause: false,
    can_raise: false,
  },
];

// Backend-free macro demo. Shows two buttons that declare a macro —
// a simple two-step sequence and a longer one with a delay. The client
// renders these the same as any other button (the daemon executes the
// steps), so ``/?demo=macro`` lets you see how they look in the grid.
const MACRO: ServerDeck = {
  type: "deck",
  app: "macro (demo)",
  display_name: "Macro",
  theme: "#a855f7",
  icon: { source: "lucide", name: "list-ordered" },
  jogstrip_enabled: true,
  widgets: [
    {
      id: "launcher-then-run",
      kind: "button",
      label: "Notify then browser",
      icon: { source: "lucide", name: "bell" },
      size: [2, 1],
      action: { key: "ctrl+t" },
      macro: {
        steps: [
          { type: "shell", value: "notify-send 'hello from macro'" },
          { type: "delay", value: "500" },
          { type: "key", value: "ctrl+t" },
        ],
      },
    },
    {
      id: "multi-key",
      kind: "button",
      label: "Multi-key",
      icon: { source: "lucide", name: "keyboard" },
      macro: {
        steps: [
          { type: "key", value: "ctrl+a" },
          { type: "key", value: "ctrl+c" },
        ],
      },
    },
    {
      id: "with-opts",
      kind: "button",
      label: "Keep going on error",
      icon: { source: "lucide", name: "list-checks" },
      macro: {
        continue_on_error: true,
        steps: [
          { type: "key", value: "ctrl+l" },
          { type: "delay", value: "200" },
          { type: "key", value: "super+1" },
          { type: "key", value: "escape" },
        ],
      },
    },
    { id: "open-url", kind: "button", label: "example.com", icon: { source: "lucide", name: "globe" } },
    { id: "tilix", kind: "button", label: "Terminal", icon: { source: "lucide", name: "square-terminal" } },
  ],
};

// -- Showcase fixtures -------------------------------------------------------
// Curated for the public homepage, README screenshots and the gallery:
// icon-forward, few words, real colours. Keep test fixtures above; these may
// change for looks at any time.

// The home launcher, after the shipping decks/default.yaml.
const HOME: ServerDeck = {
  type: "deck",
  app: "home",
  display_name: "Home",
  jogstrip_enabled: true,
  widgets: [
    { id: "code", kind: "button", icon: { source: "lucide", name: "file-code" }, color: "#2e328a", action: { shell: "code" } },
    { id: "firefox", kind: "button", icon: { source: "simple-icons", name: "firefox" }, color: "#b5641d", action: { shell: "firefox" } },
    { id: "obsidian", kind: "button", icon: { source: "simple-icons", name: "obsidian" }, color: "#6d28c8", action: { shell: "obsidian" } },
    { id: "system", kind: "stats", label: "System", metrics: [{ source: "cpu_percent", label: "CPU" }, { source: "mem_percent", label: "MEM" }, { source: "swap_percent", label: "SWAP" }, { source: "disk_percent", label: "DISK" }] },
    { id: "github", kind: "button", icon: { source: "simple-icons", name: "github" }, color: "#000000", action: { url: "https://github.com" } },
    { id: "terminal", kind: "button", icon: { source: "lucide", name: "square-terminal" }, color: "#6b0101", action: { terminal: true } },
    { id: "thunderbird", kind: "button", icon: { source: "simple-icons", name: "thunderbird" }, color: "#0a84ff", action: { shell: "thunderbird" } },
    { id: "lock", kind: "button", icon: { source: "lucide", name: "lock" }, color: "#334155", action: { shell: "loginctl lock-session" } },
  ],
};

// A web app: Gmail's own keyboard shortcuts, matched by window title.
const GMAIL: ServerDeck = {
  type: "deck",
  app: "gmail",
  display_name: "Gmail",
  theme: "#ea4335",
  icon: { source: "simple-icons", name: "gmail" },
  web_app: true,
  jogstrip_enabled: true,
  widgets: [
    { id: "compose", kind: "button", label: "Compose", icon: { source: "lucide", name: "square-pen" }, color: "#a5281b", action: { key: "c" } },
    { id: "archive", kind: "button", label: "Archive", icon: { source: "lucide", name: "archive" }, color: "#1e3a8a", action: { key: "e" } },
    { id: "reply", kind: "button", label: "Reply", icon: { source: "lucide", name: "reply" }, action: { key: "r" } },
    { id: "reply-all", kind: "button", label: "Reply all", icon: { source: "lucide", name: "reply-all" }, action: { key: "a" } },
    { id: "forward", kind: "button", label: "Forward", icon: { source: "lucide", name: "forward" }, action: { key: "f" } },
    { id: "delete", kind: "button", label: "Delete", icon: { source: "lucide", name: "trash-2" }, action: { key: "shift+3" } },
    { id: "newer", kind: "button", label: "Newer", icon: { source: "lucide", name: "chevron-up" }, action: { key: "k" } },
    { id: "older", kind: "button", label: "Older", icon: { source: "lucide", name: "chevron-down" }, action: { key: "j" } },
  ],
};

// A web app: mirrors decks/google-meet.yaml.
const MEET: ServerDeck = {
  type: "deck",
  app: "google-meet",
  display_name: "Google Meet",
  theme: "#00897b",
  icon: { source: "simple-icons", name: "googlemeet" },
  web_app: true,
  jogstrip_enabled: true,
  widgets: [
    { id: "toggle-mic", kind: "button", label: "Mic", icon: { source: "lucide", name: "mic" }, color: "#00897b", size: [2, 1], action: { key: "ctrl+d" } },
    { id: "toggle-camera", kind: "button", label: "Camera", icon: { source: "lucide", name: "video" }, color: "#00695c", size: [2, 1], action: { key: "ctrl+e" } },
    { id: "raise-hand", kind: "button", label: "Raise hand", icon: { source: "lucide", name: "hand" }, action: { key: "ctrl+alt+h" } },
    { id: "toggle-chat", kind: "button", label: "Chat", icon: { source: "lucide", name: "message-square" }, action: { key: "ctrl+alt+c" } },
    { id: "toggle-participants", kind: "button", label: "People", icon: { source: "lucide", name: "users" }, action: { key: "ctrl+alt+p" } },
    { id: "toggle-captions", kind: "button", label: "Captions", icon: { source: "lucide", name: "captions" }, action: { key: "c" } },
  ],
};

// A desktop app whose buttons follow its toolbox (ADR-0015): mirrors
// decks/gimp.yaml, widget for widget, so it reflows (and clips) like the
// shipping deck.
const lucide = (name: string) => ({ source: "lucide", name }) as const;
const GIMP: ServerDeck = {
  type: "deck",
  app: "gimp",
  display_name: "GIMP",
  theme: "#5c5543",
  icon: { source: "simple-icons", name: "gimp" },
  jogstrip_enabled: true,
  widgets: [
    { id: "undo", kind: "button", icon: lucide("undo-2"), color: "#1e3a8a", action: { key: "primary+z" } },
    { id: "redo", kind: "button", icon: lucide("redo-2"), color: "#1e3a8a", action: { key: "primary+y" } },
    { id: "move", kind: "button", label: "Move", icon: lucide("move"), action: { key: "m" }, control: "Move Tool*",
      variants: [{ control: "Alignment Tool*", label: "Align", icon: lucide("align-horizontal-distribute-center"), action: { key: "q" } }] },
    { id: "rect-select", kind: "button", label: "Rect select", icon: lucide("square-dashed"), action: { key: "r" }, control: "Rectangle Select Tool*",
      variants: [{ control: "Ellipse Select Tool*", label: "Ellipse", icon: lucide("circle-dashed"), action: { key: "e" } }] },
    { id: "crop", kind: "button", label: "Crop", icon: lucide("crop"), action: { key: "shift+c" }, control: "Crop Tool*" },
    { id: "paintbrush", kind: "button", label: "Paintbrush", icon: lucide("paintbrush"), action: { key: "p" }, control: "Paintbrush Tool*",
      variants: [
        { control: "Pencil Tool*", label: "Pencil", icon: lucide("pencil"), action: { key: "n" } },
        { control: "Airbrush Tool*", label: "Airbrush", icon: lucide("spray-can"), action: { key: "a" } },
        { control: "Ink Tool*", label: "Ink", icon: lucide("pen-tool"), action: { key: "k" } },
        { control: "MyPaint Brush Tool*", label: "MyPaint", icon: lucide("brush"), action: { key: "y" } },
      ] },
    { id: "eraser", kind: "button", label: "Eraser", icon: lucide("eraser"), action: { key: "shift+e" }, control: "Eraser Tool*" },
    { id: "brush-bigger", kind: "button", label: "Brush +", icon: lucide("circle-plus"), action: { key: "]" } },
    { id: "brush-smaller", kind: "button", label: "Brush −", icon: lucide("circle-minus"), action: { key: "[" } },
    { id: "bucket-fill", kind: "button", label: "Fill", icon: lucide("paint-bucket"), action: { key: "shift+b" }, control: "Bucket Fill Tool*",
      variants: [{ control: "Gradient Tool*", label: "Gradient", icon: lucide("blend"), action: { key: "g" } }] },
    { id: "zoom-in", kind: "button", label: "Zoom in", icon: lucide("zoom-in"), action: { key: "shift+equal" } },
    { id: "zoom-out", kind: "button", label: "Zoom out", icon: lucide("zoom-out"), action: { key: "minus" } },
    { id: "swap-colors", kind: "button", label: "Swap FG/BG", icon: lucide("arrow-left-right"), action: { key: "x" } },
    { id: "default-colors", kind: "button", label: "Default colors", icon: lucide("contrast"), action: { key: "d" } },
    { id: "free-select", kind: "button", label: "Free select", icon: lucide("lasso"), action: { key: "f" }, control: "Free Select Tool*",
      variants: [{ control: "Scissors Select Tool*", label: "Scissors", icon: lucide("scissors"), action: { key: "i" } }] },
    { id: "fuzzy-select", kind: "button", label: "Fuzzy select", icon: lucide("wand-sparkles"), action: { key: "u" }, control: "Fuzzy Select Tool*",
      variants: [{ control: "Select by Color Tool*", label: "By color", icon: lucide("swatch-book"), action: { key: "shift+o" } }] },
    { id: "transform", kind: "button", label: "Transform", icon: lucide("scaling"), action: { key: "shift+t" }, control: "Unified Transform Tool*",
      variants: [
        { control: "Rotate Tool*", label: "Rotate", icon: lucide("rotate-cw"), action: { key: "shift+r" } },
        { control: "Scale Tool*", label: "Scale", icon: lucide("maximize-2"), action: { key: "shift+s" } },
        { control: "Shear Tool*", label: "Shear", icon: lucide("italic"), action: { key: "shift+h" } },
        { control: "Flip Tool*", label: "Flip", icon: lucide("flip-horizontal-2"), action: { key: "shift+f" } },
        { control: "Perspective Tool*", label: "Perspective", icon: lucide("box"), action: { key: "shift+p" } },
        { control: "3D Transform Tool*", label: "3D transform", icon: lucide("rotate-3d"), action: { key: "shift+w" } },
        { control: "Handle Transform Tool*", label: "Handle", icon: lucide("move-diagonal"), action: { key: "shift+l" } },
      ] },
    { id: "warp", kind: "button", label: "Warp", icon: lucide("spline"), action: { key: "w" }, control: "Warp Transform*",
      variants: [{ control: "Cage Transform*", label: "Cage", icon: lucide("vector-square"), action: { key: "shift+g" } }] },
    { id: "clone", kind: "button", label: "Clone", icon: lucide("stamp"), action: { key: "c" }, control: "Clone Tool*",
      variants: [{ control: "Healing Tool*", label: "Heal", icon: lucide("bandage"), action: { key: "h" } }] },
    { id: "smudge", kind: "button", label: "Smudge", icon: lucide("hand"), action: { key: "s" }, control: "Smudge Tool*",
      variants: [
        { control: "Blur / Sharpen Tool*", label: "Blur/sharpen", icon: lucide("droplet"), action: { key: "shift+u" } },
        { control: "Dodge / Burn Tool*", label: "Dodge/burn", icon: lucide("sun-moon"), action: { key: "shift+d" } },
      ] },
    { id: "paths", kind: "button", label: "Paths", icon: lucide("pen-tool"), action: { key: "b" }, control: "Paths Tool*" },
    { id: "text", kind: "button", label: "Text", icon: lucide("type"), action: { key: "t" }, control: "Text Tool*" },
    { id: "color-picker", kind: "button", label: "Picker", icon: lucide("pipette"), action: { key: "o" }, control: "Color Picker Tool*",
      variants: [{ control: "Measure Tool*", label: "Measure", icon: lucide("ruler"), action: { key: "shift+m" } }] },
    { id: "zoom-fit", kind: "button", label: "Fit", icon: lucide("maximize"), action: { key: "primary+shift+j" } },
    { id: "zoom-100", kind: "button", label: "100%", icon: lucide("scan-search"), action: { key: "1" } },
    { id: "hide-docks", kind: "button", label: "Hide docks", icon: lucide("panel-left-close"), action: { key: "tab" } },
    { id: "select-none", kind: "button", label: "Select none", icon: lucide("square-x"), action: { key: "primary+shift+a" } },
    { id: "new-layer", kind: "button", label: "New layer", icon: lucide("layers-plus"), action: { key: "primary+shift+n" } },
    { id: "export", kind: "button", label: "Export", icon: lucide("file-output"), action: { key: "primary+shift+e" } },
  ],
};

/** App-mirrored faces (ADR-0015) to seed per demo, since there's no daemon to
 * read the app. ``?demo=gimp`` has the Paintbrush in use, so its button is
 * lit the way it is next to a real GIMP. */
const DEMO_WIDGET_STATES: Record<string, ServerWidgetState> = {
  gimp: { type: "widget_state", deck: "gimp", widgets: [{ id: "paintbrush", face: 0, active: true }] },
};

/** The ``widget_state`` frame to seed for the current ``?demo=`` page, if any. */
export function getDemoWidgetState(): ServerWidgetState | null {
  if (typeof window === "undefined") return null;
  const name = new URLSearchParams(window.location.search).get("demo");
  return (name && DEMO_WIDGET_STATES[name]) || null;
}

/** Now-playing rows for the ``?demo=media`` showcase: several ordinary
 * players at once, so it reads as "any player" rather than one brand. The
 * Chromium row is a live stream: no ``duration``, so no progress line.
 * Rate ranges are each player's real one (#230): only VLC's expanded player
 * gets speed chips; Rhythmbox and Chromium report a fixed 1/1. */
export const SHOWCASE_MEDIA_STATES: MediaState[] = [
  { type: "media_state", id: "mpris.spotify", available: true, stale: false, playing: true, title: "Open Roads", artist: "The Long Weekend", app_name: "Spotify", desktop_entry: "spotify", position: 83, duration: 245, rate: 1, volume: 60, can_go_next: true, can_go_previous: true, can_seek: true, can_control: true, can_play: true, can_pause: true, can_raise: true },
  { type: "media_state", id: "mpris.rhythmbox", available: true, stale: false, playing: false, title: "Night Drive", artist: "Lumen Park", app_name: "Rhythmbox", desktop_entry: "rhythmbox", position: 190, duration: 274, rate: 1, minimum_rate: 1, maximum_rate: 1, volume: 80, can_go_next: true, can_go_previous: true, can_seek: true, can_control: true, can_play: true, can_pause: true, can_raise: true },
  { type: "media_state", id: "mpris.firefox", available: true, stale: false, playing: false, title: "Ep. 112 — Small tools", artist: "Builder Radio", app_name: "Firefox", desktop_entry: "firefox", position: 2016, duration: 2406, rate: 1, can_go_next: true, can_go_previous: true, can_seek: true, can_control: true, can_play: true, can_pause: true, can_raise: true },
  { type: "media_state", id: "mpris.vlc", available: true, stale: false, playing: false, title: "Fourier series", artist: "Signals and Systems, lecture 4", app_name: "VLC media player", desktop_entry: "vlc", position: 640, duration: 3010, rate: 1.5, minimum_rate: 0.032, maximum_rate: 32, volume: 45, can_go_next: false, can_go_previous: false, can_seek: true, can_control: true, can_play: true, can_pause: true, can_raise: true },
  { type: "media_state", id: "mpris.audacity", available: true, stale: false, playing: false, title: "Interview, take 3", artist: "Audacity", app_name: "Audacity", desktop_entry: "audacity", position: 12, duration: 600, rate: 1, can_go_next: false, can_go_previous: false, can_seek: false, can_control: true, can_play: true, can_pause: true },
  { type: "media_state", id: "mpris.chromium", available: true, stale: false, playing: false, title: "Rain on a tin roof", artist: "Ambient Sounds", app_name: "Chromium", desktop_entry: "chromium", minimum_rate: 1, maximum_rate: 1, can_go_next: true, can_go_previous: true, can_seek: true, can_control: true, can_play: true, can_pause: true },
];

// ``source: desktop`` (issue #187, opt-in): host app icons mixed with Lucide
// glyphs and Simple Icons logos. With no daemon, the app icons come from the
// fixture SVGs in ``public/demo-app-icons/``. The badge uses one too.
const APPS: ServerDeck = {
  type: "deck",
  app: "apps (demo)",
  display_name: "Tilix",
  icon: { source: "desktop", name: "com.gexperts.Tilix" },
  jogstrip_enabled: true,
  widgets: [
    { id: "tilix", kind: "button", label: "Tilix", icon: { source: "desktop", name: "com.gexperts.Tilix" } },
    { id: "console", kind: "button", label: "Console", icon: { source: "desktop", name: "org.gnome.Console" } },
    { id: "files", kind: "button", label: "Files", icon: { source: "desktop", name: "org.gnome.Nautilus" } },
    { id: "gimp", kind: "button", label: "GIMP", icon: { source: "desktop", name: "org.gimp.GIMP" } },
    { id: "github", kind: "button", label: "GitHub", icon: { source: "simple-icons", name: "github" } },
    { id: "spotify", kind: "button", label: "Spotify", icon: { source: "desktop", name: "com.spotify.Client" }, color: "#14532d" },
    { id: "slack", kind: "button", label: "Slack", icon: { source: "desktop", name: "com.slack.Slack" } },
    { id: "youtube", kind: "button", label: "YouTube", icon: { source: "simple-icons", name: "youtube" }, color: "#7f1d1d" },
    { id: "keepass", kind: "button", label: "KeePassXC", icon: { source: "desktop", name: "org.keepassxc.KeePassXC" }, color: "#1e3a8a" },
    { id: "settings", kind: "button", label: "Settings", icon: { source: "desktop", name: "org.gnome.Settings" } },
    { id: "screenshot", kind: "button", label: "Screenshot", icon: { source: "lucide", name: "camera" } },
    { id: "lock", kind: "button", label: "Lock", icon: { source: "lucide", name: "lock" }, color: "#7f1d1d" },
  ],
};

const DEMOS: Record<string, ServerDeck> = {
  firefox: FIREFOX,
  youtube: YOUTUBE,
  default: DEFAULT,
  showcase: SHOWCASE,
  meter: METER,
  vlc: VLC,
  mpris: MPRIS,
  macro: MACRO,
  home: HOME,
  gmail: GMAIL,
  meet: MEET,
  gimp: GIMP,
  apps: APPS,
};

type DemoView = "deck" | "trackpad" | "settings" | "nowplaying" | "editor";

// Demo names that open a chrome *view* (settings / trackpad) rather than a
// bare deck. They render over a base fixture so the socket stays disabled
// and the app chrome (badge, status) has real context behind the panel.
// ``mpris`` opens the now-playing view with the MPRIS fixture as the
// base, so the per-row cell renders with seeded rows on first paint —
// the deck file the real daemon would push.
const DEMO_VIEWS: Record<string, DemoView> = {
  settings: "settings",
  trackpad: "trackpad",
  mpris: "nowplaying",
  media: "nowplaying",
  "media-player": "nowplaying",
  editor: "editor",
};
const VIEW_DEMO_BASE = VLC;
const VIEW_DEMO_BASE_FOR: Record<string, ServerDeck> = {
  mpris: MPRIS,
  media: MPRIS,
  "media-player": MPRIS,
  editor: HOME,
};

/** The demo fixtures, keyed by name — for the gallery and Ladle stories. */
export const DEMO_DECKS = DEMOS;

/** Names of the available demo pages, for the demo gallery selector — the
 * deck fixtures plus the settings / trackpad / editor view demos. */
export const DEMO_NAMES = [...new Set([...Object.keys(DEMOS), ...Object.keys(DEMO_VIEWS)])];

/** Returns the demo deck named by the ``?demo=`` URL param, or ``null``
 * when the param is absent/unknown (normal daemon-backed operation). A view
 * demo (``settings`` / ``trackpad``) renders over a shared base fixture;
 * ``mpris`` opens the now-playing view with the MPRIS fixture as the
 * base so the per-row cell has a backing widget. */
export function getDemoDeck(): ServerDeck | null {
  if (typeof window === "undefined") return null;
  const name = new URLSearchParams(window.location.search).get("demo");
  if (!name) return null;
  if (name in DEMO_VIEWS) {
    return VIEW_DEMO_BASE_FOR[name] ?? VIEW_DEMO_BASE;
  }
  return DEMOS[name] ?? null;
}

/** The initial chrome view for the current ``?demo=`` param — ``settings`` or
 * ``trackpad`` for the view demos, otherwise ``deck``. */
export function getDemoView(): DemoView {
  if (typeof window === "undefined") return "deck";
  const name = new URLSearchParams(window.location.search).get("demo");
  return (name && DEMO_VIEWS[name]) || "deck";
}

/** Mock deck list for the editor demo — the same shape as GET /decks
 * returns. Passed to the Editor component when in demo mode so the deck
 * picker renders with sample entries. */
export const EDITOR_DEMO_DECKS = [
  {
    id: "home",
    match: ["default"],
    display_name: "Home",
    widgets: HOME.widgets,
  },
  {
    id: "gmail",
    match: ["title:*Gmail*"],
    display_name: "Gmail",
    theme: GMAIL.theme,
    icon: GMAIL.icon,
    widgets: GMAIL.widgets,
  },
  {
    id: "firefox",
    match: ["firefox", "Firefox", "firefox-esr"],
    display_name: "Firefox",
    widgets: FIREFOX.widgets,
  },
  {
    id: "youtube",
    match: ["firefox", "title:YouTube"],
    display_name: "YouTube",
    widgets: YOUTUBE.widgets,
  },
  {
    id: "default",
    match: ["default"],
    widgets: DEFAULT.widgets,
  },
  {
    id: "meter",
    match: ["meter"],
    display_name: "System meters",
    widgets: METER.widgets,
  },
  {
    id: "editor",
    match: ["editor"],
    display_name: "Deck Editor",
    widgets: [],
  },
];

/** The one showcase player ``?demo=media-player`` seeds, playing. Alone, it
 * opens straight into the full-screen player (#225), so the homepage can show
 * that view next to the ``media`` list. VLC has the most to show there: a
 * real rate range (speed chips), its own volume, seeking. */
const SHOWCASE_PLAYER_ID = "mpris.vlc";

/** The MPRIS rows to seed for the current ``?demo=`` page: the curated
 * showcase rows for ``media``, just one of them for ``media-player``, the
 * test fixture rows otherwise. */
export function getDemoMediaStates(): MediaState[] {
  if (typeof window === "undefined") return MPRIS_DEMO_STATES;
  const name = new URLSearchParams(window.location.search).get("demo");
  if (name === "media") return SHOWCASE_MEDIA_STATES;
  if (name === "media-player") {
    return SHOWCASE_MEDIA_STATES.filter((s) => s.id === SHOWCASE_PLAYER_ID).map((s) => ({ ...s, playing: true }));
  }
  return MPRIS_DEMO_STATES;
}
