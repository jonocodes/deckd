import { test, expect } from "./test.js";

for (const viewport of [
  { width: 320, height: 640 },
  { width: 375, height: 667 },
  { width: 1280, height: 800 },
]) {
  test(`deck picker list stays on screen at ${viewport.width}px`, async ({ page }) => {
    await page.setViewportSize(viewport);
    await page.goto("/index.html", { waitUntil: "networkidle" });
    await page.getByRole("button", { name: "settings" }).click();
    await page.getByRole("button", { name: /edit deck/i }).click();
    await page.getByRole("button", { name: "select deck to edit" }).click();

    const box = await page.locator(".editor-picker-list").boundingBox();
    expect(box).not.toBeNull();
    expect(box!.x).toBeGreaterThanOrEqual(0);
    expect(box!.x + box!.width).toBeLessThanOrEqual(viewport.width);
  });
}
