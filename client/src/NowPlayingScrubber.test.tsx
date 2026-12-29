/** The expanded player's position scrubber (issue #228).
 *
 * Elapsed / remaining times and a draggable slider. It sends one absolute
 * ``seek`` (seconds) on release — never a stream while dragging — and
 * incoming frames don't move the thumb under the finger. Shown only when
 * the player reports a positive ``duration`` (``mpris:length > 0``): a live
 * stream gets a LIVE marker instead, whatever ``CanSeek`` says.
 */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { NowPlayingCell } from "./NowPlayingCell";
import { NowPlayingScrubber, SEEK_HOLD_MS } from "./NowPlayingScrubber";
import type { MediaReading } from "./media-store";
import type { Widget } from "./protocol";

function reading(extras: Partial<MediaReading> = {}): MediaReading {
  return {
    id: "mpris.vlc",
    available: true,
    stale: false,
    playing: false,
    title: "One More Time",
    artist: "Daft Punk",
    position: 50,
    duration: 200,
    rate: 1,
    can_seek: true,
    ...extras,
  };
}

function slider(): HTMLInputElement {
  return screen.getByRole("slider", { name: "Playback position" }) as HTMLInputElement;
}

/** A drag step: the browser's ``input`` event as the thumb moves. */
function dragTo(value: number) {
  fireEvent.input(slider(), { target: { value: String(value) } });
}

/** Lifting the finger: the browser fires ``change`` with the value the
 * thumb was left on (no further movement). */
function release() {
  fireEvent(slider(), new Event("change", { bubbles: true }));
}

function times(): [string, string] {
  const [elapsed, remaining] = Array.from(document.querySelectorAll(".nowplaying-scrub-times span"));
  return [elapsed.textContent ?? "", remaining.textContent ?? ""];
}

