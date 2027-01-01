/* In-browser stand-in for the daemon: emits real ``ServerMessage``s into the
 * same reducer the socket feeds, so everything downstream is the real UI.
 * Kept deterministic (fixed tick dt, no wall clock / RNG) so it can serve as a
 * test fixture. */
import { DEMO_DECKS, MEDIA_DEMO_STATES, METER_DEMO_SEEDS, MPRIS_DEMO_STATES } from "../demo";
import { meterSources } from "../meter-store";
import { wireDeckToServer } from "../protocol";
import type {
  ClientMessage,
  Icon,
  MediaState,
  ServerChromeMedia,
  ServerDeck,
  ServerMessage,
  ServerWidgetUpdate,
} from "../protocol";

type AppFrame = ServerDeck | MediaState | ServerWidgetUpdate | ServerChromeMedia;

interface VirtualApp {
  readonly id: string;
  readonly windowLabel: string;
  readonly icon: Icon | null;
  deck(): ServerDeck;
  /** Frames to (re)establish this app's state — emitted at start and on focus. */
  initialFrames(): AppFrame[];
  tick(dt: number): AppFrame[];
  handle(msg: ClientMessage): AppFrame[];
}

function clamp(value: number, lo: number, hi: number): number {
  return Math.min(hi, Math.max(lo, value));
}

const MUSIC_MEDIA_ID = "music-media";

// Skip the duplicate VLC entry and live streams that cannot be seeked.
type Track = MediaState & { duration: number };
const TRACKS = [...MEDIA_DEMO_STATES, ...MPRIS_DEMO_STATES].filter(
  (track, i, all): track is Track =>
    !!track.duration && all.findIndex((other) => other.title === track.title) === i,
);

// Oscillate around the fixture value in one-second steps.
function reading(seed: number, seconds: number): number {
  const step = (seconds + 5) % 20;
  return clamp(seed + 5 - Math.abs(10 - step), 0, 100);
}

class MusicApp implements VirtualApp {
  readonly id = "music";
  readonly windowLabel = "Music";
  readonly icon: Icon = { source: "lucide", name: "music" };

  private index = 0;
  private position = this.track.position ?? 0;
  private playing = this.track.playing ?? false;
  private volume = this.track.volume ?? 0;
  private rate = this.track.rate ?? 1;
  private lastPlaying = this.playing;

  private get track(): Track {
    return TRACKS[this.index];
  }

  deck(): ServerDeck {
    return {
      type: "deck",
      app: "Music",
      display_name: "Music",
      theme: "#22c55e",
      icon: this.icon,
      jogstrip_enabled: true,
      widgets: [
        {
          id: MUSIC_MEDIA_ID,
          kind: "media",
          label: "Now playing",
          size: [4, 2],
          controls: ["play", "previous", "next", "volume", "position", "speed"],
          media_http: {},
        },
      ],
    };
  }

  initialFrames(): AppFrame[] {
    this.lastPlaying = this.playing;
    return [this.mediaFrame(), this.chromeFrame()];
  }

  tick(dt: number): AppFrame[] {
    if (!this.playing) return [];
    this.position += dt * this.rate;
    if (this.position >= this.track.duration) this.next();
    return [this.mediaFrame()];
  }

  handle(msg: ClientMessage): AppFrame[] {
    if (msg.type === "press") {
      if (msg.id === MUSIC_MEDIA_ID) return this.togglePlay();
      if (msg.id === `${MUSIC_MEDIA_ID}:previous`) return this.previous();
      if (msg.id === `${MUSIC_MEDIA_ID}:next`) { this.next(); return [this.mediaFrame()]; }
      return [];
    }
    if (msg.type === "media_command") {
      if (msg.value == null) return [];
      if (msg.command === "seek") this.position = clamp(msg.value, 0, this.track.duration);
      else if (msg.command === "volume") this.volume = clamp(msg.value, 0, 100);
      else if (msg.command === "rate") this.rate = Math.max(0.25, msg.value);
      else return [];
      return [this.mediaFrame()];
    }
    return [];
  }

  private togglePlay(): AppFrame[] {
    this.playing = !this.playing;
    const frames: AppFrame[] = [this.mediaFrame()];
    if (this.playing !== this.lastPlaying) {
      this.lastPlaying = this.playing;
      frames.push(this.chromeFrame());
    }
    return frames;
  }

  private previous(): AppFrame[] {
    if (this.position > 3) this.position = 0;
    else {
      this.index = (this.index - 1 + TRACKS.length) % TRACKS.length;
      this.position = 0;
    }
    return [this.mediaFrame()];
  }

  private next(): void {
    this.index = (this.index + 1) % TRACKS.length;
    this.position = 0;
  }

  private mediaFrame(): MediaState {
    return {
      type: "media_state",
      id: MUSIC_MEDIA_ID,
      available: true,
      stale: false,
      playing: this.playing,
      position: Math.floor(this.position),
      duration: this.track.duration,
      volume: this.volume,
      rate: this.rate,
      title: this.track.title,
      artist: this.track.artist,
      album: this.track.album,
    };
  }

  private chromeFrame(): ServerChromeMedia {
    return {
      type: "chrome_media",
      available: true,
      playing: this.playing,
      playing_count: this.playing ? 1 : 0,
      supported: true,
    };
  }
}

class LightsApp implements VirtualApp {
  readonly id = "lights";
  readonly windowLabel = "Lights";
  readonly icon: Icon = { source: "lucide", name: "lightbulb" };

  private brightness = METER_DEMO_SEEDS.brightness.value;
  private elapsed = 0;
  private manual = false;

