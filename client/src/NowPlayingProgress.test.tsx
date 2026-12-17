/** The passive progress line on each now-playing row (issue #226).
 *
 * A thin bar along the row's bottom edge, drawn only when the player
 * reports a positive ``duration`` (``mpris:length > 0``); live streams get
 * no line. While playing it advances on its own between frames.
 */
import { act, cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { NowPlayingCell } from "./NowPlayingCell";
import type { MediaReading } from "./media-store";
import type { Widget } from "./protocol";

const WIDGET: Widget = { id: "browser", kind: "nowplaying" };

function row(id: string, extras: Partial<MediaReading> = {}): MediaReading {
  return {
    id,
    available: true,
    stale: false,
    playing: true,
    title: `Title ${id}`,
    artist: `Artist ${id}`,
    position: 50,
    duration: 200,
    rate: 1,
    ...extras,
  };
}

/** Renders the list. A lone player opens full-screen instead, so a second
 * row is always added alongside. */
function renderRows(states: Record<string, MediaReading>) {
  const withOther = { ...states, "mpris.other": row("mpris.other", { duration: null }) };
  return render(<NowPlayingCell widget={WIDGET} states={withOther} onCommand={() => {}} />);
}

function rowEl(id: string): HTMLElement {
  return document.querySelector(`[data-row-id="${id}"]`) as HTMLElement;
}

function fill(bar: HTMLElement): string {
  return (bar.querySelector(".nowplaying-progress-fill") as HTMLElement).style.transform;
}

describe("now-playing progress line", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it("draws a line whose fill matches position / duration", () => {
    renderRows({ "mpris.vlc": row("mpris.vlc", { playing: false }) });
    const bar = within(rowEl("mpris.vlc")).getByRole("progressbar", { name: "Track position" });
    expect(bar.getAttribute("aria-valuemin")).toBe("0");
    expect(bar.getAttribute("aria-valuemax")).toBe("200");
    expect(bar.getAttribute("aria-valuenow")).toBe("50");
    expect(bar.getAttribute("aria-valuetext")).toBe("0:50 of 3:20");
    expect(fill(bar)).toBe("scaleX(0.25)");
  });

  it.each([
    ["a live stream (no length)", { duration: null }],
    ["a zero length", { duration: 0 }],
    ["an unknown position", { position: null }],
  ])("draws no line for %s", (_name, extras) => {
    renderRows({
      "mpris.live": row("mpris.live", extras),
      "mpris.track": row("mpris.track"),
    });
    expect(within(rowEl("mpris.live")).queryByRole("progressbar")).toBeNull();
    expect(within(rowEl("mpris.track")).queryByRole("progressbar")).not.toBeNull();
  });

  it("advances between frames while playing and stays put while paused", () => {
    renderRows({
      "mpris.playing": row("mpris.playing", { position: 50 }),
      "mpris.paused": row("mpris.paused", { position: 50, playing: false }),
    });
    act(() => {
      vi.advanceTimersByTime(4000);
    });
    const playing = within(rowEl("mpris.playing")).getByRole("progressbar");
    const paused = within(rowEl("mpris.paused")).getByRole("progressbar");
    expect(Number(playing.getAttribute("aria-valuenow"))).toBeGreaterThanOrEqual(53);
    expect(paused.getAttribute("aria-valuenow")).toBe("50");
  });

  it("is passive: no button or tab stop", () => {
    renderRows({ "mpris.vlc": row("mpris.vlc") });
    const bar = screen.getByRole("progressbar");
    expect(bar.tabIndex).toBe(-1);
    expect(bar.closest("button")).toBeNull();
  });
});