describe("NowPlayingScrubber", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it("shows the position on a 0..duration slider with elapsed and remaining times", () => {
    render(<NowPlayingScrubber reading={reading()} onSeek={vi.fn()} />);
    const input = slider();
    expect(input.min).toBe("0");
    expect(input.max).toBe("200");
    expect(Number(input.value)).toBe(50);
    expect(input.getAttribute("aria-valuetext")).toBe("0:50 of 3:20");
    expect(times()).toEqual(["0:50", "−2:30"]);
    expect(input.disabled).toBe(false);
  });

  it("drags without sending, then sends one absolute seek on release", () => {
    const onSeek = vi.fn();
    render(<NowPlayingScrubber reading={reading()} onSeek={onSeek} />);
    dragTo(80);
    dragTo(120);
    dragTo(135.5);
    expect(onSeek).not.toHaveBeenCalled();
    // The times preview the drag.
    expect(times()).toEqual(["2:15", "−1:04"]);
    release();
    expect(onSeek).toHaveBeenCalledTimes(1);
    expect(onSeek).toHaveBeenCalledWith(135.5);
  });

  it("each committed keyboard step is its own seek", () => {
    const onSeek = vi.fn();
    render(<NowPlayingScrubber reading={reading()} onSeek={onSeek} />);
    fireEvent.change(slider(), { target: { value: "51" } });
    fireEvent.change(slider(), { target: { value: "52" } });
    expect(onSeek.mock.calls).toEqual([[51], [52]]);
  });

  it("incoming frames don't move the thumb mid-drag", () => {
    const view = render(<NowPlayingScrubber reading={reading()} onSeek={vi.fn()} />);
    dragTo(150);
    view.rerender(<NowPlayingScrubber reading={reading({ position: 20, received_at: 1 })} onSeek={vi.fn()} />);
    expect(Number(slider().value)).toBe(150);
    expect(times()[0]).toBe("2:30");
  });

  it("after release, holds the thumb where it was dropped until a frame lands there", () => {
    const view = render(<NowPlayingScrubber reading={reading()} onSeek={vi.fn()} />);
    dragTo(150);
    release();
    // A frame from before the player applied the seek: the thumb stays put
    // rather than jumping back to 50 and forward again.
    view.rerender(<NowPlayingScrubber reading={reading({ position: 51, received_at: 1 })} onSeek={vi.fn()} />);
    expect(Number(slider().value)).toBe(150);
    // The frame that confirms the seek takes over.
    view.rerender(<NowPlayingScrubber reading={reading({ position: 149, received_at: 2 })} onSeek={vi.fn()} />);
    expect(Number(slider().value)).toBe(149);
  });

  it("gives up holding after a while and shows the player's real position", () => {
    render(<NowPlayingScrubber reading={reading()} onSeek={vi.fn()} />);
    dragTo(150);
    release();
    expect(Number(slider().value)).toBe(150);
    act(() => {
      vi.advanceTimersByTime(SEEK_HOLD_MS + 10);
    });
    expect(Number(slider().value)).toBe(50);
  });

  it("an aborted drag (released where it started, so no change event) lets frames back in", () => {
    const view = render(<NowPlayingScrubber reading={reading()} onSeek={vi.fn()} />);
    dragTo(90);
    dragTo(50);
    fireEvent.pointerUp(slider());
    act(() => {
      vi.runOnlyPendingTimers();
    });
    view.rerender(<NowPlayingScrubber reading={reading({ position: 60, received_at: 1 })} onSeek={vi.fn()} />);
    expect(Number(slider().value)).toBe(60);
  });

  it("a release that lands after the pointer-up still sends the dragged value", () => {
    const onSeek = vi.fn();
    render(<NowPlayingScrubber reading={reading()} onSeek={onSeek} />);
    dragTo(150);
    fireEvent.pointerUp(slider());
    act(() => {
      vi.runOnlyPendingTimers();
    });
    release();
    expect(onSeek.mock.calls).toEqual([[150]]);
  });

  it("is disabled, still showing the position, when the player reports can_seek false", () => {
    render(<NowPlayingScrubber reading={reading({ can_seek: false })} onSeek={vi.fn()} />);
    expect(slider().disabled).toBe(true);
    expect(Number(slider().value)).toBe(50);
  });

  it("is disabled, still showing the position, on a view-only player (CanControl false, #232)", () => {
    render(<NowPlayingScrubber reading={reading({ can_control: false, can_seek: true })} onSeek={vi.fn()} />);
    expect(slider().disabled).toBe(true);
    expect(Number(slider().value)).toBe(50);
  });

  it.each([
    ["no length (a live stream)", { duration: null }],
    ["a zero length", { duration: 0 }],
    // Firefox and mpv report CanSeek = true even for live streams: the
    // length decides, not the flag.
    ["no length but can_seek true", { duration: null, can_seek: true }],
  ])("hides the scrubber and shows LIVE for %s", (_name, extras) => {
    render(<NowPlayingScrubber reading={reading(extras)} onSeek={vi.fn()} />);
    expect(screen.queryByRole("slider")).toBeNull();
    expect(screen.getByText("LIVE")).toBeTruthy();
  });

  it("advances the thumb between frames while playing", () => {
    render(<NowPlayingScrubber reading={reading({ playing: true })} onSeek={vi.fn()} />);
    act(() => {
      vi.advanceTimersByTime(4000);
    });
    expect(Number(slider().value)).toBeGreaterThanOrEqual(53);
  });

  it("shows placeholder times when the position is unknown", () => {
    render(<NowPlayingScrubber reading={reading({ position: null })} onSeek={vi.fn()} />);
    expect(Number(slider().value)).toBe(0);
    expect(times()).toEqual(["-:--", "-:--"]);
  });
});

describe("expanded player — scrubber slot", () => {
  const WIDGET: Widget = { id: "browser", kind: "nowplaying" };

  afterEach(() => {
    cleanup();
    window.history.replaceState(null, "", "/");
  });

  it("sends the release as a value-bearing seek for the row's mpris id, and keeps the list rows scrubber-free", () => {
    const onValueCommand = vi.fn();
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{
          "mpris.vlc": reading({ app_name: "VLC media player" }),
          // A second player, so the cell starts on its list.
          "mpris.other": reading({ id: "mpris.other", app_name: "Other" }),
        }}
        onCommand={vi.fn()}
        onValueCommand={onValueCommand}
      />,
    );
    expect(screen.queryByRole("slider")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /^Open VLC media player/ }));
    dragTo(99);
    release();
    expect(onValueCommand.mock.calls).toEqual([["mpris.vlc", "seek", 99]]);
  });

  it("sits between the track text and the transport", () => {
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{
          "mpris.vlc": reading({ app_name: "VLC media player" }),
          // A second player, so the cell starts on its list.
          "mpris.other": reading({ id: "mpris.other", app_name: "Other" }),
        }}
        onCommand={vi.fn()}
        onValueCommand={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /^Open VLC media player/ }));
    const player = screen.getByRole("region", { name: "VLC media player player" });
    const orders = player.querySelectorAll(".nowplaying-xmeta, .nowplaying-scrub, .nowplaying-transport");
    expect(Array.from(orders).map((el) => el.className.split(" ")[0])).toEqual([
      "nowplaying-xmeta",
      "nowplaying-scrub",
      "nowplaying-transport",
    ]);
  });
});
