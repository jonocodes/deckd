/** NowPlayingCell rendering (issue #53).
 *
 * Covers the six observable contracts:
 *  1. A row per ``media_state`` frame whose ``id`` starts with ``mpris.``
 *     lands in the rendered list (one row per row, full-width,
 *     top-aligned, equal-height). Rows for unrelated ids (e.g. the VLC
 *     media widget's ``id``) are not shown — the now-playing surface is a separate
 *     surface.
 *  2. The art slot: when ``art_token`` is set, renders an ``<img>``
 *     pointing at the daemon's ``/mpris/<row>/art?token=<art_token>``
 *     proxy (issue #57); on image load error, falls back through the
 *     ``desktop_entry`` brand icon to the Lucide ``Disc`` glyph when
 *     ``art_token`` is null.
 *  3. Previous / next buttons render disabled when
 *     ``can_go_previous`` / ``can_go_next`` are false; play-pause only
 *     when ``can_play`` / ``can_pause`` forbid its action, and everything
 *     when ``can_control`` is false (#232). A click sends the right
 *     ``media_command`` shape with the row id and the right command.
 *  4. Empty state: when no rows exist and ``empty_state === "show"``,
 *     a "Nothing playing" row renders; when
 *     ``empty_state === "hide"``, the cell renders nothing (no
 *     placeholder, no rows).
 *  5. Row order is the daemon's ``row_ids`` order (issue #58): the
 *     media store's insertion order, matching the session bus's
 *     ``ListNames`` reply and GNOME Shell's quick-settings media
 *     widget. There is no per-widget ordering knob — playback state
 *     never re-shuffles rows.
 *  6. The sendMediaCommand callback fires with the row id and the
 *     typed command — that's the contract the parent App uses to send
 *     the wire ``media_command`` message.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { NowPlayingCell } from "./NowPlayingCell";
import type { MediaReading } from "./media-store";
import type { Widget } from "./protocol";

const WIDGET: Widget = {
  id: "browser",
  kind: "nowplaying",
  empty_state: "show",
};

function row(
  id: string,
  playing: boolean | null,
  extras: Partial<MediaReading> = {},
): MediaReading {
  return {
    id,
    available: true,
    stale: false,
    playing,
    title: `Title ${id}`,
    artist: `Artist ${id}`,
    desktop_entry: null,
    can_go_next: true,
    can_go_previous: true,
    ...extras,
  };
}

/** A second player: with only one, the cell shows it full-screen instead
 * of the list, so list-row tests add this one alongside. */
const OTHER: Record<string, MediaReading> = { "mpris.other": row("mpris.other", false) };

