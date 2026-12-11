/** #216: a new deck's theme, icon and jogstrip used to be dropped on the
 *  first save (POST /decks sent only match/display_name/widgets/overflow).
 *  Own file because picking an icon needs the virtual-list mock below,
 *  which the rest of the editor tests don't want. */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { Editor } from "./Editor";

vi.mock("@tanstack/react-virtual", () => ({
  useVirtualizer: ({ count }: { count: number }) => {
    const items = Array.from({ length: Math.min(count, 10) }, (_, i) => ({ key: `row-${i}`, index: i, start: i * 56, size: 56 }));
    return { getVirtualItems: () => items, getTotalSize: () => count * 56, measure: () => {} };
  },
}));

const send = vi.fn();
const onExit = vi.fn();
const MOCK_DECKS = [
  { id: "firefox", match: ["firefox"], display_name: "Firefox", widgets: [] },
];

beforeAll(() => {
  (globalThis as Record<string, unknown>).ResizeObserver = function () {
    return { observe() {}, disconnect() {}, unobserve() {} };
  };
});

describe("Editor — new deck keeps its deck-level fields (#216)", () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("sends theme, icon and jogstrip on create, and keeps them after save", async () => {
    const fetchSpy = vi.fn().mockImplementation(async (_url: string, init: { body: string }) => {
      const sent = JSON.parse(init.body);
      return { ok: true, json: async () => ({ ok: true, deck: { id: "newapp", ...sent } }) };
    });
    vi.stubGlobal("fetch", fetchSpy);
    render(
      <Editor
        deck={{ type: "deck", app: "firefox", jogstrip_enabled: true, widgets: [] }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "select deck to edit" }));
    fireEvent.click(screen.getByText("New deck"));
    fireEvent.change(screen.getByPlaceholderText("e.g. firefox or title:*YouTube*"), { target: { value: "newapp" } });
    fireEvent.click(screen.getByRole("button", { name: "Create deck" }));

    fireEvent.change(screen.getByPlaceholderText("e.g. #ff7139 or hsl(...)"), { target: { value: "#123456" } });
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: "Browse icons…" }));
    fireEvent.change(screen.getByPlaceholderText("Search Lucide icons…"), { target: { value: "rocket" } });
    fireEvent.click(await screen.findByRole("button", { name: "rocket" }));

    fireEvent.click(screen.getByRole("button", { name: "save deck" }));
    await waitFor(() => expect(fetchSpy).toHaveBeenCalled());
    const body = JSON.parse(fetchSpy.mock.calls[0][1].body as string);
    expect(body.theme).toBe("#123456");
    expect(body.jogstrip).toBe(false);
    expect(body.icon).toEqual({ source: "lucide", name: "rocket" });

    // After save the panel shows the saved deck, still with its fields.
    // (The editor leaves new-deck mode for the saved deck, re-reading its
    // fields from the deck list — that re-read is what used to blank them.)
    await waitFor(() => expect(screen.queryByText("New deck")).toBeNull());
    expect((screen.getByPlaceholderText("e.g. #ff7139 or hsl(...)") as HTMLInputElement).value).toBe("#123456");
    expect((screen.getByRole("checkbox") as HTMLInputElement).checked).toBe(false);
  });
});
