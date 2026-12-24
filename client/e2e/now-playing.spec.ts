import { test, expect } from "@playwright/test";

// Hermetic now-playing e2e (issue #47 / #50–#54). The daemon is booted
// by playwright.config.ts with DECKD_FAKE_MPRIS pointing at
// e2e/fixtures/mpris-seed.json — a single VLC row, playing, with title
// + artist. No session bus, no real MPRIS player: the seeded
// FakeMprisBackend replays its state to every fresh session via the
// daemon's connect-time snapshot pushes (push_chrome_media_snapshot /
// push_media_snapshot). This is the browser-level coverage the media
// path lacked; live-bus pickup is a separate, out-of-CI smoke test.

const SEED_TITLE = "Parity Test Track";
const SEED_ARTIST = "The Drift Guards";

test.describe("now playing (seeded fake MPRIS)", () => {
  test("chrome media indicator lights 'playing' from the connect snapshot", async ({ page }) => {
    await page.goto("/index.html", { waitUntil: "networkidle" });
    // The media chrome button gains ``chrome-btn-playing`` when the
    // daemon's chrome_media snapshot reports a playing player. The dot
    // must light from the snapshot alone — no user interaction, no live
    // transition — which is exactly the "player already playing when I
    // connect" case that had no coverage before.
    const mediaBtn = page.getByRole("button", { name: "now playing" });
    await expect(mediaBtn).toHaveClass(/chrome-btn-playing/);
  });

  test("the lone seeded player opens full-screen, with no ‹ Players; back leaves the view", async ({ page }) => {
    await page.goto("/index.html", { waitUntil: "networkidle" });

    await page.getByRole("button", { name: "now playing" }).click();

    const region = page.getByRole("region", { name: "now playing" });
    await expect(region).toBeVisible();

    // One player: the view is that player's expanded view, not a list.
    const player = region.getByRole("region", { name: "VLC media player player" });
    await expect(player).toBeVisible();
    await expect(region.locator(".nowplaying-row")).toHaveCount(0);
    await expect(player.getByRole("button", { name: "Back to players" })).toHaveCount(0);
    await expect(player.locator(".nowplaying-xtitle")).toHaveText(SEED_TITLE);
    await expect(player.locator(".nowplaying-xsubtitle")).toHaveText(SEED_ARTIST);
    // Album and track number (#231), from the seed's album / track_number.
    await expect(player.locator(".nowplaying-xalbum")).toHaveText("Hermetic Hits · Track 3");

    // A playing player shows a Pause control (the button's accessible name
    // flips to "Pause" while playing); prev/next are enabled because the
    // seed sets can_go_previous / can_go_next.
    await expect(player.getByRole("button", { name: "Pause" })).toBeVisible();
    await expect(player.getByRole("button", { name: "Previous" })).toBeEnabled();
    await expect(player.getByRole("button", { name: "Next" })).toBeEnabled();
    // ±10 s skips (MPRIS SetPosition / Seek); the seed reports CanSeek = true.
    await expect(player.getByRole("button", { name: "Back 10 seconds" })).toBeEnabled();
    await expect(player.getByRole("button", { name: "Forward 10 seconds" })).toBeEnabled();

    // No player history entry: one back gesture leaves the now-playing view.
    await page.goBack();
    await expect(region).toHaveCount(0);
  });

  test("the expanded player shows the seeded art, served by the daemon's art proxy", async ({ page }) => {
    await page.goto("/index.html", { waitUntil: "networkidle" });
    const artResponse = page.waitForResponse((r) => new URL(r.url()).pathname === "/mpris/vlc/art");
    await page.getByRole("button", { name: "now playing" }).click();
    const response = await artResponse;
    expect(response.status()).toBe(200);
    expect(response.headers()["content-type"]).toBe("image/png");

    const art = page
      .getByRole("region", { name: "VLC media player player" })
      .locator(".nowplaying-xart img");
    // The real Firefox capture in fixtures/art/, not a stand-in.
    await expect
      .poll(() => art.evaluate((img: HTMLImageElement) => [img.naturalWidth, img.naturalHeight]))
      .toEqual([336, 188]);
  });

  test("with several players, a tapped row opens its player; ‹ Players and browser back return to the list", async ({ page }) => {
    // The e2e seed is a single VLC row, which now opens full-screen, so the
    // list comes from the backend-free ``?demo=mpris`` rows instead.
    await page.goto("/index.html?demo=mpris", { waitUntil: "networkidle" });
    const region = page.getByRole("region", { name: "now playing" });
    const rows = region.locator(".nowplaying-row");
    await expect(rows).toHaveCount(6);
    // The ±10 s skips live in the expanded player, not the rows (#227).
    await expect(region.getByRole("button", { name: /10 seconds/ })).toHaveCount(0);

    await region.getByRole("button", { name: /^Open Spotify/ }).click();
    const player = page.getByRole("region", { name: "Spotify player" });
    await expect(player).toBeVisible();
    await expect(rows).toHaveCount(0);

    await player.getByRole("button", { name: "Back to players" }).click();
    await expect(player).toHaveCount(0);
    await expect(rows).toHaveCount(6);

    // The browser / Android back gesture closes the player.
    await region.getByRole("button", { name: /^Open Spotify/ }).click();
    await expect(player).toBeVisible();
    await page.goBack();
    await expect(player).toHaveCount(0);
    await expect(rows).toHaveCount(6);
  });

  test("speed chips: in-range chips, a tap sets the rate and the highlight follows the daemon", async ({ page }) => {
    await page.goto("/index.html", { waitUntil: "networkidle" });
    await page.getByRole("button", { name: "now playing" }).click();
    // The lone seeded player opens full-screen. (Speed is expanded-only,
    // never on a list row — covered by the unit tests.)
    const player = page.getByRole("region", { name: "VLC media player player" });
    // The seed reports VLC's real range (0.032–32), so every chip fits.
    const speed = player.getByRole("group", { name: "Playback speed" });
    await expect(speed.getByRole("button")).toHaveText(["0.75×", "1×", "1.25×", "1.5×", "2×"]);
    await expect(speed.getByRole("button", { name: "Speed 1×" })).toHaveAttribute("aria-pressed", "true");

    // The seeded fake backend applies the daemon's clamp rule, and the
    // media pump re-sends the row, so the highlight moves on read-back.
    await speed.getByRole("button", { name: "Speed 1.5×" }).click();
    await expect(speed.getByRole("button", { name: "Speed 1.5×" })).toHaveAttribute("aria-pressed", "true");
    await expect(speed.getByRole("button", { name: "Speed 1×" })).toHaveAttribute("aria-pressed", "false");

    // Put it back: the fixture daemon is shared with the other specs.
    await speed.getByRole("button", { name: "Speed 1×" }).click();
    await expect(speed.getByRole("button", { name: "Speed 1×" })).toHaveAttribute("aria-pressed", "true");
  });

  test("the expanded player's scrubber sends one seek on release, not one per drag step", async ({ page, request }) => {
    // The fake backend publishes a ``command`` diagnostic per media command
    // (as the real one does), so the ring buffer shows exactly what the
    // drag sent over the websocket. A seek never moves its seeded state.
    const seeks = async () => {
      const body = await (await request.get("/mpris/events/recent?limit=256")).json();
      return (body.events as { kind: string; row_id: string; data: { command?: string; value?: number } }[])
        .filter((e) => e.kind === "command" && e.data.command === "seek");
    };
    const before = (await seeks()).length;

    await page.goto("/index.html", { waitUntil: "networkidle" });
    await page.getByRole("button", { name: "now playing" }).click();
    const player = page.getByRole("region", { name: "VLC media player player" });
    const scrubber = player.getByRole("slider", { name: "Playback position" });
    await expect(scrubber).toBeEnabled();
    // The seed: 30 s into a 200 s track.
    await expect(scrubber).toHaveAttribute("max", "200");
    const start = Number(await scrubber.inputValue());
    expect(start).toBeGreaterThanOrEqual(30);
    expect(start).toBeLessThan(40);

    // Drag from the left third to three-quarters, in several steps.
    const box = (await scrubber.boundingBox())!;
    const y = box.y + box.height / 2;
    await page.mouse.move(box.x + box.width * 0.3, y);
    await page.mouse.down();
    for (const f of [0.4, 0.5, 0.6, 0.7, 0.75]) {
      await page.mouse.move(box.x + box.width * f, y, { steps: 3 });
    }
    // Mid-drag: the thumb follows the finger and nothing has been sent.
    const dragged = Number(await scrubber.inputValue());
    expect(dragged).toBeGreaterThan(120);
    expect((await seeks()).length).toBe(before);
    await page.mouse.up();

    await expect.poll(async () => (await seeks()).length).toBe(before + 1);
    const [sent] = (await seeks()).slice(before);
    expect(sent.row_id).toBe("vlc");
    expect(sent.data.value).toBeCloseTo(dragged, 0);
    // The released thumb holds where it was dropped (the fake never
    // confirms it, so it would fall back after a few seconds).
    expect(Number(await scrubber.inputValue())).toBeGreaterThan(120);
  });

  test("the seeded player's position starts where the daemon said and advances", async ({ page }) => {
    await page.goto("/index.html", { waitUntil: "networkidle" });
    await page.getByRole("button", { name: "now playing" }).click();

    // The seed reports 30 s into a 200 s track at 1x (#226). The daemon
    // sends that once — a fake backend never changes — so any movement
    // is the client extrapolating from the frame's receive time.
    const scrubber = page
      .getByRole("region", { name: "VLC media player player" })
      .getByRole("slider", { name: "Playback position" });
    await expect(scrubber).toHaveAttribute("max", "200");
    const start = Number(await scrubber.inputValue());
    expect(start).toBeGreaterThanOrEqual(30);
    expect(start).toBeLessThan(40);
    await expect
      .poll(async () => Number(await scrubber.inputValue()), { timeout: 5000 })
      .toBeGreaterThanOrEqual(start + 2);
  });

  test("a playing row's progress line advances, pinned thin to the row's bottom edge", async ({ page }) => {
    // Rows need several players: the backend-free ``?demo=mpris`` fixture.
    // Its VLC row is playing, 83 s into a 320 s track.
    await page.goto("/index.html?demo=mpris", { waitUntil: "networkidle" });
    const row = page.locator('.nowplaying-row[data-row-id="mpris.vlc"]');
    const bar = row.getByRole("progressbar", { name: "Track position" });
    await expect(bar).toHaveAttribute("aria-valuemax", "320");
    const start = Number(await bar.getAttribute("aria-valuenow"));
    expect(start).toBeGreaterThanOrEqual(83);
    await expect
      .poll(async () => Number(await bar.getAttribute("aria-valuenow")), { timeout: 5000 })
      .toBeGreaterThanOrEqual(start + 2);
    // A thin passive strip pinned to the row's bottom edge, inside the row.
    const [barBox, rowBox] = [await bar.boundingBox(), await row.boundingBox()];
    expect(barBox && rowBox).toBeTruthy();
    expect(barBox!.height).toBeLessThanOrEqual(4);
    expect(barBox!.y + barBox!.height).toBeLessThanOrEqual(rowBox!.y + rowBox!.height + 1);
    expect(barBox!.y + barBox!.height).toBeGreaterThanOrEqual(rowBox!.y + rowBox!.height - 2);
  });

  test("the expanded header's app name brings the player to the front", async ({ page }) => {
    // --no-focus: no window list, so this is the MPRIS ``Raise`` fallback
    // the seed's ``can_raise`` (CanRaise) allows (#233). The fake backend
    // records the command and ``/metrics`` counts it.
    const raises = async () => {
      const text = await (await page.request.get("/metrics")).text();
      return Number(text.match(/deckd_mpris_command_total\{command="raise"\} (\d+)/)?.[1] ?? 0);
    };
    await page.goto("/index.html", { waitUntil: "networkidle" });
    const before = await raises();
    await page.getByRole("button", { name: "now playing" }).click();
    const raise = page.getByRole("button", { name: "Show VLC media player on the desktop" });
    await expect(raise).toHaveText("VLC media player");
    await raise.click();
    await expect.poll(raises).toBe(before + 1);
  });

  test("the expanded player's volume slider sets the player's own volume and shows the read-back", async ({ page }) => {
    await page.goto("/index.html", { waitUntil: "networkidle" });
    await page.getByRole("button", { name: "now playing" }).click();
    // The lone seeded player opens full-screen. (Volume is expanded-only,
    // never on a list row — covered by the unit tests.)
    const player = page.getByRole("region", { name: "VLC media player player" });
    const volume = player.getByRole("slider", { name: "Volume" });
    // The seed reports volume 70.
    await expect(volume).toHaveValue("70");

    const daemonVolume = async () => {
      const res = await page.request.get("/mpris/players");
      const body = (await res.json()) as { players: { row_id: string; volume: number | null }[] };
      return body.players.find((p) => p.row_id === "vlc")?.volume;
    };
    try {
      await volume.fill("35");
      // The seeded fake honours the write like a real player; the daemon
      // caches the read-back and broadcasts it.
      await expect.poll(daemonVolume).toBe(35);
      // Past the client's hold the slider shows the daemon's value — the
      // one we picked.
      await page.waitForTimeout(1700);
      await expect(volume).toHaveValue("35");
      await expect(player.locator(".nowplaying-volume output")).toHaveText("35");
    } finally {
      // The e2e daemon is shared across specs: put the seed value back.
      await volume.fill("70");
      await expect.poll(daemonVolume).toBe(70);
    }
  });
});
