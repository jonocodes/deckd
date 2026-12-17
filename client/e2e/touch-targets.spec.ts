import { test, expect, type Locator } from "@playwright/test";

/** Browser-level touch-target coverage (issue #61).
 *
 * The ticket's acceptance criteria are geometric, so the strongest
 * check is a real layout engine measuring boxes at a phone-sized
 * viewport — not the CSS-text guard in ``touch-targets.test.ts``.
 * Chromium (the e2e browser) uses the same Blink layout as Chrome on
 * Android, so a 44x44 measurement here is the behaviour a phone gets.
 *
 * The fixture daemon serves a default deck plus a seeded fake MPRIS
 * player (see ``playwright.config.ts``), so every surface under test
 * renders without a real desktop.
 */

const MIN = 44;
/** Allow sub-pixel rounding without letting a genuinely-under control through. */
const EPS = 0.5;

type Box = { x: number; y: number; width: number; height: number };

async function boxes(locator: Locator): Promise<Box[]> {
  const count = await locator.count();
  const out: Box[] = [];
  for (let i = 0; i < count; i++) {
    const box = await locator.nth(i).boundingBox();
    expect(box, `no bounding box for element ${i}`).not.toBeNull();
    out.push(box as Box);
  }
  return out;
}

function expectMinTarget(box: Box, label: string) {
  expect(box.width, `${label} width`).toBeGreaterThanOrEqual(MIN - EPS);
  expect(box.height, `${label} height`).toBeGreaterThanOrEqual(MIN - EPS);
}

/** No two controls may overlap — the "tap never lands on a neighbour"
 *  criterion, checked across every pair regardless of row wrapping. */
function expectNoOverlap(boxesToCheck: Box[], label: string) {
  for (let i = 0; i < boxesToCheck.length; i++) {
    for (let j = i + 1; j < boxesToCheck.length; j++) {
      const a = boxesToCheck[i];
      const b = boxesToCheck[j];
      const separated =
        a.x + a.width <= b.x + EPS ||
        b.x + b.width <= a.x + EPS ||
        a.y + a.height <= b.y + EPS ||
        b.y + b.height <= a.y + EPS;
      expect(separated, `${label}: controls ${i} and ${j} overlap`).toBe(true);
    }
  }
}

