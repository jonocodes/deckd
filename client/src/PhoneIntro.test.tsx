import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

vi.unmock("./PhoneIntro");
import { PhoneIntro } from "./PhoneIntro";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

function stubHealth(url: string) {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ url }))));
}

describe("PhoneIntro", () => {
  // jsdom's origin is http://localhost:3000 — the computer running deckd.
  it("shows the pairing URL on first open", async () => {
    stubHealth("http://192.168.1.20:8765/");
    render(<PhoneIntro />);
    expect(screen.getByRole("dialog")).toBeTruthy();
    expect(await screen.findByText("http://192.168.1.20:8765/")).toBeTruthy();
  });

  it("stays closed for good once dismissed with Got it", () => {
    stubHealth("http://192.168.1.20:8765/");
    render(<PhoneIntro />);
    fireEvent.click(screen.getByRole("button", { name: "Got it" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    cleanup();
    render(<PhoneIntro />);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("closes on Escape", () => {
    stubHealth("http://192.168.1.20:8765/");
    render(<PhoneIntro />);
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
