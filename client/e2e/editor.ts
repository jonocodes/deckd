import type { Page } from "@playwright/test";

export async function openEditor(page: Page) {
  await page.goto("/index.html", { waitUntil: "networkidle" });
  await page.getByRole("button", { name: "settings" }).click();
  await page.getByRole("button", { name: /edit deck/i }).click();
  await page.locator(".editor-header").waitFor();
}
