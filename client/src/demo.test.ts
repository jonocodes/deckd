import { afterEach, describe, expect, it } from "vitest";
import { EMPTY_CLIENT_STATE, seedClientState } from "./client-state";
import { getDemoDeck, getDemoMediaStates, getDemoMessages, getDemoView, getDemoWidgetState, SHOWCASE_MEDIA_STATES } from "./demo";

const at = (search: string) => window.history.replaceState(null, "", `/${search}`);

describe("now-playing demos (homepage media section)", () => {
  afterEach(() => at(""));

  it("?demo=media seeds every showcase player for the list", () => {
    at("?demo=media");
    expect(getDemoView()).toBe("nowplaying");
    expect(getDemoMediaStates()).toEqual(SHOWCASE_MEDIA_STATES);
  });

  it("?demo=media-player seeds one playing player, so it opens full screen", () => {
    at("?demo=media-player");
    expect(getDemoView()).toBe("nowplaying");
    expect(getDemoDeck()).not.toBeNull();
    const states = getDemoMediaStates();
    expect(states).toHaveLength(1);
    expect(states[0]).toMatchObject({ id: "mpris.vlc", playing: true });
    // The list fixture is untouched: VLC sits paused there.
    expect(SHOWCASE_MEDIA_STATES.find((s) => s.id === "mpris.vlc")?.playing).toBe(false);
  });
});

describe("GIMP demo (homepage hero)", () => {
  afterEach(() => at(""));

  it("?demo=gimp shows the GIMP deck with the Paintbrush lit", () => {
    at("?demo=gimp");
    const deck = getDemoDeck();
    expect(deck?.app).toBe("gimp");
    const state = getDemoWidgetState();
    // Keyed to the deck on screen, or the client would ignore it.
    expect(state?.deck).toBe(deck?.app);
    expect(state?.widgets).toEqual([{ id: "paintbrush", face: 0, active: true }]);
    expect(deck?.widgets.find((w) => w.id === "paintbrush")?.control).toBeTruthy();
  });

  it("other demos seed no app state", () => {
    at("?demo=gmail");
    expect(getDemoWidgetState()).toBeNull();
  });
});

describe("demo frames (what the app seeds its state from)", () => {
  afterEach(() => at(""));

  it("outside demo mode there are none", () => {
    expect(getDemoMessages()).toEqual([]);
  });

  it("?demo=gimp seeds the deck, its app state, players and meter readings", () => {
    at("?demo=gimp");
    const state = seedClientState(EMPTY_CLIENT_STATE, getDemoMessages(), 0);
    expect(state.deck?.app).toBe("gimp");
    expect(state.widgetFaces?.deck).toBe("gimp");
    expect(Object.keys(state.mediaStates).length).toBeGreaterThan(0);
    expect(state.meterReadings.cpu_percent?.stale).toBe(false);
  });
});
