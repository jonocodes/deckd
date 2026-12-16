/** Speed chips in the expanded player (issue #230, epic #225).
 *
 * 0.75× 1× 1.25× 1.5× 2×, shown only when the player reports a real rate
 * range (``minimum_rate < maximum_rate``, both present), and only the chips
 * inside it. In practice that is VLC and mpv: Firefox has no range, Chrome
 * and Rhythmbox report 1/1. The chip matching the current ``rate`` is
 * highlighted; it follows the daemon's read-back, not the tap.
 */
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { NowPlayingCell } from "./NowPlayingCell";
import { NowPlayingSpeed } from "./NowPlayingSpeed";
import { SPEED_CHIPS, speedChips } from "./nowplaying-speed";
import type { MediaReading } from "./media-store";
import type { Widget } from "./protocol";

const WIDGET: Widget = { id: "browser", kind: "nowplaying" };

function reading(extras: Partial<MediaReading> = {}): MediaReading {
  return {
    id: "mpris.vlc",
    available: true,
    stale: false,
    playing: true,
    title: "Track",
    artist: "Artist",
    app_name: "VLC media player",
    rate: 1,
    minimum_rate: 0.032,
    maximum_rate: 32,
    ...extras,
  };
}

function chipLabels(): string[] {
  const group = screen.queryByRole("group", { name: "Playback speed" });
  if (!group) return [];
  return within(group)
    .getAllByRole("button")
    .map((b) => b.textContent ?? "");
}

afterEach(() => {
  cleanup();
  window.history.replaceState(null, "", "/");
});

describe("speedChips (gating)", () => {
  it("offers every chip when the range covers them (VLC 0.032–32, mpv 0.01–100)", () => {
    expect(SPEED_CHIPS).toEqual([0.75, 1, 1.25, 1.5, 2]);
    expect(speedChips(0.032, 32)).toEqual([0.75, 1, 1.25, 1.5, 2]);
    expect(speedChips(0.01, 100)).toEqual([0.75, 1, 1.25, 1.5, 2]);
  });

  it("drops chips outside the range, keeping the bounds themselves", () => {
    expect(speedChips(1, 1.5)).toEqual([1, 1.25, 1.5]);
    expect(speedChips(0.75, 1.25)).toEqual([0.75, 1, 1.25]);
    expect(speedChips(0.5, 1)).toEqual([0.75, 1]);
  });

  it.each([
    ["Firefox: no range", null, null],
    ["min missing", undefined, 2],
    ["max missing", 0.5, undefined],
    ["Chrome / Rhythmbox: fixed 1/1", 1, 1],
    ["inverted", 2, 0.5],
  ])("shows nothing when %s", (_label, min, max) => {
    expect(speedChips(min, max)).toEqual([]);
  });

  it("shows nothing when only one chip fits — a single chip can't change anything", () => {
    expect(speedChips(1, 1.1)).toEqual([]);
  });
});