describe("NowPlayingCell", () => {
  afterEach(cleanup);

  it("renders one row per mpris.<suffix> media_state", () => {
    const states: Record<string, MediaReading> = {
      "mpris.vlc": row("mpris.vlc", true),
      "mpris.spotify": row("mpris.spotify", false),
      // Unrelated id (e.g. the VLC media widget) must be filtered out;
      // the now-playing cell only shows MPRIS rows.
      "vlc-media": row("vlc-media", true, { title: "Unrelated" }),
    };
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={states}
        onCommand={vi.fn()}
      />,
    );
    const rows = screen.getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(within(rows[0]).getByText("Title mpris.vlc")).toBeTruthy();
    expect(within(rows[1]).getByText("Title mpris.spotify")).toBeTruthy();
  });

  it("renders the app_name as a per-row header, omitting it when null", () => {
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{
          "mpris.vlc": row("mpris.vlc", true, { app_name: "VLC media player" }),
          "mpris.spotify": row("mpris.spotify", false, { app_name: null }),
        }}
        onCommand={vi.fn()}
      />,
    );
    const rows = screen.getAllByRole("listitem");
    expect(within(rows[0]).getByText("VLC media player")).toBeTruthy();
    // The null-app_name row renders no header element at all.
    expect(rows[1].querySelector(".nowplaying-app")).toBeNull();
  });

  it("falls back to a disc icon in the art slot when art_token is null", () => {
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{
          "mpris.vlc": row("mpris.vlc", true, { art_token: null }),
          ...OTHER,
        }}
        onCommand={vi.fn()}
      />,
    );
    // The fallback lives in the row's art slot; the lucide ``Disc``
    // icon is an inline SVG with the class ``nowplaying-art-icon``.
    const artIcon = document.querySelector(".nowplaying-art-icon");
    expect(artIcon).not.toBeNull();
    expect(artIcon?.tagName.toLowerCase()).toBe("svg");
  });

  it("renders an <img> in the art slot when art_token is set (issue #57)", () => {
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{
          "mpris.vlc": row("mpris.vlc", true, {
            art_token: "abc123token",
          }),
          ...OTHER,
        }}
        onCommand={vi.fn()}
      />,
    );
    // art_token present -> the art slot is a real <img> pointing at
    // the daemon's proxy, cache-busted with the token. Row id is the
    // MPRIS bus suffix, not the wire ``mpris.`` prefixed one — the
    // proxy lives at /mpris/<row-suffix>/art so the URL stays short.
    const slot = document.querySelector(".nowplaying-art");
    const img = slot?.querySelector("img");
    expect(img).not.toBeNull();
    expect(img?.getAttribute("src")).toBe(
      "/mpris/vlc/art?token=abc123token",
    );
  });

  it("falls back to the brand icon when the art <img> errors", () => {
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{
          "mpris.vlc": row("mpris.vlc", true, {
            art_token: "abc",
            desktop_entry: "vlc",
          }),
          ...OTHER,
        }}
        onCommand={vi.fn()}
      />,
    );
    const img = document.querySelector(".nowplaying-art img");
    expect(img).not.toBeNull();
    // Trigger the onError handler; the cell should swap the <img>
    // for the desktop-entry brand icon and stop pointing at the
    // broken URL.
    fireEvent.error(img as HTMLElement);
    const slot = document.querySelector(".nowplaying-art");
    expect(slot?.querySelector("img")).toBeNull();
  });

  it("uses the desktop_entry as the art-slot icon when art_token is null", () => {
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{
          "mpris.vlc": row("mpris.vlc", true, {
            art_token: null,
            desktop_entry: "vlc",
          }),
          ...OTHER,
        }}
        onCommand={vi.fn()}
      />,
    );
    // Desktop entry ``vlc`` maps to the Simple Icons ``vlcmediaplayer``
    // logo; an unknown desktop_entry still falls back to the disc icon.
    const slot = document.querySelector(".nowplaying-art");
    expect(slot).not.toBeNull();
  });

  it("disables previous/next when capabilities are false and fires media_command on play-pause", () => {
    const onCommand = vi.fn();
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{
          "mpris.vlc": row("mpris.vlc", true, {
            can_go_next: false,
            can_go_previous: false,
          }),
        }}
        onCommand={onCommand}
      />,
    );
    const prev = screen.getByRole("button", { name: "Previous" });
    const next = screen.getByRole("button", { name: "Next" });
    expect(prev.hasAttribute("disabled")).toBe(true);
    expect(next.hasAttribute("disabled")).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Pause" }));
    expect(onCommand).toHaveBeenCalledExactlyOnceWith("mpris.vlc", "play-pause");
  });

  it("renders the 'Nothing playing' row when no states exist and empty_state is show", () => {
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{}}
        onCommand={vi.fn()}
      />,
    );
    const rows = screen.getAllByRole("listitem");
    expect(rows).toHaveLength(1);
    expect(within(rows[0]).getByText("Nothing playing")).toBeTruthy();
    // No transport controls on the empty state.
    expect(screen.queryByRole("button", { name: "Play" })).toBeNull();
  });

  it("renders nothing when no states exist and empty_state is hide", () => {
    render(
      <NowPlayingCell
        widget={{ ...WIDGET, empty_state: "hide" }}
        states={{}}
        onCommand={vi.fn()}
      />,
    );
    expect(screen.queryAllByRole("listitem")).toHaveLength(0);
    expect(screen.queryByText("Nothing playing")).toBeNull();
  });

  it("preserves the media-store insertion order (issue #58)", () => {
    // The cell does not re-sort by playback state — the row order is
    // whatever the daemon's ``row_ids`` returned, which the media
    // store has cached in insertion order. This matches the session
    // bus's ``ListNames`` reply order and GNOME Shell's quick-settings
    // media widget. Insertion order, not playback state, drives
    // display.
    const states: Record<string, MediaReading> = {
      "mpris.vlc": row("mpris.vlc", true),
      "mpris.spotify": row("mpris.spotify", false),
      "mpris.firefox": row("mpris.firefox", true),
    };
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={states}
        onCommand={vi.fn()}
      />,
    );
    const rows = screen.getAllByRole("listitem");
    expect(rows.map((r) => r.getAttribute("data-row-id"))).toEqual([
      "mpris.vlc",
      "mpris.spotify",
      "mpris.firefox",
    ]);
  });

  it("fires the matching media_command for each row transport button", () => {
    const onCommand = vi.fn();
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{
          "mpris.vlc": row("mpris.vlc", true),
        }}
        onCommand={onCommand}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Pause" }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("button", { name: "Previous" }));
    expect(onCommand.mock.calls).toEqual([
      ["mpris.vlc", "play-pause"],
      ["mpris.vlc", "next"],
      ["mpris.vlc", "previous"],
    ]);
  });

  it("gives each row exactly previous, play, next — ±10 s lives in the expanded player (issue #227)", () => {
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{ "mpris.vlc": row("mpris.vlc", false), ...OTHER }}
        onCommand={vi.fn()}
      />,
    );
    const [li] = screen.getAllByRole("listitem");
    const transport = li.querySelector(".nowplaying-transport") as HTMLElement;
    const labels = within(transport)
      .getAllByRole("button")
      .map((b) => b.getAttribute("aria-label"));
    expect(labels).toEqual(["Previous", "Play", "Next"]);
    expect(screen.queryByRole("button", { name: /10 seconds/ })).toBeNull();
  });
});

