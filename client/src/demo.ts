import type { MediaState, ServerDeck, ServerMessage, ServerWidgetState, ServerWidgetUpdate } from "./protocol";

/** ``?demo=<name>`` fixtures: the app renders one and skips the WebSocket, so it runs without a daemon. */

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

// Mirrors decks/youtube.yaml.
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

// Both icon renderers plus an unknown icon, to show the missing placeholder.
const SHOWCASE: ServerDeck = {
  type: "deck",
  app: "showcase (demo)",
  display_name: "Showcase",
  // Themed without an icon, to exercise the no-icon themed-badge path.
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

// Keyed by source. The mock daemon starts from these readings.
export const METER_DEMO_SEEDS: Record<string, { value: number; unit: string }> = {
  brightness: { value: 60, unit: "%" },
  cpu_percent: { value: 58, unit: "%" },
  mem_percent: { value: 41, unit: "%" },
  swap_percent: { value: 12, unit: "%" },
  disk_percent: { value: 72, unit: "%" },
};

// Mirrors decks/vlc.yaml.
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

// Mirrors decks/mpris.yaml. Rows render in media-store insertion order.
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

/** Mixed playback states and capabilities, so the art fallback and capability gating all render. */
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
    // VLC's real MPRIS rate range, so its expanded player shows every speed chip.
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
  // A live stream: Chromium publishes a huge sentinel ``mpris:length`` for
  // live media, which the daemon maps to no ``duration``.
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
  // Unknown desktop entry: exercises the art slot's disc-icon fallback.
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
  // ``CanControl = false``: a view-only player.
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

// Showcase fixtures for the homepage, README screenshots and the gallery.
// Keep test fixtures above; these may change for looks at any time.

// Mirrors decks/default.yaml.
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

// Mirrors decks/google-meet.yaml.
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

// Mirrors decks/gimp.yaml widget for widget, so it reflows (and clips) like the shipping deck.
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

const DEMO_WIDGET_STATES: Record<string, ServerWidgetState> = {
  gimp: { type: "widget_state", deck: "gimp", widgets: [{ id: "paintbrush", face: 0, active: true }] },
};

export function getDemoWidgetState(): ServerWidgetState | null {
  if (typeof window === "undefined") return null;
  const name = new URLSearchParams(window.location.search).get("demo");
  return (name && DEMO_WIDGET_STATES[name]) || null;
}

/** Several ordinary players, so ``?demo=media`` reads as "any player" rather than one brand. */
export const SHOWCASE_MEDIA_STATES: MediaState[] = [
  { type: "media_state", id: "mpris.spotify", available: true, stale: false, playing: true, title: "Open Roads", artist: "The Long Weekend", app_name: "Spotify", desktop_entry: "spotify", position: 83, duration: 245, rate: 1, volume: 60, can_go_next: true, can_go_previous: true, can_seek: true, can_control: true, can_play: true, can_pause: true, can_raise: true },
  { type: "media_state", id: "mpris.rhythmbox", available: true, stale: false, playing: false, title: "Night Drive", artist: "Lumen Park", app_name: "Rhythmbox", desktop_entry: "rhythmbox", position: 190, duration: 274, rate: 1, minimum_rate: 1, maximum_rate: 1, volume: 80, can_go_next: true, can_go_previous: true, can_seek: true, can_control: true, can_play: true, can_pause: true, can_raise: true },
  { type: "media_state", id: "mpris.firefox", available: true, stale: false, playing: false, title: "Ep. 112 — Small tools", artist: "Builder Radio", app_name: "Firefox", desktop_entry: "firefox", position: 2016, duration: 2406, rate: 1, can_go_next: true, can_go_previous: true, can_seek: true, can_control: true, can_play: true, can_pause: true, can_raise: true },
  { type: "media_state", id: "mpris.vlc", available: true, stale: false, playing: false, title: "Fourier series", artist: "Signals and Systems, lecture 4", app_name: "VLC media player", desktop_entry: "vlc", position: 640, duration: 3010, rate: 1.5, minimum_rate: 0.032, maximum_rate: 32, volume: 45, can_go_next: false, can_go_previous: false, can_seek: true, can_control: true, can_play: true, can_pause: true, can_raise: true },
  { type: "media_state", id: "mpris.audacity", available: true, stale: false, playing: false, title: "Interview, take 3", artist: "Audacity", app_name: "Audacity", desktop_entry: "audacity", position: 12, duration: 600, rate: 1, can_go_next: false, can_go_previous: false, can_seek: false, can_control: true, can_play: true, can_pause: true },
  { type: "media_state", id: "mpris.chromium", available: true, stale: false, playing: false, title: "Rain on a tin roof", artist: "Ambient Sounds", app_name: "Chromium", desktop_entry: "chromium", minimum_rate: 1, maximum_rate: 1, can_go_next: true, can_go_previous: true, can_seek: true, can_control: true, can_play: true, can_pause: true },
];

// With no daemon, ``source: desktop`` icons come from ``public/demo-app-icons/``.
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

// Demos that open a chrome view render over a base deck, so the badge and
// status have real context behind the panel.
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

export const DEMO_DECKS = DEMOS;

export const DEMO_NAMES = [...new Set([...Object.keys(DEMOS), ...Object.keys(DEMO_VIEWS)])];

export function getDemoDeck(): ServerDeck | null {
  if (typeof window === "undefined") return null;
  const name = new URLSearchParams(window.location.search).get("demo");
  if (!name) return null;
  if (name in DEMO_VIEWS) {
    return VIEW_DEMO_BASE_FOR[name] ?? VIEW_DEMO_BASE;
  }
  return DEMOS[name] ?? null;
}

export function getDemoView(): DemoView {
  if (typeof window === "undefined") return "deck";
  const name = new URLSearchParams(window.location.search).get("demo");
  return (name && DEMO_VIEWS[name]) || "deck";
}

/** Same shape as GET /decks returns. */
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

/** Seeded alone, a single player opens straight into the full-screen player. */
const SHOWCASE_PLAYER_ID = "mpris.vlc";

export function getDemoMediaStates(): MediaState[] {
  if (typeof window === "undefined") return MPRIS_DEMO_STATES;
  const name = new URLSearchParams(window.location.search).get("demo");
  if (name === "media") return SHOWCASE_MEDIA_STATES;
  if (name === "media-player") {
    return SHOWCASE_MEDIA_STATES.filter((s) => s.id === SHOWCASE_PLAYER_ID).map((s) => ({ ...s, playing: true }));
  }
  return MPRIS_DEMO_STATES;
}

/** What a daemon would push for this ``?demo=`` page; empty outside demo mode. */
export function getDemoMessages(): ServerMessage[] {
  const deck = getDemoDeck();
  if (!deck) return [];
  const widgetState = getDemoWidgetState();
  const meters: ServerWidgetUpdate[] = Object.entries(METER_DEMO_SEEDS).map(([source, seed]) => ({
    type: "widget_update",
    id: source,
    source,
    value: seed.value,
    unit: seed.unit,
  }));
  return [
    deck,
    ...(widgetState ? [widgetState] : []),
    ...MEDIA_DEMO_STATES,
    ...getDemoMediaStates(),
    ...meters,
  ];
}