describe("NowPlayingSpeed", () => {
  it("renders a 'Playback speed' group with the in-range chips, labelled 0.75× … 2×", () => {
    render(<NowPlayingSpeed id="mpris.vlc" reading={reading()} onRate={vi.fn()} />);
    expect(chipLabels()).toEqual(["0.75×", "1×", "1.25×", "1.5×", "2×"]);
  });

  it("renders nothing without a usable range", () => {
    const { container } = render(
      <NowPlayingSpeed
        id="mpris.firefox"
        reading={reading({ minimum_rate: null, maximum_rate: null })}
        onRate={vi.fn()}
      />,
    );
    expect(container.innerHTML).toBe("");
  });

  it("highlights the chip for the current rate, and none for an off-chip rate", () => {
    const view = render(
      <NowPlayingSpeed id="mpris.vlc" reading={reading({ rate: 1.5 })} onRate={vi.fn()} />,
    );
    const pressed = () =>
      screen
        .getAllByRole("button")
        .filter((b) => b.getAttribute("aria-pressed") === "true")
        .map((b) => b.textContent);
    expect(pressed()).toEqual(["1.5×"]);
    view.rerender(<NowPlayingSpeed id="mpris.vlc" reading={reading({ rate: 1.1 })} onRate={vi.fn()} />);
    expect(pressed()).toEqual([]);
    // Tolerates float noise from the player's read-back.
    view.rerender(
      <NowPlayingSpeed id="mpris.vlc" reading={reading({ rate: 1.2500001 })} onRate={vi.fn()} />,
    );
    expect(pressed()).toEqual(["1.25×"]);
  });

  it("a tap sends that rate for the row; the highlight waits for the daemon", () => {
    const onRate = vi.fn();
    render(<NowPlayingSpeed id="mpris.vlc" reading={reading({ rate: 1 })} onRate={onRate} />);
    fireEvent.click(screen.getByRole("button", { name: "Speed 2×" }));
    expect(onRate).toHaveBeenCalledWith("mpris.vlc", 2);
    // Still 1× until a media_state frame reports the new rate.
    expect(screen.getByRole("button", { name: "Speed 1×" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: "Speed 2×" }).getAttribute("aria-pressed")).toBe("false");
  });
  it("view-only player (CanControl = false, #232): chips still show but are disabled", () => {
    const onRate = vi.fn();
    render(
      <NowPlayingSpeed id="mpris.vlc" reading={reading({ can_control: false, rate: 1 })} onRate={onRate} />,
    );
    const chips = within(screen.getByRole("group", { name: "Playback speed" })).getAllByRole("button");
    expect(chips.length).toBe(5);
    for (const chip of chips) expect((chip as HTMLButtonElement).disabled).toBe(true);
    // The current-rate highlight still reads.
    expect(screen.getByRole("button", { name: "Speed 1×" }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "Speed 2×" }));
    expect(onRate).not.toHaveBeenCalled();
  });

  it("an unknown CanControl keeps the chips live", () => {
    render(<NowPlayingSpeed id="mpris.vlc" reading={reading({ can_control: null })} onRate={vi.fn()} />);
    expect((screen.getByRole("button", { name: "Speed 2×" }) as HTMLButtonElement).disabled).toBe(false);
  });
});

describe("speed in the expanded player", () => {
  const STATES: Record<string, MediaReading> = {
    "mpris.vlc": reading(),
    "mpris.firefox": reading({
      id: "mpris.firefox",
      app_name: "Firefox",
      minimum_rate: null,
      maximum_rate: null,
    }),
    "mpris.rhythmbox": reading({
      id: "mpris.rhythmbox",
      app_name: "Rhythmbox",
      minimum_rate: 1,
      maximum_rate: 1,
    }),
  };

  function open(name: RegExp, onValueCommand = vi.fn()) {
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={STATES}
        onCommand={vi.fn()}
        onValueCommand={onValueCommand}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name }));
    return onValueCommand;
  }

  it("is never on the list rows", () => {
    render(<NowPlayingCell widget={WIDGET} states={STATES} onCommand={vi.fn()} />);
    expect(screen.queryByRole("group", { name: "Playback speed" })).toBeNull();
  });

  it("VLC: chips sit after the transport and send media_command rate with the value", () => {
    const onValueCommand = open(/^Open VLC media player/);
    const player = screen.getByRole("region", { name: "VLC media player player" });
    const group = within(player).getByRole("group", { name: "Playback speed" });
    const transport = player.querySelector(".nowplaying-xtransport") as HTMLElement;
    expect(transport.compareDocumentPosition(group) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.click(within(group).getByRole("button", { name: "Speed 1.25×" }));
    expect(onValueCommand).toHaveBeenCalledWith("mpris.vlc", "rate", 1.25);
  });

  it.each([[/^Open Firefox/], [/^Open Rhythmbox/]])("%s: no chips", (name) => {
    open(name);
    expect(screen.getByRole("region")).toBeTruthy();
    expect(screen.queryByRole("group", { name: "Playback speed" })).toBeNull();
  });
});
