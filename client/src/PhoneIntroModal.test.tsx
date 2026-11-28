import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { PhoneIntroModal } from "./PhoneIntroModal";
// test-setup.ts stubs the gate for every other suite; test the real one.
const { markPhoneIntroSeen, shouldShowPhoneIntro } =
  await vi.importActual<typeof import("./pairing-url")>("./pairing-url");

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe("shouldShowPhoneIntro", () => {
  beforeEach(() => window.localStorage.clear());

  it("shows on a loopback origin until dismissed", () => {
    // jsdom's default origin is http://localhost:3000.
    expect(shouldShowPhoneIntro()).toBe(true);
    markPhoneIntroSeen();
    expect(shouldShowPhoneIntro()).toBe(false);
  });
});

describe("PhoneIntroModal", () => {
  it("shows the pairing URL and closes on Got it / Escape", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ url: "http://192.168.1.20:8765/" }))),
    );
    const onClose = vi.fn();
    render(<PhoneIntroModal onClose={onClose} />);
    expect(await screen.findByText("http://192.168.1.20:8765/")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Got it" }));
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(2);
  });
});
