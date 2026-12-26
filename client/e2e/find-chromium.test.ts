import { describe, expect, it } from "vitest";

import { pickChromium } from "./find-chromium.mjs";

const EXPECTED = "149.0.7827.55";
const store = (hash: string) => `/nix/store/${hash}-playwright-chromium/chrome-linux64/chrome`;

describe("pickChromium", () => {
  it("returns undefined without store copies", () => {
    expect(pickChromium([], EXPECTED)).toBeUndefined();
  });

  it("prefers the exact match regardless of store hash order", () => {
    const copies = [
      { path: store("aaa"), version: "141.0.7390.37" },
      { path: store("bbb"), version: EXPECTED },
      { path: store("ccc"), version: "159.0.8154.6" },
    ];
    expect(pickChromium(copies, EXPECTED)).toEqual({ path: store("bbb") });
    expect(pickChromium([...copies].reverse(), EXPECTED)).toEqual({ path: store("bbb") });
  });

  it("accepts the expected branch with a different patch silently", () => {
    const copies = [
      { path: store("aaa"), version: "141.0.7390.37" },
      { path: store("bbb"), version: "149.0.7827.0" },
    ];
    expect(pickChromium(copies, EXPECTED)).toEqual({ path: store("bbb") });
  });

  it("falls back to the closest version and warns with expected and chosen", () => {
    const pick = pickChromium(
      [
        { path: store("aaa"), version: "159.0.8154.6" },
        { path: store("bbb"), version: "141.0.7390.37" },
      ],
      EXPECTED,
    );
    expect(pick?.path).toBe(store("bbb"));
    expect(pick?.warning).toContain(`expects Chromium ${EXPECTED}`);
    expect(pick?.warning).toContain(`using 141.0.7390.37 at ${store("bbb")}`);
  });

  it("ranks a shared major above a nearer-looking build number", () => {
    const pick = pickChromium(
      [
        { path: store("aaa"), version: "150.0.7827.55" },
        { path: store("bbb"), version: "149.0.7000.1" },
      ],
      EXPECTED,
    );
    expect(pick?.path).toBe(store("bbb"));
    expect(pick?.warning).toBeDefined();
  });

  it("breaks an equal-distance tie toward the newer build", () => {
    const pick = pickChromium(
      [
        { path: store("aaa"), version: "147.0.1.1" },
        { path: store("bbb"), version: "151.0.1.1" },
      ],
      EXPECTED,
    );
    expect(pick?.path).toBe(store("bbb"));
  });

  it("uses a copy of unknown version only as a last resort", () => {
    const known = { path: store("bbb"), version: "120.0.1.1" };
    const unknown = { path: store("aaa"), version: null };
    expect(pickChromium([unknown, known], EXPECTED)?.path).toBe(store("bbb"));
    const pick = pickChromium([unknown], EXPECTED);
    expect(pick?.path).toBe(store("aaa"));
    expect(pick?.warning).toContain("unknown version");
  });

  it("is deterministic by path when versions tie", () => {
    const copies = [
      { path: store("zzz"), version: "141.0.7390.37" },
      { path: store("aaa"), version: "141.0.7390.37" },
    ];
    expect(pickChromium(copies, EXPECTED)?.path).toBe(store("aaa"));
    expect(pickChromium([...copies].reverse(), EXPECTED)?.path).toBe(store("aaa"));
  });

  it("still picks deterministically when Playwright's version is unknown", () => {
    const pick = pickChromium(
      [
        { path: store("aaa"), version: "141.0.7390.37" },
        { path: store("bbb"), version: "159.0.8154.6" },
      ],
      null,
    );
    expect(pick?.path).toBe(store("bbb"));
    expect(pick?.warning).toBeDefined();
  });
});
