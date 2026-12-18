import { describe, expect, it } from "vitest";
import { keyHint, prettifyCombo } from "./key-hint";
import type { Widget } from "./protocol";

describe("prettifyCombo", () => {
  it("title-cases each token", () => {
    expect(prettifyCombo("ctrl+shift+a")).toBe("Ctrl+Shift+A");
  });

  it("shows primary as Ctrl on Linux and Cmd on macOS (#251)", () => {
    expect(prettifyCombo("primary+z", "linux")).toBe("Ctrl+Z");
    expect(prettifyCombo("primary+shift+e", "macos")).toBe("Cmd+Shift+E");
  });

  it("names the Mac's own modifiers on macOS", () => {
    expect(prettifyCombo("super+[", "macos")).toBe("Cmd+[");
    expect(prettifyCombo("alt+left", "macos")).toBe("Option+Left");
    expect(prettifyCombo("ctrl+c", "macos")).toBe("Ctrl+C");
  });

  it("leaves Linux's super and alt as they are", () => {
    expect(prettifyCombo("super+alt+t", "linux")).toBe("Super+Alt+T");
  });
});

describe("keyHint", () => {
  it("reads the first key step of a macro", () => {
    const w = {
      id: "m",
      kind: "button",
      macro: { steps: [{ type: "delay", value: "5" }, { type: "key", value: "primary+t" }] },
    } as unknown as Widget;
    expect(keyHint(w, "macos")).toBe("Cmd+T");
  });

  it("is null for a button that doesn't send keys", () => {
    expect(keyHint({ id: "s", kind: "button", action: { shell: "true" } } as unknown as Widget)).toBeNull();
  });
});