test.describe("touch targets (issue #61) at 375x667", () => {
  test.use({ viewport: { width: 375, height: 667 } });

  test("every bottom-chrome button is at least 44x44", async ({ page }) => {
    await page.goto("/index.html", { waitUntil: "networkidle" });
    const buttons = page.locator(".chrome-bottom .chrome-btn");
    const measured = await boxes(buttons);
    expect(measured.length).toBeGreaterThanOrEqual(4);
    measured.forEach((box, i) => expectMinTarget(box, `chrome button ${i}`));
    expectNoOverlap(measured, "chrome buttons");
  });

  test("adjacent bottom-chrome buttons keep at least 8px between them", async ({ page }) => {
    await page.goto("/index.html", { waitUntil: "networkidle" });
    const measured = await boxes(page.locator(".chrome-bottom .chrome-btn"));
    for (let i = 1; i < measured.length; i++) {
      const prev = measured[i - 1];
      const gap = measured[i].x - (prev.x + prev.width);
      expect(gap, `gap between chrome buttons ${i - 1} and ${i}`).toBeGreaterThanOrEqual(8 - EPS);
    }
  });

  test("manual-control keys are 44x44 and laid out 4+4 with the arrows on top", async ({ page }) => {
    await page.goto("/index.html", { waitUntil: "networkidle" });
    await page.getByRole("button", { name: "manual control" }).click();
    await page.locator(".manual-control").waitFor();
    // The jogstrip stays available for scrolling in this view.
    await expect(page.locator(".chrome-jogstrip")).toHaveCount(1);
    const measured = await boxes(page.locator(".kbd-strip-btn"));
    expect(measured).toHaveLength(8);
    measured.forEach((box, i) => expectMinTarget(box, `key button ${i}`));
    // DOM order is arrows first: 0-3 on the top row, 4-7 on the bottom.
    measured.slice(0, 4).forEach((box, i) =>
      expect(Math.abs(box.y - measured[0].y), `top-row key ${i}`).toBeLessThan(1),
    );
    measured.slice(4).forEach((box, i) =>
      expect(Math.abs(box.y - measured[4].y), `bottom-row key ${i}`).toBeLessThan(1),
    );
    expect(measured[4].y).toBeGreaterThan(measured[0].y + 1);
    expectNoOverlap(measured, "manual-control keys");
  });

  test("settings sliders and toggles expose a 44px tap area", async ({ page }) => {
    await page.goto("/index.html", { waitUntil: "networkidle" });
    await page.getByRole("button", { name: "settings" }).click();
    await expect(page.getByRole("region", { name: "Settings" })).toBeVisible();

    const sliders = await boxes(page.locator(".settings .slider"));
    expect(sliders.length).toBeGreaterThanOrEqual(5);
    sliders.forEach((box, i) => {
      expect(box.height, `settings slider ${i} height`).toBeGreaterThanOrEqual(MIN - EPS);
      expect(box.width, `settings slider ${i} width`).toBeGreaterThanOrEqual(MIN - EPS);
    });

    const toggles = await boxes(page.locator(".settings .toggle"));
    expect(toggles.length).toBeGreaterThan(0);
    toggles.forEach((box, i) => expectMinTarget(box, `settings toggle ${i}`));
  });

  test("now-playing rows: three 44x44 transport buttons beside a 44px open target", async ({ page }) => {
    // The e2e seed's lone player opens full-screen, so rows come from the
    // backend-free ``?demo=mpris`` fixture (several players).
    await page.goto("/index.html?demo=mpris", { waitUntil: "networkidle" });
    const row = page.locator(".nowplaying-row").first();
    const transport = row.locator(".nowplaying-transport button");
    await expect(transport.first()).toBeVisible();
    const measured = await boxes(transport);
    // previous, play-pause, next — the ±10 s skips moved to the expanded
    // player (#227).
    expect(measured).toHaveLength(3);
    measured.forEach((box, i) => expectMinTarget(box, `transport button ${i}`));
    const open = (await row.locator(".nowplaying-open").boundingBox()) as Box;
    expect(open.height, "open target height").toBeGreaterThanOrEqual(MIN - EPS);
    expect(open.width, "open target width").toBeGreaterThanOrEqual(MIN - EPS);
    expectNoOverlap([open, ...measured], "now-playing row");
    // Three buttons fit beside the title on a phone: one line, all inside
    // the row (nothing clipped or pushed off-screen).
    const rowBox = (await row.boundingBox()) as Box;
    measured.forEach((box, i) => {
      expect(Math.abs(box.y - measured[0].y), `transport button ${i} on one line`).toBeLessThan(1);
      expect(box.x, `transport button ${i} left`).toBeGreaterThanOrEqual(rowBox.x - EPS);
      expect(box.x + box.width, `transport button ${i} right`).toBeLessThanOrEqual(
        rowBox.x + rowBox.width + EPS,
      );
    });
  });

  test("expanded player controls are at least 44x44, apart, and on screen", async ({ page }) => {
    await page.goto("/index.html", { waitUntil: "networkidle" });
    // The lone seeded player opens full-screen: no ‹ Players.
    await page.getByRole("button", { name: "now playing" }).click();
    const player = page.locator(".nowplaying-expanded");
    await expect(player).toBeVisible();
    const buttons = await boxes(player.locator("button"));
    // The app name's bring-to-front button (#233; the seed reports
    // CanRaise), previous, back 10 s, play-pause, forward 10 s, next, and
    // the five speed chips (#230; the seed reports VLC's 0.032–32 range).
    expect(buttons).toHaveLength(11);
    // Plus two sliders, in DOM order: the position scrubber (#228; a 44px
    // tall hit area, the seed reports a length) and the volume slider
    // (#229; the seed reports a volume).
    const sliders = await boxes(player.locator('input[type="range"]'));
    expect(sliders).toHaveLength(2);
    const measured = [...buttons, ...sliders];
    measured.forEach((box, i) => expectMinTarget(box, `expanded control ${i}`));
    expectNoOverlap(measured, "expanded player");
    // The whole 44px box takes the touch, not just its bounding box: the
    // elapsed / remaining times tuck under the slider (negative margin), so
    // nothing painted on top may swallow a tap near its edges.
    const [slider] = sliders;
    for (const dy of [2, slider.height / 2, slider.height - 2]) {
      for (const dx of [8, slider.width / 2, slider.width - 8]) {
        const hit = await page.evaluate(
          ([x, y]) => document.elementFromPoint(x, y)?.className ?? null,
          [slider.x + dx, slider.y + dy] as const,
        );
        expect(hit, `scrubber hit at (+${dx}, +${dy})`).toContain("nowplaying-scrub-input");
      }
    }
    // Every control is visible at 375x667 without scrolling: inside the
    // viewport and above the bottom chrome.
    const chrome = (await page.locator(".chrome-bottom").boundingBox()) as Box;
    measured.forEach((box, i) => {
      expect(box.x, `expanded control ${i} left`).toBeGreaterThanOrEqual(-EPS);
      expect(box.x + box.width, `expanded control ${i} right`).toBeLessThanOrEqual(375 + EPS);
      expect(box.y, `expanded control ${i} top`).toBeGreaterThanOrEqual(-EPS);
      expect(box.y + box.height, `expanded control ${i} bottom`).toBeLessThanOrEqual(chrome.y + EPS);
    });
  });

  test("a live stream's expanded transport is three 44x44 buttons, no ±10 s (#244)", async ({ page }) => {
    // The e2e seed is a single VLC row (it opens full-screen), so the live
    // fixture comes from the backend-free ``?demo=mpris`` rows instead: a
    // YouTube live stream in Chrome, with no ``duration``.
    await page.goto("/index.html?demo=mpris", { waitUntil: "networkidle" });
    await page
      .getByRole("region", { name: "now playing" })
      .getByRole("button", { name: /^Open Google Chrome/ })
      .click();
    const player = page.getByRole("region", { name: "Google Chrome player" });
    await expect(player).toBeVisible();
    // No length: LIVE instead of the scrubber, and the skips are hidden
    // rather than disabled.
    await expect(player.locator(".nowplaying-live")).toBeVisible();
    await expect(player.getByRole("button", { name: /10 seconds/ })).toHaveCount(0);
    const transport = player.locator(".nowplaying-transport button");
    await expect(transport).toHaveCount(3);
    expect(await transport.evaluateAll((els) => els.map((e) => e.getAttribute("aria-label")))).toEqual([
      "Previous",
      "Pause",
      "Next",
    ]);
    const measured = await boxes(transport);
    measured.forEach((box, i) => expectMinTarget(box, `live transport button ${i}`));
    expectNoOverlap(measured, "live transport");
    measured.forEach((box, i) => {
      expect(box.x, `live transport button ${i} left`).toBeGreaterThanOrEqual(-EPS);
      expect(box.x + box.width, `live transport button ${i} right`).toBeLessThanOrEqual(375 + EPS);
    });
  });
});
