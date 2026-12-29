import { test, expect } from "./test.js";

const viewports = [
  { width: 320, height: 640 },
  { width: 375, height: 667 },
  { width: 412, height: 915 },
  { width: 667, height: 375 },
  { width: 740, height: 360 },
  { width: 1280, height: 800 },
];

for (const viewport of viewports) {
  test.describe(`deck picker at ${viewport.width}x${viewport.height}`, () => {
    test.use({ viewport });

    test("list stays on screen", async ({ page }) => {
      await page.goto("/index.html", { waitUntil: "networkidle" });
      await page.getByRole("button", { name: "settings" }).click();
      await page.getByRole("button", { name: /edit deck/i }).click();
      await page.getByRole("button", { name: "select deck to edit" }).click();

      const list = page.locator(".editor-picker-list");
      await expect(list).toBeVisible();
      const box = await list.boundingBox();
      expect(box, "no bounding box for the picker list").not.toBeNull();
      const { x, y, width } = box!;
      expect(x, "left edge").toBeGreaterThanOrEqual(0);
      expect(x + width, "right edge").toBeLessThanOrEqual(viewport.width);
      // The fixture has too few decks to fill the list, so check its cap.
      const maxHeight = await list.evaluate((el) => parseFloat(getComputedStyle(el).maxHeight));
      expect(y + maxHeight, "bottom edge at full height").toBeLessThanOrEqual(viewport.height);
    });
  });
}
