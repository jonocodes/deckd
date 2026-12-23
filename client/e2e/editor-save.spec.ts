import { test, expect, type Page } from "@playwright/test";

async function enterEditor(page: Page) {
  await page.getByRole("button", { name: "settings" }).click();
  await page.getByRole("button", { name: /edit deck/i }).click();
  await page.locator(".editor-header").waitFor();
}

interface DeckEntry {
  id: string;
  widgets: { id: string; label?: string }[];
}

interface DeckListResponse {
  ok: boolean;
  decks: DeckEntry[];
}

test.describe("editor save cycle (e2e)", () => {
  test("opens editor, edits a label, saves, persists across reload", async ({
    page,
    request,
  }) => {
    await page.goto("/index.html", { waitUntil: "networkidle" });

    // The e2e daemon only has default.yaml + editor.yaml, so the active deck
    // is "default" regardless of host focus.
    await enterEditor(page);
    await page.locator(".editor-canvas-grid").waitFor();

    const cell = page.locator(".editor-canvas-cell").first();
    await cell.waitFor();
    const widgetId = (await cell.getAttribute("data-widget-id")) ?? "";
    await cell.click();
    await expect(page.getByRole("heading", { name: "Button" })).toBeVisible();

    // The Label input is the first text field under "Label" text.
    await page.locator("text=Label").locator("..").locator("input").fill("E2E test");
    await page.getByRole("button", { name: "save deck" }).click();
    await expect(page.getByText("Saved")).toBeVisible({ timeout: 10000 });

    await expect.poll(async () => {
      const res = await request.get("/decks");
      const body: DeckListResponse = await res.json();
      const deck = body.decks.find((l) => l.id === "default");
      return deck?.widgets.find((w) => w.id === widgetId)?.label;
    }).toBe("E2E test");

    // Restore: clearing the label omits it from the saved widget.
    await page.locator(`[data-widget-id="${widgetId}"]`).click();
    const labelInput = page.locator("text=Label").locator("..").locator("input");
    await labelInput.fill("");
    await page.getByRole("button", { name: "save deck" }).click();
    await expect(page.getByText("Saved")).toBeVisible({ timeout: 10000 });
  });

  test("palette insert mints an id, saves, and deletes cleanly", async ({
    page,
    request,
  }) => {
    await page.goto("/index.html", { waitUntil: "networkidle" });
    await enterEditor(page);
    await page.locator(".editor-canvas-grid").waitFor();

    // Palette click appends a minted widget and selects it.
    await page.getByRole("button", { name: "add button" }).click();
    await page.locator('[data-widget-id="button-1"]').waitFor();
    await expect(page.locator(".prop-field-input").first()).toHaveValue("button-1");

    await page.locator("text=Label").locator("..").locator("input").fill("E2E added");
    await page.getByRole("button", { name: "save deck" }).click();
    await expect(page.getByText("Saved")).toBeVisible({ timeout: 10000 });

    await expect.poll(async () => {
      const res = await request.get("/decks");
      const body: DeckListResponse = await res.json();
      const deck = body.decks.find((l) => l.id === "default");
      return deck?.widgets.find((w) => w.id === "button-1")?.label;
    }).toBe("E2E added");

    // Clean up so the fixture deck is unchanged for the next run.
    await page.locator('[data-widget-id="button-1"]').click();
    await page.getByText("Delete widget").click();
    await page.getByRole("button", { name: "save deck" }).click();
    await expect(page.getByText("Saved")).toBeVisible({ timeout: 10000 });

    await expect.poll(async () => {
      const res = await request.get("/decks");
      const body: DeckListResponse = await res.json();
      const deck = body.decks.find((l) => l.id === "default");
      return deck?.widgets.some((w) => w.id === "button-1");
    }).toBe(false);
  });
});