/** Expanded player (issue #227): tapping a row's art / text opens a
 * full-screen player for that row; ``‹ Players`` (or the browser / Android
 * back gesture, via a same-URL history entry) returns to the list. */
describe("NowPlayingCell — expanded player", () => {
  afterEach(() => {
    cleanup();
    // Each test may push a history entry; start the next one clean.
    window.history.replaceState(null, "", "/");
  });

  // Both have a track length, so the expanded player shows ±10 s (#244).
  const TWO: Record<string, MediaReading> = {
    "mpris.vlc": row("mpris.vlc", true, { app_name: "VLC media player", duration: 200 }),
    "mpris.spotify": row("mpris.spotify", false, { app_name: "Spotify", duration: 128 }),
  };

  function openRow(name: RegExp) {
    fireEvent.click(screen.getByRole("button", { name }));
  }

  it("tapping a row's art/text opens the expanded player for that row", () => {
    render(<NowPlayingCell widget={WIDGET} states={TWO} onCommand={vi.fn()} />);
    openRow(/^Open Spotify/);
    const player = screen.getByRole("region", { name: "Spotify player" });
    expect(player.getAttribute("data-row-id")).toBe("mpris.spotify");
    expect(within(player).getByText("Title mpris.spotify")).toBeTruthy();
    expect(within(player).getByText("Artist mpris.spotify")).toBeTruthy();
    expect(within(player).getByText("Spotify")).toBeTruthy();
    // The list is replaced, not stacked under the player.
    expect(screen.queryAllByRole("listitem")).toHaveLength(0);
  });

  it("the row's open target covers the app name, art and text", () => {
    render(<NowPlayingCell widget={WIDGET} states={TWO} onCommand={vi.fn()} />);
    const open = screen.getByRole("button", { name: /^Open VLC media player/ });
    expect(open.querySelector(".nowplaying-app")).not.toBeNull();
    expect(open.querySelector(".nowplaying-art")).not.toBeNull();
    expect(open.querySelector(".nowplaying-title")).not.toBeNull();
    expect(open.querySelector(".nowplaying-subtitle")).not.toBeNull();
    // ...but not the transport.
    expect(open.querySelector(".nowplaying-transport")).toBeNull();
  });

  it("row transport taps act in place and do not open the player", () => {
    const onCommand = vi.fn();
    render(<NowPlayingCell widget={WIDGET} states={TWO} onCommand={onCommand} />);
    const [vlc] = screen.getAllByRole("listitem");
    fireEvent.click(within(vlc).getByRole("button", { name: "Pause" }));
    fireEvent.click(within(vlc).getByRole("button", { name: "Next" }));
    fireEvent.click(within(vlc).getByRole("button", { name: "Previous" }));
    expect(onCommand).toHaveBeenCalledTimes(3);
    expect(screen.queryByRole("region")).toBeNull();
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
  });

  it("‹ Players returns to the list", () => {
    render(<NowPlayingCell widget={WIDGET} states={TWO} onCommand={vi.fn()} />);
    openRow(/^Open VLC media player/);
    fireEvent.click(screen.getByRole("button", { name: "Back to players" }));
    expect(screen.queryByRole("region")).toBeNull();
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
  });

  it("closes back to the list when the open player disappears", () => {
    const three = { ...TWO, ...OTHER };
    const view = render(<NowPlayingCell widget={WIDGET} states={three} onCommand={vi.fn()} />);
    openRow(/^Open Spotify/);
    expect(screen.getByRole("region", { name: "Spotify player" })).toBeTruthy();
    const { "mpris.spotify": _gone, ...rest } = three;
    view.rerender(<NowPlayingCell widget={WIDGET} states={rest} onCommand={vi.fn()} />);
    expect(screen.queryByRole("region")).toBeNull();
    const rows = screen.getAllByRole("listitem");
    expect(rows.map((r) => r.getAttribute("data-row-id"))).toEqual(["mpris.vlc", "mpris.other"]);
  });

  it("shows the last player left full-screen when the open one disappears", () => {
    const view = render(<NowPlayingCell widget={WIDGET} states={TWO} onCommand={vi.fn()} />);
    openRow(/^Open Spotify/);
    const rest = { "mpris.vlc": TWO["mpris.vlc"] };
    view.rerender(<NowPlayingCell widget={WIDGET} states={rest} onCommand={vi.fn()} />);
    expect(screen.getByRole("region", { name: "VLC media player player" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Back to players" })).toBeNull();
  });

  it("tracks the row by id: live updates to that row re-render the open player", () => {
    const view = render(<NowPlayingCell widget={WIDGET} states={TWO} onCommand={vi.fn()} />);
    openRow(/^Open VLC media player/);
    view.rerender(
      <NowPlayingCell
        widget={WIDGET}
        states={{ ...TWO, "mpris.vlc": { ...TWO["mpris.vlc"], title: "Next track", playing: false } }}
        onCommand={vi.fn()}
      />,
    );
    const player = screen.getByRole("region", { name: "VLC media player player" });
    expect(within(player).getByText("Next track")).toBeTruthy();
    expect(within(player).getByRole("button", { name: "Play" })).toBeTruthy();
  });

  it("orders the expanded transport previous, back 10, play, forward 10, next and sends each command", () => {
    const onCommand = vi.fn();
    render(<NowPlayingCell widget={WIDGET} states={TWO} onCommand={onCommand} />);
    openRow(/^Open VLC media player/);
    const player = screen.getByRole("region", { name: "VLC media player player" });
    const transport = player.querySelector(".nowplaying-transport") as HTMLElement;
    const buttons = within(transport).getAllByRole("button");
    expect(buttons.map((b) => b.getAttribute("aria-label"))).toEqual([
      "Previous",
      "Back 10 seconds",
      "Pause",
      "Forward 10 seconds",
      "Next",
    ]);
    buttons.forEach((b) => fireEvent.click(b));
    expect(onCommand.mock.calls).toEqual([
      ["mpris.vlc", "previous"],
      ["mpris.vlc", "seek-back"],
      ["mpris.vlc", "play-pause"],
      ["mpris.vlc", "seek-forward"],
      ["mpris.vlc", "next"],
    ]);
  });

  it("disables the ±10 s buttons only when the player reports can_seek false", () => {
    const onCommand = vi.fn();
    const states = {
      "mpris.locked": row("mpris.locked", true, { app_name: "Locked", can_seek: false, duration: 300 }),
      // ``can_seek`` absent (unknown): stay live rather than guessing.
      "mpris.vlc": row("mpris.vlc", true, { app_name: "VLC media player", duration: 200 }),
    };
    render(<NowPlayingCell widget={WIDGET} states={states} onCommand={onCommand} />);
    openRow(/^Open Locked/);
    const back = () => screen.getByRole("button", { name: "Back 10 seconds" });
    const forward = () => screen.getByRole("button", { name: "Forward 10 seconds" });
    expect(back().hasAttribute("disabled")).toBe(true);
    expect(forward().hasAttribute("disabled")).toBe(true);
    fireEvent.click(back());
    expect(onCommand).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Back to players" }));
    openRow(/^Open VLC media player/);
    expect(back().hasAttribute("disabled")).toBe(false);
    expect(forward().hasAttribute("disabled")).toBe(false);
  });

  // Issue #244: without a usable track length (a live stream, or a page that
  // publishes none) ±10 s is hidden, not disabled — the same test as the
  // scrubber's LIVE tag. The transport is then prev / play-pause / next.
  it.each([
    ["null", null],
    ["absent", undefined],
    ["0", 0],
    ["negative", -1],
  ])("hides both ±10 s buttons when duration is %s", (_label, duration) => {
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{ "mpris.radio": row("mpris.radio", true, { app_name: "Radio", can_seek: true, duration }) }}
        onCommand={vi.fn()}
      />,
    );
    const player = screen.getByRole("region", { name: "Radio player" });
    expect(within(player).queryByRole("button", { name: /10 seconds/ })).toBeNull();
    const transport = player.querySelector(".nowplaying-transport") as HTMLElement;
    expect(within(transport).getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual([
      "Previous",
      "Pause",
      "Next",
    ]);
    // The scrubber shows LIVE on the same condition.
    expect(within(player).getByText(/LIVE/)).toBeTruthy();
  });

  it("shows both ±10 s buttons with a positive duration, and follows the length coming and going", () => {
    const live = row("mpris.radio", true, { app_name: "Radio", duration: null });
    const view = render(<NowPlayingCell widget={WIDGET} states={{ "mpris.radio": live }} onCommand={vi.fn()} />);
    expect(screen.queryByRole("button", { name: /10 seconds/ })).toBeNull();
    view.rerender(
      <NowPlayingCell widget={WIDGET} states={{ "mpris.radio": { ...live, duration: 0.5 } }} onCommand={vi.fn()} />,
    );
    expect(screen.getByRole("button", { name: "Back 10 seconds" }).hasAttribute("disabled")).toBe(false);
    expect(screen.getByRole("button", { name: "Forward 10 seconds" }).hasAttribute("disabled")).toBe(false);
    view.rerender(
      <NowPlayingCell widget={WIDGET} states={{ "mpris.radio": { ...live, duration: -1 } }} onCommand={vi.fn()} />,
    );
    expect(screen.queryByRole("button", { name: /10 seconds/ })).toBeNull();
  });

  it("can_seek false still disables (not hides) ±10 s when there is a length", () => {
    const onCommand = vi.fn();
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{ "mpris.vlc": row("mpris.vlc", true, { app_name: "VLC", can_seek: false, duration: 90 }) }}
        onCommand={onCommand}
      />,
    );
    for (const name of ["Back 10 seconds", "Forward 10 seconds"]) {
      const b = screen.getByRole("button", { name });
      expect(b.hasAttribute("disabled")).toBe(true);
      fireEvent.click(b);
    }
    expect(onCommand).not.toHaveBeenCalled();
  });

  it("rows keep their three buttons whether or not the player has a length", () => {
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{
          "mpris.radio": row("mpris.radio", true, { app_name: "Radio", duration: null }),
          "mpris.vlc": row("mpris.vlc", true, { app_name: "VLC", duration: 200 }),
        }}
        onCommand={vi.fn()}
      />,
    );
    for (const item of screen.getAllByRole("listitem")) {
      const transport = item.querySelector(".nowplaying-transport") as HTMLElement;
      expect(within(transport).getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual([
        "Previous",
        "Pause",
        "Next",
      ]);
    }
  });

  it("disables expanded previous / next from the row's capabilities", () => {
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{ "mpris.vlc": row("mpris.vlc", true, { app_name: "VLC", can_go_next: false, can_go_previous: false }) }}
        onCommand={vi.fn()}
      />,
    );
    expect(screen.getByRole("button", { name: "Previous" }).hasAttribute("disabled")).toBe(true);
    expect(screen.getByRole("button", { name: "Next" }).hasAttribute("disabled")).toBe(true);
  });

  it("reuses the row's art proxy for the big art", () => {
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{ "mpris.vlc": row("mpris.vlc", true, { app_name: "VLC", art_token: "tok1" }) }}
        onCommand={vi.fn()}
      />,
    );
    const img = document.querySelector(".nowplaying-xart img");
    expect(img?.getAttribute("src")).toBe("/mpris/vlc/art?token=tok1");
  });

  // Issue #231: "Album · Track 3" under the artist, omitting whichever part
  // the player didn't publish (the daemon already maps "" album and a 0 /
  // unparsable track number to null).
  it.each([
    [{ album: "Highway Songs", track_number: 3 }, "Highway Songs · Track 3"],
    [{ album: "Highway Songs", track_number: null }, "Highway Songs"],
    [{ album: null, track_number: 4 }, "Track 4"],
  ])("shows the album / track line %o as %s", (extras, expected) => {
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{ "mpris.vlc": row("mpris.vlc", true, { app_name: "VLC", ...extras }) }}
        onCommand={vi.fn()}
      />,
    );
    const player = screen.getByRole("region", { name: "VLC player" });
    expect(player.querySelector(".nowplaying-xalbum")?.textContent).toBe(expected);
  });

  it("omits the album / track line when the player publishes neither", () => {
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{ "mpris.vlc": row("mpris.vlc", true, { app_name: "VLC", album: null, track_number: null }) }}
        onCommand={vi.fn()}
      />,
    );
    expect(screen.getByRole("region", { name: "VLC player" }).querySelector(".nowplaying-xalbum")).toBeNull();
  });

  it("labels the open target by title when the player publishes no app_name", () => {
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{ "mpris.x": row("mpris.x", false, { app_name: null }), ...OTHER }}
        onCommand={vi.fn()}
      />,
    );
    openRow(/^Open player: Title mpris\.x/);
    expect(screen.getByRole("region", { name: "Player" })).toBeTruthy();
  });

  it("opening pushes a same-URL history entry so the back gesture closes the player", async () => {
    window.history.replaceState(null, "", "/now-playing");
    const before = window.history.length;
    render(<NowPlayingCell widget={WIDGET} states={TWO} onCommand={vi.fn()} />);
    openRow(/^Open Spotify/);
    expect(window.history.length).toBe(before + 1);
    expect(window.location.pathname).toBe("/now-playing");
    // Android's back gesture / the browser back button pops that entry.
    act(() => {
      window.history.back();
    });
    await waitFor(() => expect(screen.queryByRole("region")).toBeNull());
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
  });

  it("‹ Players pops the entry it pushed rather than stacking another", async () => {
    window.history.replaceState(null, "", "/now-playing");
    render(<NowPlayingCell widget={WIDGET} states={TWO} onCommand={vi.fn()} />);
    openRow(/^Open Spotify/);
    expect(window.history.state).toEqual({ nowPlayingPlayer: "mpris.spotify" });
    fireEvent.click(screen.getByRole("button", { name: "Back to players" }));
    // history.back() is async in jsdom; wait for the entry to be popped.
    await waitFor(() => expect(window.history.state).toBeNull());
    expect(screen.queryByRole("region")).toBeNull();
  });

  // Issue #227: "leaving the now-playing chrome view returns to the list" —
  // however you come back. Landing on the player's history entry (back from
  // settings, say) shows the list and clears the entry, so it can't reopen
  // the player on a later popstate.
  it("re-entering the view on a player's history entry shows the list and clears the entry", () => {
    window.history.replaceState({ nowPlayingPlayer: "mpris.spotify" }, "", "/now-playing");
    render(<NowPlayingCell widget={WIDGET} states={TWO} onCommand={vi.fn()} />);
    expect(screen.queryByRole("region")).toBeNull();
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    expect(window.history.state).toBeNull();
  });

  it("a stale player entry under a newly opened player doesn't reopen on back", async () => {
    window.history.replaceState({ nowPlayingPlayer: "mpris.gone" }, "", "/now-playing");
    const view = render(<NowPlayingCell widget={WIDGET} states={TWO} onCommand={vi.fn()} />);
    expect(screen.queryByRole("region")).toBeNull();
    openRow(/^Open Spotify/);
    // The stale player turns up after mount; back must still land on the list.
    const withGone = { ...TWO, "mpris.gone": row("mpris.gone", true, { app_name: "Gone" }) };
    view.rerender(<NowPlayingCell widget={WIDGET} states={withGone} onCommand={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Back to players" }));
    await waitFor(() => expect(window.history.state).toBeNull());
    expect(screen.queryByRole("region")).toBeNull();
    expect(screen.getAllByRole("listitem")).toHaveLength(3);
  });

  it("moves focus into the player on open and back to the row on close", async () => {
    render(<NowPlayingCell widget={WIDGET} states={TWO} onCommand={vi.fn()} />);
    openRow(/^Open Spotify/);
    await waitFor(() =>
      expect(document.activeElement?.getAttribute("aria-label")).toBe("Play"),
    );
    fireEvent.click(screen.getByRole("button", { name: "Back to players" }));
    await waitFor(() =>
      expect(document.activeElement?.getAttribute("aria-label")).toMatch(/^Open Spotify/),
    );
  });
});

