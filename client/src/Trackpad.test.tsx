// Keys act only while the trackpad is focused: a global handler would steal
// keystrokes from the password gate and the IME.
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Trackpad } from "./Trackpad";

describe("Trackpad — keyboard alternative", () => {
  afterEach(cleanup);

  it("is keyboard-focusable and exposes an application role", () => {
    const noop = () => {};
    render(<Trackpad onPad={noop} onTap={noop} onDrag={noop} sensitivity={1} />);
    const trackpad = screen.getByRole("application", { name: /trackpad/i });
    expect(trackpad.getAttribute("tabindex")).toBe("0");
    trackpad.focus();
    expect(document.activeElement).toBe(trackpad);
  });

  it("ArrowRight produces a positive dx when sensitivity is 1", () => {
    const onPad = vi.fn();
    render(<Trackpad onPad={onPad} onTap={() => {}} onDrag={() => {}} sensitivity={1} />);
    fireEvent.keyDown(screen.getByRole("application"), { key: "ArrowRight" });
    expect(onPad).toHaveBeenCalledWith(expect.any(Number), expect.any(Number));
    expect(onPad.mock.calls[0][0]).toBeGreaterThan(0);
    expect(onPad.mock.calls[0][1]).toBe(0);
  });

  it("ArrowDown produces a positive dy", () => {
    const onPad = vi.fn();
    render(<Trackpad onPad={onPad} onTap={() => {}} onDrag={() => {}} sensitivity={1} />);
    fireEvent.keyDown(screen.getByRole("application"), { key: "ArrowDown" });
    expect(onPad.mock.calls[0][0]).toBe(0);
    expect(onPad.mock.calls[0][1]).toBeGreaterThan(0);
  });

  it("numpad diagonals produce diagonal deltas", () => {
    const onPad = vi.fn();
    render(<Trackpad onPad={onPad} onTap={() => {}} onDrag={() => {}} sensitivity={1} />);
    fireEvent.keyDown(screen.getByRole("application"), { key: "Numpad9" });
    expect(onPad.mock.calls[0][0]).toBeGreaterThan(0);
    expect(onPad.mock.calls[0][1]).toBeLessThan(0);
  });

  it("PageDown produces a larger dy than ArrowDown", () => {
    const onPad = vi.fn();
    render(<Trackpad onPad={onPad} onTap={() => {}} onDrag={() => {}} sensitivity={1} />);
    fireEvent.keyDown(screen.getByRole("application"), { key: "ArrowDown" });
    fireEvent.keyDown(screen.getByRole("application"), { key: "PageDown" });
    const arrow = Math.abs(onPad.mock.calls[0][1]);
    const page = Math.abs(onPad.mock.calls[1][1]);
    expect(page).toBeGreaterThan(arrow);
  });

  it("Space fires a single-finger tap", () => {
    const onTap = vi.fn();
    render(<Trackpad onPad={() => {}} onTap={onTap} onDrag={() => {}} sensitivity={1} />);
    fireEvent.keyDown(screen.getByRole("application"), { key: " " });
    expect(onTap).toHaveBeenCalledWith(1);
  });

  it("Enter fires a single-finger tap", () => {
    const onTap = vi.fn();
    render(<Trackpad onPad={() => {}} onTap={onTap} onDrag={() => {}} sensitivity={1} />);
    fireEvent.keyDown(screen.getByRole("application"), { key: "Enter" });
    expect(onTap).toHaveBeenCalledWith(1);
  });

  it("sensitivity scales keyboard deltas", () => {
    const onPad = vi.fn();
    render(<Trackpad onPad={onPad} onTap={() => {}} onDrag={() => {}} sensitivity={2} />);
    fireEvent.keyDown(screen.getByRole("application"), { key: "ArrowRight" });
    expect(onPad.mock.calls[0][0]).toBe(2);
  });

  it("non-keypad keys don't fire onPad or onTap", () => {
    const onPad = vi.fn();
    const onTap = vi.fn();
    render(<Trackpad onPad={onPad} onTap={onTap} onDrag={() => {}} sensitivity={1} />);
    fireEvent.keyDown(screen.getByRole("application"), { key: "a" });
    fireEvent.keyDown(screen.getByRole("application"), { key: "Escape" });
    expect(onPad).not.toHaveBeenCalled();
    expect(onTap).not.toHaveBeenCalled();
  });
});

describe("Trackpad — held keys under OS key repeat", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  // Holds ``key`` for 500 ms; with ``osRepeat`` the browser also fires a
  // ``repeat: true`` keydown every ~30 ms, as a real OS does.
  function hold(key: string, osRepeat: boolean) {
    const onPad = vi.fn();
    const onTap = vi.fn();
    render(<Trackpad onPad={onPad} onTap={onTap} onDrag={() => {}} sensitivity={1} />);
    const pad = screen.getByRole("application");
    fireEvent.keyDown(pad, { key });
    for (let i = 0; i < 16; i++) {
      act(() => vi.advanceTimersByTime(31));
      if (osRepeat) {
        const notPrevented = fireEvent.keyDown(pad, { key, repeat: true });
        expect(notPrevented).toBe(false);
      }
    }
    fireEvent.keyUp(pad, { key });
    cleanup();
    return { onPad, onTap };
  }

  it("arrow movement comes only from the component's own repeat timer", () => {
    const withOsRepeat = hold("ArrowRight", true).onPad.mock.calls;
    const withoutOsRepeat = hold("ArrowRight", false).onPad.mock.calls;
    expect(withOsRepeat.length).toBeGreaterThan(1);
    expect(withOsRepeat).toEqual(withoutOsRepeat);
  });

  it("a held PageDown keeps moving in big steps", () => {
    const withOsRepeat = hold("PageDown", true).onPad.mock.calls;
    expect(withOsRepeat).toEqual(hold("PageDown", false).onPad.mock.calls);
    expect(withOsRepeat.length).toBeGreaterThan(1);
    for (const [dx, dy] of withOsRepeat) expect([dx, dy]).toEqual([0, 16]);
  });

  it.each([" ", "Enter"])("a held %j clicks once", (key) => {
    const { onTap, onPad } = hold(key, true);
    expect(onTap).toHaveBeenCalledTimes(1);
    expect(onPad).not.toHaveBeenCalled();
  });
});
