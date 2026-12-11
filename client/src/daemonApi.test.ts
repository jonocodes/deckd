/** Editor helpers for the daemon's #214 endpoints: key names and "Try it". */
import { afterEach, describe, expect, it, vi } from "vitest";
import { keySuggestions, tryAction, unknownKeyTokens } from "./daemonApi";
import type { KeyNames } from "./daemonApi";

const NAMES: KeyNames = {
  modifiers: ["ctrl", "shift", "alt", "super"],
  keys: ["a", "f", "f1", "f11", "space", "left", "escape"],
};

describe("unknownKeyTokens", () => {
  it("matches the daemon's parser: modifiers first, main key last, any case", () => {
    expect(unknownKeyTokens("ctrl+shift+a", NAMES)).toEqual([]);
    expect(unknownKeyTokens("Space", NAMES)).toEqual([]);
    expect(unknownKeyTokens(" ctrl + f ", NAMES)).toEqual([]);
    expect(unknownKeyTokens("ctrl+mute", NAMES)).toEqual(["mute"]);
    expect(unknownKeyTokens("hyper+a", NAMES)).toEqual(["hyper"]);
    // A modifier alone is a valid main key (the parser accepts it).
    expect(unknownKeyTokens("shift", NAMES)).toEqual([]);
    // A modifier slot only takes modifiers.
    expect(unknownKeyTokens("a+f", NAMES)).toEqual(["a"]);
  });

  it("flags a trailing '+' as an empty key", () => {
    expect(unknownKeyTokens("ctrl+", NAMES)).toEqual([""]);
  });
});

describe("keySuggestions", () => {
  it("completes the token being typed, keeping what came before", () => {
    expect(keySuggestions("ctrl+f", NAMES)).toEqual(["ctrl+f", "ctrl+f1", "ctrl+f11"]);
  });

  it("offers modifiers and keys for an empty token", () => {
    const all = keySuggestions("ctrl+", NAMES);
    expect(all).toContain("ctrl+shift");
    expect(all).toContain("ctrl+space");
    expect(all).not.toContain("ctrl+ctrl");
  });

  it("returns nothing without names", () => {
    expect(keySuggestions("ctrl+f", null)).toEqual([]);
  });
});

describe("tryAction", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  it("posts the action with the stored password", async () => {
    window.localStorage.setItem("deckd.password", "pw");
    const fetchSpy = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ ok: true }) });
    vi.stubGlobal("fetch", fetchSpy);
    expect(await tryAction({ key: "space" })).toEqual({ ok: true });
    const [url, init] = fetchSpy.mock.calls[0] as [string, RequestInit];
    expect(url).toMatch(/\/actions\/try$/);
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({ action: { key: "space" } });
    expect((init.headers as Record<string, string>)["X-Deckd-Password"]).toBe("pw");
  });

  it("returns the daemon's error message", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
      ok: false,
      status: 423,
      json: async () => ({ ok: false, error: "the desktop is locked" }),
    }));
    expect(await tryAction({ key: "space" })).toEqual({ ok: false, error: "the desktop is locked" });
  });

  it("reports an unreachable daemon", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    expect(await tryAction({ key: "space" })).toEqual({ ok: false, error: "Couldn't reach deckd" });
  });
});