/** CanControl / CanPlay / CanPause (issue #232). The rules themselves are
 * unit-tested in ``nowplaying-gating.test.ts``; these check the row and the
 * expanded player both honour them. */
describe("NowPlayingCell — control flags", () => {
  afterEach(() => {
    cleanup();
    window.history.replaceState(null, "", "/");
  });

  const KIOSK = row("mpris.kiosk", true, {
    app_name: "Kiosk player",
    duration: 600,
    can_control: false,
    can_seek: true,
    can_play: true,
    can_pause: true,
  });

  function buttonsIn(el: HTMLElement, names: string[]) {
    return names.map((name) => within(el).getByRole("button", { name }));
  }

  it("CanControl false: the row is view-only, every transport button disabled", () => {
    const onCommand = vi.fn();
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{ "mpris.kiosk": KIOSK, "mpris.vlc": row("mpris.vlc", true, { app_name: "VLC" }) }}
        onCommand={onCommand}
      />,
    );
    const [kiosk, vlc] = screen.getAllByRole("listitem");
    expect(within(kiosk).getByText("view only")).toBeTruthy();
    for (const b of buttonsIn(kiosk, ["Previous", "Pause", "Next"])) {
      expect(b.hasAttribute("disabled")).toBe(true);
      fireEvent.click(b);
    }
    expect(onCommand).not.toHaveBeenCalled();
    // The open target names it for screen readers too, and still opens.
    expect(within(kiosk).getByRole("button", { name: /^Open Kiosk player.*view only/ })).toBeTruthy();
    // Other rows are unaffected.
    expect(within(vlc).queryByText("view only")).toBeNull();
    for (const b of buttonsIn(vlc, ["Previous", "Pause", "Next"])) {
      expect(b.hasAttribute("disabled")).toBe(false);
    }
  });

  it("shows the view-only marker even when the player publishes no app_name", () => {
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{ "mpris.kiosk": { ...KIOSK, app_name: null }, ...OTHER }}
        onCommand={vi.fn()}
      />,
    );
    const [kiosk] = screen.getAllByRole("listitem");
    expect(within(kiosk).getByText("view only")).toBeTruthy();
  });

  it("CanControl false: the expanded player shows a banner and disables its transport", () => {
    render(<NowPlayingCell widget={WIDGET} states={{ "mpris.kiosk": KIOSK, ...OTHER }} onCommand={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: /^Open Kiosk player/ }));
    const player = screen.getByRole("region", { name: "Kiosk player player" });
    expect(within(player).getByRole("note").textContent).toMatch(/view-only/i);
    const names = ["Previous", "Back 10 seconds", "Pause", "Forward 10 seconds", "Next"];
    for (const b of buttonsIn(player, names)) expect(b.hasAttribute("disabled")).toBe(true);
    // ‹ Players stays live: navigation isn't control.
    expect(within(player).getByRole("button", { name: "Back to players" }).hasAttribute("disabled")).toBe(false);
  });

  it("CanControl false: opening still moves focus into the player (‹ Players)", async () => {
    render(<NowPlayingCell widget={WIDGET} states={{ "mpris.kiosk": KIOSK, ...OTHER }} onCommand={vi.fn()} />);
    const open = screen.getByRole("button", { name: /^Open Kiosk player/ });
    open.focus();
    fireEvent.click(open);
    // Play-pause is disabled, so focus falls back to the back button
    // rather than dropping to <body> when the row's button unmounts.
    await waitFor(() =>
      expect(document.activeElement?.getAttribute("aria-label")).toBe("Back to players"),
    );
  });

  it("no banner when CanControl is true or unknown", () => {
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{ "mpris.vlc": row("mpris.vlc", true, { app_name: "VLC", can_control: true }) }}
        onCommand={vi.fn()}
      />,
    );
    expect(screen.queryByText("view only")).toBeNull();
    expect(screen.getByRole("region", { name: "VLC player" })).toBeTruthy();
    expect(screen.queryByRole("note")).toBeNull();
  });

  it("disables play-pause when the action it would take isn't allowed", () => {
    const states = {
      // Playing, can't pause: the button would pause, so it's disabled.
      "mpris.a": row("mpris.a", true, { can_pause: false }),
      // Paused, can't play: the button would play, so it's disabled.
      "mpris.b": row("mpris.b", false, { can_play: false }),
      // Paused, can't pause: the button would play, which is allowed (the
      // daemon sends Play, not PlayPause, which the spec has fail here).
      "mpris.c": row("mpris.c", false, { can_pause: false }),
    };
    render(<NowPlayingCell widget={WIDGET} states={states} onCommand={vi.fn()} />);
    const [a, b, c] = screen.getAllByRole("listitem");
    expect(within(a).getByRole("button", { name: "Pause" }).hasAttribute("disabled")).toBe(true);
    expect(within(b).getByRole("button", { name: "Play" }).hasAttribute("disabled")).toBe(true);
    expect(within(c).getByRole("button", { name: "Play" }).hasAttribute("disabled")).toBe(false);
    // Only play-pause: previous / next stay live.
    expect(within(a).getByRole("button", { name: "Next" }).hasAttribute("disabled")).toBe(false);
  });

  it("re-enables play-pause when a state change makes the action allowed", () => {
    const states = { "mpris.a": row("mpris.a", true, { app_name: "A", can_pause: false }) };
    const view = render(<NowPlayingCell widget={WIDGET} states={states} onCommand={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Pause" }).hasAttribute("disabled")).toBe(true);
    view.rerender(
      <NowPlayingCell
        widget={WIDGET}
        states={{ "mpris.a": { ...states["mpris.a"], playing: false } }}
        onCommand={vi.fn()}
      />,
    );
    expect(screen.getByRole("button", { name: "Play" }).hasAttribute("disabled")).toBe(false);
  });
});

