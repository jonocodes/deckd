/** Per-player volume slider in the expanded player (issue #229).
 *
 * Contracts:
 *  - Renders only when the row carries a ``volume``. The daemon leaves it
 *    out when the player reports no ``Volume`` and for browser players
 *    (``firefox.*`` / ``chromium.*``), so "hidden for browsers" is "hidden
 *    when absent" on the client.
 *  - Lives in the expanded player only, never in the list rows.
 *  - A drag sends ``media_command`` ``volume`` (0..100) for the row,
 *    thinned to one per ``VOLUME_SEND_INTERVAL_MS``; the last value always
 *    goes out.
 *  - It shows the value read back, not the one asked for: after a change
 *    the picked value is held until the daemon confirms it, or for
 *    ``VOLUME_HOLD_MS`` — then whatever the daemon reports wins. Never
 *    under a finger that is still on the slider.
 *  - A view-only player (``CanControl = false``, #232) keeps the slider,
 *    disabled, like every other expanded-player control.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { NowPlayingCell } from "./NowPlayingCell";
import { NowPlayingVolume, VOLUME_HOLD_MS, VOLUME_SEND_INTERVAL_MS } from "./NowPlayingVolume";
import type { MediaReading } from "./media-store";
import type { Widget } from "./protocol";

function reading(extras: Partial<MediaReading> = {}): MediaReading {
  return {
    id: "mpris.vlc",
    available: true,
    stale: false,
    playing: true,
    title: "One More Time",
    artist: "Daft Punk",
    app_name: "VLC media player",
    ...extras,
  };
}

function slider(): HTMLInputElement {
  return screen.getByRole("slider", { name: "Volume" }) as HTMLInputElement;
}

describe("NowPlayingVolume", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it("is hidden when the row reports no volume (unreported, or a browser)", () => {
    const { container, rerender } = render(
      <NowPlayingVolume id="mpris.vlc" reading={reading()} onVolume={vi.fn()} />,
    );
    expect(container.innerHTML).toBe("");
    rerender(<NowPlayingVolume id="mpris.vlc" reading={reading({ volume: null })} onVolume={vi.fn()} />);
    expect(container.innerHTML).toBe("");
  });

  it("shows the reported volume on a 0..100 slider", () => {
    render(<NowPlayingVolume id="mpris.vlc" reading={reading({ volume: 70 })} onVolume={vi.fn()} />);
    const input = slider();
    expect(input.value).toBe("70");
    expect(input.min).toBe("0");
    expect(input.max).toBe("100");
    expect(input.getAttribute("aria-valuetext")).toBe("70 percent");
    expect(document.querySelector(".nowplaying-volume output")?.textContent).toBe("70");
  });

  it("shows a zero volume rather than hiding it", () => {
    render(<NowPlayingVolume id="mpris.vlc" reading={reading({ volume: 0 })} onVolume={vi.fn()} />);
    expect(slider().value).toBe("0");
  });

  it("sends the picked value for the row", () => {
    const onVolume = vi.fn();
    render(<NowPlayingVolume id="mpris.vlc" reading={reading({ volume: 70 })} onVolume={onVolume} />);
    fireEvent.change(slider(), { target: { value: "40" } });
    expect(onVolume).toHaveBeenCalledWith("mpris.vlc", 40);
    expect(slider().value).toBe("40");
  });

  it("thins a drag to one command per interval and always sends the last value", () => {
    const onVolume = vi.fn();
    render(<NowPlayingVolume id="mpris.vlc" reading={reading({ volume: 70 })} onVolume={onVolume} />);
    fireEvent.pointerDown(slider());
    fireEvent.change(slider(), { target: { value: "60" } });
    fireEvent.change(slider(), { target: { value: "55" } });
    fireEvent.change(slider(), { target: { value: "50" } });
    expect(onVolume.mock.calls).toEqual([["mpris.vlc", 60]]);
    act(() => vi.advanceTimersByTime(VOLUME_SEND_INTERVAL_MS));
    expect(onVolume.mock.calls).toEqual([
      ["mpris.vlc", 60],
      ["mpris.vlc", 50],
    ]);
    // Nothing left over.
    act(() => vi.advanceTimersByTime(VOLUME_SEND_INTERVAL_MS * 5));
    expect(onVolume).toHaveBeenCalledTimes(2);
  });

  it("drops the hold as soon as the daemon reads back the picked value", () => {
    const view = render(
      <NowPlayingVolume id="mpris.vlc" reading={reading({ volume: 70 })} onVolume={vi.fn()} />,
    );
    fireEvent.change(slider(), { target: { value: "40" } });
    view.rerender(<NowPlayingVolume id="mpris.vlc" reading={reading({ volume: 40 })} onVolume={vi.fn()} />);
    expect(slider().value).toBe("40");
    // A later change made in the app shows straight away.
    view.rerender(<NowPlayingVolume id="mpris.vlc" reading={reading({ volume: 25 })} onVolume={vi.fn()} />);
    expect(slider().value).toBe("25");
  });

  it("only takes a read-back that arrived after the last send as confirmation", () => {
    // Keyboard nudge 70 → 69 → 70: the 69 goes out at once, the 70 waits
    // out the throttle. ``reported`` is still the pre-change 70, which is
    // not a read-back of anything sent — the hold must not end on it, or a
    // stale 69 frame (daemon handled 69 but not yet 70) moves the slider.
    const onVolume = vi.fn();
    const view = render(
      <NowPlayingVolume id="mpris.vlc" reading={reading({ volume: 70 })} onVolume={onVolume} />,
    );
    fireEvent.change(slider(), { target: { value: "69" } });
    fireEvent.change(slider(), { target: { value: "70" } });
    expect(onVolume.mock.calls).toEqual([["mpris.vlc", 69]]);
    act(() => vi.advanceTimersByTime(VOLUME_SEND_INTERVAL_MS));
    expect(onVolume.mock.calls).toEqual([
      ["mpris.vlc", 69],
      ["mpris.vlc", 70],
    ]);
    view.rerender(<NowPlayingVolume id="mpris.vlc" reading={reading({ volume: 69 })} onVolume={onVolume} />);
    expect(slider().value).toBe("70");
    // The real read-back of the last send confirms it.
    view.rerender(<NowPlayingVolume id="mpris.vlc" reading={reading({ volume: 70 })} onVolume={onVolume} />);
    expect(slider().value).toBe("70");
    view.rerender(<NowPlayingVolume id="mpris.vlc" reading={reading({ volume: 55 })} onVolume={onVolume} />);
    expect(slider().value).toBe("55");
  });

  it("shows the value read back when the player ignores or clamps the write", () => {
    const view = render(
      <NowPlayingVolume id="mpris.vlc" reading={reading({ volume: 70 })} onVolume={vi.fn()} />,
    );
    fireEvent.change(slider(), { target: { value: "20" } });
    // The player replied OK and stayed at 70: hold the pick a moment (the
    // read-back is up to a second away), then defer to the real value.
    expect(slider().value).toBe("20");
    act(() => vi.advanceTimersByTime(VOLUME_HOLD_MS - 1));
    expect(slider().value).toBe("20");
    act(() => vi.advanceTimersByTime(1));
    expect(slider().value).toBe("70");
    view.rerender(<NowPlayingVolume id="mpris.vlc" reading={reading({ volume: 70 })} onVolume={vi.fn()} />);
    expect(slider().value).toBe("70");
  });

  it("never moves under a finger that is still on the slider", () => {
    const view = render(
      <NowPlayingVolume id="mpris.vlc" reading={reading({ volume: 70 })} onVolume={vi.fn()} />,
    );
    fireEvent.pointerDown(slider());
    fireEvent.change(slider(), { target: { value: "30" } });
    view.rerender(<NowPlayingVolume id="mpris.vlc" reading={reading({ volume: 45 })} onVolume={vi.fn()} />);
    act(() => vi.advanceTimersByTime(VOLUME_HOLD_MS * 3));
    expect(slider().value).toBe("30");
    // Let go: the hold runs out and the read-back value shows.
    fireEvent.pointerUp(window);
    act(() => vi.advanceTimersByTime(VOLUME_HOLD_MS));
    expect(slider().value).toBe("45");
  });

  it("still delivers the last value when the player closes mid-drag", () => {
    const onVolume = vi.fn();
    const view = render(
      <NowPlayingVolume id="mpris.vlc" reading={reading({ volume: 70 })} onVolume={onVolume} />,
    );
    fireEvent.change(slider(), { target: { value: "60" } });
    fireEvent.change(slider(), { target: { value: "10" } });
    view.unmount();
    expect(onVolume.mock.calls).toEqual([
      ["mpris.vlc", 60],
      ["mpris.vlc", 10],
    ]);
  });

  it("view-only player (CanControl = false, #232): the slider still shows the volume but is disabled", () => {
    const onVolume = vi.fn();
    render(
      <NowPlayingVolume
        id="mpris.vlc"
        reading={reading({ volume: 70, can_control: false })}
        onVolume={onVolume}
      />,
    );
    expect(slider().value).toBe("70");
    expect(slider().disabled).toBe(true);
    fireEvent.change(slider(), { target: { value: "30" } });
    act(() => vi.advanceTimersByTime(VOLUME_SEND_INTERVAL_MS * 2));
    expect(onVolume).not.toHaveBeenCalled();
  });

  it("an unknown CanControl keeps the slider live", () => {
    render(
      <NowPlayingVolume id="mpris.vlc" reading={reading({ volume: 70, can_control: null })} onVolume={vi.fn()} />,
    );
    expect(slider().disabled).toBe(false);
  });
});

const WIDGET: Widget = { id: "browser", kind: "nowplaying", empty_state: "show" };

describe("NowPlayingCell — volume in the expanded player", () => {
  afterEach(() => {
    cleanup();
    window.history.replaceState(null, "", "/");
  });

  const STATES: Record<string, MediaReading> = {
    "mpris.vlc": reading({ volume: 70 }),
    // The daemon sends no volume for a browser row.
    "mpris.firefox.instance_1_84": reading({
      id: "mpris.firefox.instance_1_84",
      app_name: "Firefox",
      volume: null,
    }),
  };

  it("is expanded-only: the list rows carry no volume", () => {
    render(<NowPlayingCell widget={WIDGET} states={STATES} onCommand={vi.fn()} onValueCommand={vi.fn()} />);
    expect(screen.queryByRole("slider", { name: "Volume" })).toBeNull();
  });

  it("sends media_command volume with the row id and value", () => {
    const onValueCommand = vi.fn();
    render(
      <NowPlayingCell widget={WIDGET} states={STATES} onCommand={vi.fn()} onValueCommand={onValueCommand} />,
    );
    fireEvent.click(screen.getByRole("button", { name: /^Open VLC media player/ }));
    const player = screen.getByRole("region", { name: "VLC media player player" });
    fireEvent.change(within(player).getByRole("slider", { name: "Volume" }), { target: { value: "35" } });
    expect(onValueCommand).toHaveBeenCalledWith("mpris.vlc", "volume", 35);
  });

  it("has no slider for a browser row", () => {
    render(<NowPlayingCell widget={WIDGET} states={STATES} onCommand={vi.fn()} onValueCommand={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: /^Open Firefox/ }));
    const player = screen.getByRole("region", { name: "Firefox player" });
    expect(within(player).queryByRole("slider")).toBeNull();
  });
});
