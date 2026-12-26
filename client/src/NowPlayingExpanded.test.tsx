/** Expanded player art sizing keeps the last loaded ratio across track
 * changes; only an image error or losing the art resets it to square. */
import { cleanup, fireEvent, render } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { NowPlayingExpanded } from "./NowPlayingExpanded";
import type { MediaReading } from "./media-store";

afterEach(cleanup);

const base: MediaReading = {
  id: "mpris.vlc",
  available: true,
  stale: false,
  playing: true,
  title: "Track",
  artist: "Artist",
  position: 10,
  duration: 200,
  rate: 1,
  app_name: "VLC",
  can_play: true,
  can_pause: true,
  can_seek: true,
  art_token: "first",
};

function reading(extras: Partial<MediaReading> = {}): MediaReading {
  return { ...base, ...extras };
}

function ratio(container: HTMLElement): number {
  return Number.parseFloat(container.querySelector<HTMLElement>(".nowplaying-xart")!.style.getPropertyValue("--art-ratio"));
}

function loadArt(container: HTMLElement, width: number, height: number) {
  const img = container.querySelector<HTMLImageElement>(".nowplaying-xart img")!;
  Object.defineProperty(img, "naturalWidth", { configurable: true, value: width });
  Object.defineProperty(img, "naturalHeight", { configurable: true, value: height });
  fireEvent.load(img);
}

describe("expanded player art ratio", () => {
  it("keeps the previous ratio while the next track's art loads", () => {
    const noop = () => {};
    const { container, rerender } = render(
      <NowPlayingExpanded id="mpris.vlc" reading={reading()} onCommand={noop} />,
    );
    loadArt(container, 320, 180);
    expect(ratio(container)).toBeCloseTo(16 / 9, 4);
    expect(container.querySelector(".nowplaying-xart")!.hasAttribute("data-wide")).toBe(true);

    rerender(<NowPlayingExpanded id="mpris.vlc" reading={reading({ art_token: "second" })} onCommand={noop} />);
    expect(ratio(container)).toBeCloseTo(16 / 9, 4);
    expect(container.querySelector(".nowplaying-xart")!.hasAttribute("data-wide")).toBe(true);

    loadArt(container, 400, 300);
    expect(ratio(container)).toBeCloseTo(4 / 3, 4);
  });

  it("resets to square on an image error and when the art disappears", () => {
    const noop = () => {};
    const { container, rerender } = render(
      <NowPlayingExpanded id="mpris.vlc" reading={reading()} onCommand={noop} />,
    );
    loadArt(container, 320, 180);
    fireEvent.error(container.querySelector(".nowplaying-xart img")!);
    expect(ratio(container)).toBe(1);
    expect(container.querySelector(".nowplaying-xart")!.hasAttribute("data-wide")).toBe(false);

    rerender(<NowPlayingExpanded id="mpris.vlc" reading={reading({ art_token: "third" })} onCommand={noop} />);
    loadArt(container, 320, 180);
    expect(ratio(container)).toBeCloseTo(16 / 9, 4);

    rerender(<NowPlayingExpanded id="mpris.vlc" reading={reading({ art_token: undefined })} onCommand={noop} />);
    expect(ratio(container)).toBe(1);
    rerender(<NowPlayingExpanded id="mpris.vlc" reading={reading({ art_token: "fourth" })} onCommand={noop} />);
    expect(ratio(container)).toBe(1);
    expect(container.querySelector(".nowplaying-xart")!.hasAttribute("data-wide")).toBe(false);
  });
});