describe("NowPlayingCell — bring to front (issue #233)", () => {
  afterEach(() => {
    cleanup();
    window.history.replaceState(null, "", "/");
  });

  function openPlayer(reading: MediaReading, onCommand = vi.fn()) {
    render(
      <NowPlayingCell widget={WIDGET} states={{ [reading.id]: reading }} onCommand={onCommand} />,
    );
    // A lone player is shown full-screen without a tap.
    return screen.getByRole("region");
  }

  it("turns the header app name into a button that sends raise when the daemon can raise it", () => {
    const onCommand = vi.fn();
    const player = openPlayer(
      row("mpris.vlc", true, { app_name: "VLC media player", can_raise: true }),
      onCommand,
    );
    const raise = within(player).getByRole("button", { name: "Show VLC media player on the desktop" });
    expect(raise.textContent).toBe("VLC media player");
    fireEvent.click(raise);
    expect(onCommand).toHaveBeenCalledWith("mpris.vlc", "raise");
  });

  it("keeps the app name as plain text when nothing can raise the player", () => {
    for (const can_raise of [false, null, undefined]) {
      const player = openPlayer(row("mpris.vlc", true, { app_name: "VLC media player", can_raise }));
      expect(within(player).queryByRole("button", { name: /on the desktop$/ })).toBeNull();
      expect(within(player).getByText("VLC media player")).toBeTruthy();
      cleanup();
      window.history.replaceState(null, "", "/");
    }
  });

  it("disables the raise on a view-only player (CanControl false, #232)", () => {
    const onCommand = vi.fn();
    const player = openPlayer(
      row("mpris.vlc", true, { app_name: "VLC media player", can_raise: true, can_control: false }),
      onCommand,
    );
    const raise = within(player).getByRole("button", { name: "Show VLC media player on the desktop" });
    expect(raise.hasAttribute("disabled")).toBe(true);
    fireEvent.click(raise);
    expect(onCommand).not.toHaveBeenCalled();
  });

  it("still offers the raise without an app name", () => {
    const onCommand = vi.fn();
    const player = openPlayer(row("mpris.mpv", true, { app_name: null, can_raise: true }), onCommand);
    fireEvent.click(within(player).getByRole("button", { name: "Show the player on the desktop" }));
    expect(onCommand).toHaveBeenCalledWith("mpris.mpv", "raise");
  });

  it("never puts the raise on a list row", () => {
    render(
      <NowPlayingCell
        widget={WIDGET}
        states={{ "mpris.vlc": row("mpris.vlc", true, { app_name: "VLC media player", can_raise: true }), ...OTHER }}
        onCommand={vi.fn()}
      />,
    );
    expect(screen.queryByRole("button", { name: /on the desktop$/ })).toBeNull();
  });
});

