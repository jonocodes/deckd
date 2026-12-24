import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { JogStrip } from "./JogStrip";

const WIDGET = { id: "test.jog", label: "jog" };

function getStrip(): HTMLElement {
  // By label: no ARIA role fits a control that emits deltas rather than a position.
  return screen.getByLabelText(/scroll strip/i) as HTMLElement;
}

describe("JogStrip — keyboard alternative", () => {
  afterEach(cleanup);

  it("is keyboard-focusable via Tab order", () => {
    render(
      <div>
        <button>before</button>
        <JogStrip widget={WIDGET} scale={1} invert={false} onJog={() => {}} onJogEnd={() => {}} />
        <button>after</button>
      </div>,
    );
    const strip = getStrip();
    expect(strip).toBeTruthy();
    expect(strip.getAttribute("tabindex")).toBe("0");
    strip.focus();
    expect(document.activeElement).toBe(strip);
  });

  it("ArrowDown produces a positive delta when invert is off", () => {
    const onJog = vi.fn();
    render(<JogStrip widget={WIDGET} scale={1} invert={false} onJog={onJog} onJogEnd={() => {}} />);
    fireEvent.keyDown(getStrip(), { key: "ArrowDown" });
    expect(onJog).toHaveBeenCalledWith("test.jog", expect.any(Number));
    expect(onJog.mock.calls[0][1]).toBeGreaterThan(0);
  });

  it("ArrowUp produces a negative delta when invert is off", () => {
    const onJog = vi.fn();
    render(<JogStrip widget={WIDGET} scale={1} invert={false} onJog={onJog} onJogEnd={() => {}} />);
    fireEvent.keyDown(getStrip(), { key: "ArrowUp" });
    expect(onJog.mock.calls[0][1]).toBeLessThan(0);
  });

  it("the invert prop flips the keyboard delta direction", () => {
    const onJog = vi.fn();
    render(<JogStrip widget={WIDGET} scale={1} invert onJog={onJog} onJogEnd={() => {}} />);
    fireEvent.keyDown(getStrip(), { key: "ArrowDown" });
    expect(onJog.mock.calls[0][1]).toBeLessThan(0);
  });

  it("PageDown produces a larger delta than ArrowDown", () => {
    const onJog = vi.fn();
    render(<JogStrip widget={WIDGET} scale={1} invert={false} onJog={onJog} onJogEnd={() => {}} />);
    fireEvent.keyDown(getStrip(), { key: "ArrowDown" });
    fireEvent.keyDown(getStrip(), { key: "PageDown" });
    const arrowDelta = Math.abs(onJog.mock.calls[0][1]);
    const pageDelta = Math.abs(onJog.mock.calls[1][1]);
    expect(pageDelta).toBeGreaterThan(arrowDelta);
  });

  it("Home emits a single big negative delta and End a big positive one", () => {
    const onJog = vi.fn();
    render(<JogStrip widget={WIDGET} scale={1} invert={false} onJog={onJog} onJogEnd={() => {}} />);
    fireEvent.keyDown(getStrip(), { key: "Home" });
    fireEvent.keyDown(getStrip(), { key: "End" });
    expect(onJog.mock.calls[0][1]).toBeLessThan(-1000);
    expect(onJog.mock.calls[1][1]).toBeGreaterThan(1000);
  });

  it("non-scroll keys don't fire any onJog", () => {
    const onJog = vi.fn();
    render(<JogStrip widget={WIDGET} scale={1} invert={false} onJog={onJog} onJogEnd={() => {}} />);
    fireEvent.keyDown(getStrip(), { key: "a" });
    fireEvent.keyDown(getStrip(), { key: "Enter" });
    fireEvent.keyDown(getStrip(), { key: "Escape" });
    expect(onJog).not.toHaveBeenCalled();
  });

  describe("held keys", () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    function hold(key: string, osRepeats: number): number[] {
      const onJog = vi.fn();
      render(<JogStrip widget={WIDGET} scale={1} invert={false} onJog={onJog} onJogEnd={() => {}} />);
      const strip = getStrip();
      fireEvent.keyDown(strip, { key });
      for (let i = 0; i < osRepeats; i++) {
        vi.advanceTimersByTime(500 / osRepeats);
        fireEvent.keyDown(strip, { key, repeat: true });
      }
      if (osRepeats === 0) vi.advanceTimersByTime(500);
      fireEvent.keyUp(strip, { key });
      cleanup();
      return onJog.mock.calls.map((c) => c[1] as number);
    }

    it("moves at the same rate whatever the OS key-repeat rate", () => {
      expect(hold("ArrowDown", 16)).toEqual(hold("ArrowDown", 0));
      expect(hold("PageDown", 16)).toEqual(hold("PageDown", 0));
    });

    it("jumps to an end once per press", () => {
      expect(hold("End", 16)).toHaveLength(1);
    });
  });
});
