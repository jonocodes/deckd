import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createRef, useEffect, useRef, useState } from "react";
import { Tooltip } from "./Tooltip";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("Tooltip", () => {
  it("renders nothing by default and the host has no aria-describedby", () => {
    render(
      <Tooltip label="settings">
        <button aria-label="settings">x</button>
      </Tooltip>,
    );
    expect(screen.queryByRole("tooltip")).toBeNull();
    const button = screen.getByRole("button", { name: "settings" });
    expect(button.getAttribute("aria-describedby")).toBeNull();
  });

  it("shows the tooltip on keyboard focus immediately", async () => {
    render(
      <Tooltip label="settings">
        <button aria-label="settings">x</button>
      </Tooltip>,
    );
    const button = screen.getByRole("button", { name: "settings" });
    fireEvent.focus(button);
    const tooltip = await screen.findByRole("tooltip");
    expect(tooltip.textContent).toBe("settings");
    expect(button.getAttribute("aria-describedby")).toBe(tooltip.id);
  });

  it("shows the tooltip on pointer enter after the hover delay", async () => {
    vi.useFakeTimers();
    render(
      <Tooltip label="manual control">
        <button aria-label="manual control">x</button>
      </Tooltip>,
    );
    const button = screen.getByRole("button", { name: "manual control" });
    fireEvent.pointerEnter(button);
    // The hover delay is 200ms.
    expect(screen.queryByRole("tooltip")).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(250));
    expect(screen.getByRole("tooltip").textContent).toBe("manual control");
    vi.useRealTimers();
  });

  it("hides the tooltip on pointer leave", async () => {
    render(
      <Tooltip label="settings">
        <button aria-label="settings">x</button>
      </Tooltip>,
    );
    const button = screen.getByRole("button", { name: "settings" });
    fireEvent.focus(button);
    await screen.findByRole("tooltip");
    fireEvent.pointerLeave(button);
    await waitFor(() => expect(screen.queryByRole("tooltip")).toBeNull());
    expect(button.getAttribute("aria-describedby")).toBeNull();
  });

  it("hides the tooltip on Escape", async () => {
    render(
      <Tooltip label="settings">
        <button aria-label="settings">x</button>
      </Tooltip>,
    );
    const button = screen.getByRole("button", { name: "settings" });
    fireEvent.focus(button);
    await screen.findByRole("tooltip");
    fireEvent.keyDown(button, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("tooltip")).toBeNull());
  });

  it("hides the tooltip after the 4-second auto-dismiss", async () => {
    vi.useFakeTimers();
    render(
      <Tooltip label="settings">
        <button aria-label="settings">x</button>
      </Tooltip>,
    );
    const button = screen.getByRole("button", { name: "settings" });
    fireEvent.focus(button);
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByRole("tooltip").textContent).toBe("settings");
    await act(() => vi.advanceTimersByTimeAsync(3500));
    expect(screen.queryByRole("tooltip")).not.toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(600));
    expect(screen.queryByRole("tooltip")).toBeNull();
    vi.useRealTimers();
  });

  it("shows the tooltip on touch-and-hold and hides on release", async () => {
    // Real timers: fake timers fight ``waitFor``'s internal polling.
    render(
      <Tooltip label="settings">
        <button aria-label="settings">x</button>
      </Tooltip>,
    );
    const button = screen.getByRole("button", { name: "settings" });
    fireEvent.touchStart(button);
    // Long-press is 500ms; leave room for the state update to flush.
    await new Promise((r) => setTimeout(r, 600));
    expect(screen.getByRole("tooltip").textContent).toBe("settings");
    fireEvent.touchEnd(button);
    await waitFor(() => expect(screen.queryByRole("tooltip")).toBeNull());
  });

  it("forwards click handlers on the wrapped button", () => {
    const onClick = vi.fn();
    render(
      <Tooltip label="settings">
        <button aria-label="settings" onClick={onClick}>
          x
        </button>
      </Tooltip>,
    );
    fireEvent.click(screen.getByRole("button", { name: "settings" }));
    expect(onClick).toHaveBeenCalledOnce();
  });

  it("re-renders with new label without leaving stale tooltip text", async () => {
    function Wrapper() {
      const [label, setLabel] = useState("first");
      return (
        <>
          <Tooltip label={label}>
            <button aria-label={label}>x</button>
          </Tooltip>
          <button onClick={() => setLabel("second")}>swap</button>
        </>
      );
    }
    render(<Wrapper />);
    fireEvent.focus(screen.getByRole("button", { name: "first" }));
    expect((await screen.findByRole("tooltip")).textContent).toBe("first");
    fireEvent.click(screen.getByRole("button", { name: "swap" }));
    const second = screen.getByRole("button", { name: "second" });
    fireEvent.focus(second);
    expect((await screen.findByRole("tooltip")).textContent).toBe("second");
  });
});

describe("Tooltip — ref forwarding", () => {
  afterEach(cleanup);

  it("forwards a callback ref to the wrapped child", () => {
    const refCb = vi.fn();
    render(
      <Tooltip ref={refCb} label="settings">
        <button aria-label="settings">x</button>
      </Tooltip>,
    );
    expect(refCb).toHaveBeenCalled();
    const node = refCb.mock.calls[0][0];
    expect(node?.tagName).toBe("BUTTON");
  });

  it("forwards a useRef object to the wrapped child", () => {
    // The chrome buttons put the ref on the Tooltip so a parent can
    // capture the button for focus restoration.
    function Harness() {
      const ref = useRef<HTMLButtonElement | null>(null);
      // Refs don't trigger re-renders; force one so the span reads the committed ref.
      const [, force] = useState(0);
      useEffect(() => {
        if (ref.current) force((n) => n + 1);
      }, []);
      return (
        <>
          <Tooltip ref={ref} label="settings">
            <button aria-label="settings">x</button>
          </Tooltip>
          <span data-testid="ref-current">{ref.current ? "set" : "null"}</span>
        </>
      );
    }
    render(<Harness />);
    expect(screen.getByTestId("ref-current").textContent).toBe("set");
  });
});

describe("Tooltip — a ref on the wrapped child", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("keeps the child's ref alongside the tooltip's own, without a warning", () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    const outer = createRef<HTMLElement>();
    const childRef = createRef<HTMLButtonElement>();
    render(
      <Tooltip ref={outer} label="settings">
        <button ref={childRef} aria-label="settings">x</button>
      </Tooltip>,
    );
    const button = screen.getByRole("button", { name: "settings" });
    expect(outer.current).toBe(button);
    expect(childRef.current).toBe(button);
    expect(error).not.toHaveBeenCalled();
  });

  it("still positions the tooltip when only the child has a ref", async () => {
    const childRef = vi.fn();
    render(
      <Tooltip label="settings">
        <button ref={childRef} aria-label="settings">x</button>
      </Tooltip>,
    );
    const button = screen.getByRole("button", { name: "settings" });
    expect(childRef).toHaveBeenCalledWith(button);
    fireEvent.focus(button);
    expect((await screen.findByRole("tooltip")).getAttribute("style")).toContain("left");
  });
});