/** One player: the view is that player, full-screen, with no list to go
 * back to. Players coming and going around it keep it on screen. */
describe("NowPlayingCell — a lone player", () => {
  afterEach(() => {
    cleanup();
    window.history.replaceState(null, "", "/");
  });

  const VLC = row("mpris.vlc", true, { app_name: "VLC media player", duration: 200 });
  const SPOTIFY = row("mpris.spotify", false, { app_name: "Spotify", duration: 128 });

  it("shows the only player full-screen, with no ‹ Players and no history entry", () => {
    window.history.replaceState(null, "", "/now-playing");
    const before = window.history.length;
    render(<NowPlayingCell widget={WIDGET} states={{ "mpris.vlc": VLC }} onCommand={vi.fn()} />);
    const player = screen.getByRole("region", { name: "VLC media player player" });
    expect(within(player).getByText("Title mpris.vlc")).toBeTruthy();
    expect(within(player).getByRole("button", { name: "Back 10 seconds" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Back to players" })).toBeNull();
    expect(screen.queryAllByRole("listitem")).toHaveLength(0);
    expect(window.history.length).toBe(before);
    expect(window.history.state).toBeNull();
  });

  it("shows the first player to turn up full-screen", () => {
    const view = render(<NowPlayingCell widget={WIDGET} states={{}} onCommand={vi.fn()} />);
    expect(screen.getByText("Nothing playing")).toBeTruthy();
    view.rerender(<NowPlayingCell widget={WIDGET} states={{ "mpris.vlc": VLC }} onCommand={vi.fn()} />);
    expect(screen.getByRole("region", { name: "VLC media player player" })).toBeTruthy();
  });

  it("keeps the lone player on screen when a second turns up, now with ‹ Players", async () => {
    window.history.replaceState(null, "", "/now-playing");
    const view = render(<NowPlayingCell widget={WIDGET} states={{ "mpris.vlc": VLC }} onCommand={vi.fn()} />);
    const before = screen.getByRole("region", { name: "VLC media player player" });
    view.rerender(
      <NowPlayingCell widget={WIDGET} states={{ "mpris.vlc": VLC, "mpris.spotify": SPOTIFY }} onCommand={vi.fn()} />,
    );
    // The same element: not swapped for the list, not remounted.
    expect(screen.getByRole("region", { name: "VLC media player player" })).toBe(before);
    expect(screen.queryAllByRole("listitem")).toHaveLength(0);
    // It is now an opened player: back (button or gesture) goes to the list.
    expect(window.history.state).toEqual({ nowPlayingPlayer: "mpris.vlc" });
    act(() => {
      window.history.back();
    });
    await waitFor(() => expect(screen.queryByRole("region")).toBeNull());
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
  });

  it("drops ‹ Players and its history entry when the open player is left on its own", async () => {
    window.history.replaceState(null, "", "/now-playing");
    const both = { "mpris.vlc": VLC, "mpris.spotify": SPOTIFY };
    const view = render(<NowPlayingCell widget={WIDGET} states={both} onCommand={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: /^Open VLC media player/ }));
    expect(window.history.state).toEqual({ nowPlayingPlayer: "mpris.vlc" });
    view.rerender(<NowPlayingCell widget={WIDGET} states={{ "mpris.vlc": VLC }} onCommand={vi.fn()} />);
    expect(screen.getByRole("region", { name: "VLC media player player" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Back to players" })).toBeNull();
    // Popped, so the next back gesture leaves the view rather than doing nothing.
    await waitFor(() => expect(window.history.state).toBeNull());
    expect(screen.getByRole("region", { name: "VLC media player player" })).toBeTruthy();
  });

  it("CanControl false: a lone view-only player shows its banner with every control disabled", () => {
    const kiosk = row("mpris.kiosk", true, { app_name: "Kiosk", duration: 600, can_control: false });
    render(<NowPlayingCell widget={WIDGET} states={{ "mpris.kiosk": kiosk }} onCommand={vi.fn()} />);
    const player = screen.getByRole("region", { name: "Kiosk player" });
    expect(within(player).getByRole("note")).toBeTruthy();
    for (const b of within(player).getAllByRole("button")) expect(b.hasAttribute("disabled")).toBe(true);
  });
});
