import { test, expect } from "./test.js";

const viewports = [
  { width: 320, height: 640 },
  { width: 375, height: 667 },
  { width: 667, height: 375 },
  { width: 1280, height: 800 },
];

for (const viewport of viewports) {
  test.describe(`icon picker at ${viewport.width}x${viewport.height}`, () => {
    test.use({ viewport });

    test("dialog stays on screen", async ({ page }) => {
      await page.goto("/index.html", { waitUntil: "networkidle" });
      await page.getByRole("button", { name: "settings" }).click();
      await page.getByRole("button", { name: /edit deck/i }).click();
      await page.locator(".editor-canvas-cell").first().click();
      await page.locator(".icon-picker-trigger").click();

      const dialog = page.locator(".icon-picker");
      await expect(dialog).toBeVisible();
      const box = await dialog.boundingBox();
      expect(box, "no bounding box for the icon picker").not.toBeNull();
      const { x, y, width, height } = box!;
      expect(x, "left edge").toBeGreaterThanOrEqual(0);
      expect(x + width, "right edge").toBeLessThanOrEqual(viewport.width);
      expect(y, "top edge").toBeGreaterThanOrEqual(0);
      expect(y + height, "bottom edge").toBeLessThanOrEqual(viewport.height);
      await expect(dialog.locator(".icon-picker-item").first()).toBeInViewport({ ratio: 1 });
    });
  });
}
