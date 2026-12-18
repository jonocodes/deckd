import { afterEach, describe, expect, it } from "vitest";
import { getDemoDeck, getDemoMediaStates, getDemoView, getDemoWidgetState, SHOWCASE_MEDIA_STATES } from "./demo";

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
