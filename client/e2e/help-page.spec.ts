import { test, expect } from "@playwright/test";

test("standalone help.html renders without fetching either icon chunk", async ({ page }) => {
  const scripts: string[] = [];
  page.on("request", (req) => {
    if (req.resourceType() === "script") scripts.push(new URL(req.url()).pathname);
  });
  await page.goto("/help.html", { waitUntil: "networkidle" });
  await expect(page.locator(".help-page")).toBeVisible();
  expect(scripts.some((p) => p.includes("/react-"))).toBe(true);
  expect(scripts.filter((p) => /\/(lucide|simple-icons)-/.test(p))).toEqual([]);
});
