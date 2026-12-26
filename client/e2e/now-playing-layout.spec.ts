import { expect, test, type Page } from "@playwright/test";

async function openPlayer(
  page: Page,
  { app, width, height, volumeAndSpeed = false }: {
    app: "VLC" | "Firefox";
    width?: number;
    height?: number;
    volumeAndSpeed?: boolean;
  },
) {
  // Adapt the fake MPRIS row delivered by the fixture daemon. Art is a
  // synthetic single-color image, so no live media or network is needed.
  await page.routeWebSocket("**/ws", (socket) => {
    const server = socket.connectToServer();
    server.onMessage((message) => {
      if (typeof message !== "string") {
        socket.send(message);
        return;
      }
      const frame = JSON.parse(message);
      if (frame.type === "media_state" && frame.id === "mpris.vlc") {
        frame.app_name = app;
        frame.desktop_entry = app.toLowerCase();
        frame.art_token = "layout-test";
        if (!volumeAndSpeed) {
          delete frame.volume;
          delete frame.minimum_rate;
          delete frame.maximum_rate;
        }
        socket.send(JSON.stringify(frame));
        return;
      }
      socket.send(message);
    });
  });
  await page.route("**/mpris/vlc/art?*", (route) =>
    width && height
      ? route.fulfill({
          contentType: "image/svg+xml",
          body: `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}"><rect width="100%" height="100%" fill="#16849d"/></svg>`,
        })
      : route.fulfill({ status: 404 }),
  );
  await page.goto("/index.html");
  await page.getByRole("button", { name: "now playing" }).click();
  return page.getByRole("region", { name: `${app} player` });
}

for (const volumeAndSpeed of [false, true]) {
  test(`844×390: VLC transport is in view with extra rows ${volumeAndSpeed ? "shown" : "hidden"}`, async ({ page }) => {
    await page.setViewportSize({ width: 844, height: 390 });
    const player = await openPlayer(page, { app: "VLC", width: 256, height: 256, volumeAndSpeed });
    const art = player.locator(".nowplaying-xart");
    await expect(art.locator("img")).toBeInViewport({ ratio: 1 });
    const title = player.locator(".nowplaying-xmeta");
    await expect(title).toBeVisible();
    const [artBox, titleBox] = await Promise.all([art.boundingBox(), title.boundingBox()]);
    expect(artBox!.x + artBox!.width).toBeLessThan(titleBox!.x);
    expect(artBox!.width / artBox!.height).toBeCloseTo(1, 2);

    for (const label of ["Pause", "Back 10 seconds", "Forward 10 seconds"]) {
      await expect(player.getByRole("button", { name: label, exact: true })).toBeInViewport({ ratio: 1 });
    }
    await expect(player.locator(".nowplaying-volume")).toHaveCount(volumeAndSpeed ? 1 : 0);
    await expect(player.locator(".nowplaying-speed")).toHaveCount(volumeAndSpeed ? 1 : 0);
  });
}

for (const fixture of [
  { name: "wide thumbnail", width: 320, height: 180, ratio: 16 / 9 },
  { name: "banner", width: 400, height: 100, ratio: 16 / 9 },
  { name: "broken image fallback", ratio: 1 },
]) {
  test(`portrait Firefox: ${fixture.name} keeps the correct art ratio`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const player = await openPlayer(page, { app: "Firefox", ...fixture });
    const art = player.locator(".nowplaying-xart");
    const controls = player.locator(".nowplaying-xcontrols");
    await expect(art.locator(fixture.width ? "img" : "svg")).toBeVisible();
    await expect.poll(() => art.evaluate((el) => {
      const { width, height } = el.getBoundingClientRect();
      return width / height;
    })).toBeCloseTo(fixture.ratio, 2);
    const [artBox, controlsBox] = await Promise.all([art.boundingBox(), controls.boundingBox()]);
    expect(artBox!.y + artBox!.height).toBeLessThan(controlsBox!.y);
    if (fixture.width) expect(artBox!.width).toBeCloseTo(controlsBox!.width, 0);
  });
}

for (const [width, height] of [[500, 450], [560, 560]]) {
  test(`${width}×${height} Firefox: wide art keeps the single-column transport in view`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    const player = await openPlayer(page, { app: "Firefox", width: 320, height: 180 });
    const art = player.locator(".nowplaying-xart");
    const controls = player.locator(".nowplaying-xcontrols");
    await expect(art).toHaveAttribute("data-wide", "");
    const [artBox, controlsBox] = await Promise.all([art.boundingBox(), controls.boundingBox()]);
    expect(artBox!.y + artBox!.height).toBeLessThan(controlsBox!.y);
    expect(artBox!.width / artBox!.height).toBeCloseTo(16 / 9, 2);
    for (const label of ["Pause", "Back 10 seconds", "Forward 10 seconds"]) {
      await expect(player.getByRole("button", { name: label, exact: true })).toBeInViewport({ ratio: 1 });
    }
  });
}