  deck(): ServerDeck {
    return {
      type: "deck",
      app: "Lights",
      display_name: "Lights",
      theme: "#f59e0b",
      icon: this.icon,
      jogstrip_enabled: true,
      widgets: [
        { id: "brightness", kind: "meter", label: "Brightness", icon: { source: "lucide", name: "sun" }, source: "brightness", min: 0, max: 100, size: [4, 1] },
        { id: "brighter", kind: "button", label: "Brighter", icon: { source: "lucide", name: "plus" } },
        { id: "dimmer", kind: "button", label: "Dimmer", icon: { source: "lucide", name: "minus" } },
        { id: "warm", kind: "button", label: "Warm", icon: { source: "lucide", name: "flame" }, color: "#b45309" },
        { id: "cool", kind: "button", label: "Cool", icon: { source: "lucide", name: "snowflake" }, color: "#1e3a8a" },
        { id: "off", kind: "button", label: "Off", icon: { source: "lucide", name: "power" }, color: "#7f1d1d" },
      ],
    };
  }

  initialFrames(): AppFrame[] {
    return [this.frame()];
  }

  tick(dt: number): AppFrame[] {
    if (this.manual) return [];
    this.elapsed += dt;
    if (!Number.isInteger(this.elapsed)) return [];
    this.brightness = reading(METER_DEMO_SEEDS.brightness.value, this.elapsed);
    return [this.frame()];
  }

  handle(msg: ClientMessage): AppFrame[] {
    if (msg.type !== "press") return [];
    if (msg.id === "brighter") this.brightness = clamp(this.brightness + 10, 0, 100);
    else if (msg.id === "dimmer") this.brightness = clamp(this.brightness - 10, 0, 100);
    else if (msg.id === "off") this.brightness = 0;
    else return []; // warm / cool: colour presets, no brightness change
    this.manual = true;
    return [this.frame()];
  }

  private frame(): ServerWidgetUpdate {
    return { type: "widget_update", id: "brightness", source: "brightness", value: this.brightness, unit: METER_DEMO_SEEDS.brightness.unit };
  }
}

class BrowserApp implements VirtualApp {
  readonly id = "browser";
  readonly windowLabel = "Firefox";
  readonly icon = DEMO_DECKS.firefox.icon ?? null;

  deck(): ServerDeck {
    return {
      ...DEMO_DECKS.firefox,
      app: "Firefox",
      widgets: DEMO_DECKS.firefox.widgets.filter((w) => w.id !== "new-window" && w.id !== "focus-url"),
    };
  }

  initialFrames(): AppFrame[] {
    return [];
  }

  tick(): AppFrame[] {
    return [];
  }

  handle(): AppFrame[] {
    return [];
  }
}

const TICK_MS = 250;
const TICK_DT = TICK_MS / 1000;

export class MockDaemon {
  private apps: VirtualApp[];
  // MRU, like the daemon's running-windows list; the front is the focused app.
  private order: string[];
  private timer: ReturnType<typeof setInterval> | null = null;

  constructor(
    private emit: (msg: ServerMessage) => void,
    private fixture?: ServerMessage[],
  ) {
    this.apps = fixture ? [] : [new MusicApp(), new LightsApp(), new BrowserApp()];
    this.order = this.apps.map((a) => a.id);
  }

  private get current(): VirtualApp {
    return this.byId(this.order[0]);
  }

  private byId(id: string): VirtualApp {
    const app = this.apps.find((a) => a.id === id);
    if (!app) throw new Error(`unknown virtual app: ${id}`);
    return app;
  }

  start(): void {
    if (this.fixture) {
      this.fixture.forEach(this.emit);
      this.startMeters(this.fixture);
      return;
    }
    // Seed every app's state, not just the focused one, so a background app
    // (the music player) is already live the moment you switch to it.
    this.showDeck(this.apps);
    this.timer = setInterval(() => {
      for (const app of this.apps) app.tick(TICK_DT).forEach((f) => this.emit(f));
    }, TICK_MS);
  }

  private startMeters(fixture: ServerMessage[]): void {
    const deck = fixture.find((frame) => frame.type === "deck");
    if (!deck) return;
    const sources = meterSources(wireDeckToServer(deck));
    const meters = fixture.filter(
      (frame): frame is ServerWidgetUpdate => frame.type === "widget_update" && sources.has(frame.source),
    );
    if (!meters.length) return;
    let seconds = 0;
    this.timer = setInterval(() => {
      seconds++;
      for (const frame of meters) this.emit({ ...frame, value: reading(frame.value, seconds) });
    }, 1000);
  }

  stop(): void {
    if (this.timer !== null) {
      clearInterval(this.timer);
      this.timer = null;
    }
  }

  send(msg: ClientMessage): void {
    if (this.fixture) return;
    if (msg.type === "raise_window") {
      this.focus(msg.window_id);
      return;
    }
    if (msg.type === "clear_view") {
      this.emit(this.current.deck());
      return;
    }
    // The client renders chrome views itself here; there is no view deck to push.
    if (msg.type === "select_view") return;
    this.current.handle(msg).forEach((f) => this.emit(f));
  }

  private focus(id: string): void {
    if (!this.apps.some((a) => a.id === id)) return;
    this.order = [id, ...this.order.filter((x) => x !== id)];
    this.showDeck([this.current]);
  }

  private showDeck(apps: VirtualApp[]): void {
    this.emit(this.current.deck());
    for (const app of apps) app.initialFrames().forEach((frame) => this.emit(frame));
    const windows = this.order.map((id) => {
      const app = this.byId(id);
      return { window_id: app.id, label: app.windowLabel, icon: app.icon };
    });
    this.emit({ type: "running_windows", windows });
  }
}
