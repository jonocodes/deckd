import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { Editor } from "./Editor";
import type { ClientMessage, ServerDeck, Widget } from "./protocol";

const send = vi.fn<(msg: ClientMessage | { type: "select_view"; view: string } | { type: "clear_view" }) => void>();
const onExit = vi.fn();

const MOCK_DECKS = [
  {
    id: "firefox",
    match: ["firefox", "Firefox"],
    display_name: "Firefox",
    theme: "#ff7139",
    icon: { source: "simple-icons", name: "firefox" },
    widgets: [
      { id: "new-tab", kind: "button" as const, label: "New tab", icon: { source: "lucide", name: "plus" }, color: "#1e3a8a" },
    ],
  },
  {
    id: "youtube",
    match: ["firefox", "title:YouTube"],
    display_name: "YouTube",
    widgets: [
      { id: "play-pause", kind: "button" as const, label: "Play/Pause" },
    ],
  },
  {
    id: "editor",
    match: ["editor"],
    display_name: "Deck Editor",
    widgets: [],
  },
  {
    id: "default",
    match: ["default"],
    widgets: [
      { id: "open-url", kind: "button" as const, label: "Open example.com" },
      { id: "media-1", kind: "media" as const, label: "VLC" },
    ],
  },
];

// ResizeObserver is not available in jsdom.
let roCallback: ((entries: { contentRect: { width: number; height: number } }[]) => void) | null = null;

beforeAll(() => {
  // Use a named function so it can be used with `new`.
  function MockResizeObserver(cb: (entries: { contentRect: { width: number; height: number } }[]) => void) {
    roCallback = cb;
    return {
      observe: vi.fn(() => {
        if (roCallback) {
          roCallback([{ contentRect: { width: 600, height: 400 } }]);
        }
      }),
      disconnect: vi.fn(),
      unobserve: vi.fn(),
    };
  }
  (globalThis as Record<string, unknown>).ResizeObserver = MockResizeObserver;
});

afterAll(() => {
  delete (globalThis as Record<string, unknown>).ResizeObserver;
  roCallback = null;
});

describe("Editor — deck editor chrome view", () => {
  afterEach(cleanup);
  beforeEach(() => {
    send.mockReset();
    onExit.mockReset();
  });

  it("renders the three-pane shell with mock decks", () => {
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    expect(screen.getByRole("region", { name: "deck editor" })).toBeTruthy();
    expect(screen.getByRole("complementary", { name: "widget palette" })).toBeTruthy();
    expect(screen.getByRole("complementary", { name: "properties panel" })).toBeTruthy();
    expect(screen.getByText("Palette")).toBeTruthy();
    expect(screen.getByText("Deck")).toBeTruthy();
  });

  it("pre-selects the first non-editor deck", () => {
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    const trigger = screen.getByRole("button", { name: "select deck to edit" });
    expect(trigger.textContent).toContain("Firefox");
  });

  it("shows the active deck's identity when provided", () => {
    render(
      <Editor
        deck={{ type: "deck", app: "youtube", display_name: "YouTube", jogstrip_enabled: true, widgets: [] }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );
    const trigger = screen.getByRole("button", { name: "select deck to edit" });
    expect(trigger.textContent).toContain("YouTube");
  });

  it("falls back to the first mock deck when the active deck isn't in the list", () => {
    // Demo mode: the fixture's ``app`` ("Firefox (demo)") is not a mock deck id.
    render(
      <Editor
        deck={{ type: "deck", app: "Firefox (demo)", display_name: "Firefox", jogstrip_enabled: true, widgets: [] }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );
    const trigger = screen.getByRole("button", { name: "select deck to edit" });
    expect(trigger.textContent).toContain("Firefox");
    expect(screen.queryByText("No deck selected")).toBeNull();
  });

  it("opens and closes the deck picker", async () => {
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    const trigger = screen.getByRole("button", { name: "select deck to edit" });
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(trigger);
    expect(trigger.getAttribute("aria-expanded")).toBe("true");
    const listbox = screen.getByRole("listbox");
    expect(listbox).toBeTruthy();
    const options = listbox.querySelectorAll('[role="option"]');
    expect(options).toHaveLength(5);
    fireEvent.click(trigger);
    await waitFor(() => expect(trigger.getAttribute("aria-expanded")).toBe("false"));
  });

  it("selects a deck from the picker", () => {
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    const trigger = screen.getByRole("button", { name: "select deck to edit" });
    fireEvent.click(trigger);
    const youtubeOption = screen.getByText("YouTube");
    fireEvent.click(youtubeOption);
    expect(trigger.textContent).toContain("YouTube");
    expect(screen.getAllByText("YouTube").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/match: firefox, title:YouTube/)).toBeTruthy();
  });

  it("shows widget count for the selected deck", () => {
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    // Default selection is firefox (1 widget).
    expect(screen.getByText("1 widget")).toBeTruthy();
  });

  it("marks the editor deck entry as a chrome view", () => {
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    const trigger = screen.getByRole("button", { name: "select deck to edit" });
    fireEvent.click(trigger);
    const editorOption = screen.getByText("chrome view");
    expect(editorOption).toBeTruthy();
    expect(editorOption.closest("li")?.className).toContain("editor-picker-option-view");
  });

  it("exit button fires onExit and sends clear_view", () => {
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    const exitBtn = screen.getByRole("button", { name: "close editor" });
    fireEvent.click(exitBtn);
    expect(send).toHaveBeenCalledWith({ type: "clear_view" });
    expect(onExit).toHaveBeenCalled();
  });

  it("renders a save button", () => {
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    expect(screen.getByRole("button", { name: "save deck" })).toBeTruthy();
  });

  it("shows the title 'Edit deck' in the header", () => {
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    expect(screen.getByText("Edit deck")).toBeTruthy();
  });

  it("shows canvas placeholder when no mock decks provided and fetch fails", async () => {
    render(<Editor deck={null} send={send} onExit={onExit} />);
    const trigger = screen.getByRole("button", { name: "select deck to edit" });
    expect(trigger.textContent).toContain("Select deck");
    expect(screen.getByText("No deck selected")).toBeTruthy();
  });

  it("renders widget cells in the canvas with kind labels", () => {
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    // Firefox deck has one button: label "New tab", kind "BUTTON".
    expect(screen.getByText("New tab")).toBeTruthy();
    expect(screen.getByText("button")).toBeTruthy();
  });

  it("renders drag handles on canvas cells", () => {
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    const dragBtn = screen.getByLabelText("drag to reorder New tab");
    expect(dragBtn).toBeTruthy();
  });

  it("renders overflow toggle buttons", () => {
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    expect(screen.getByLabelText("shrink to fit")).toBeTruthy();
    expect(screen.getByLabelText("clip")).toBeTruthy();
  });

  it("renders viewport-preview width buttons", () => {
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    expect(screen.getByLabelText("preview at full width")).toBeTruthy();
    expect(screen.getByLabelText("preview at 480 width")).toBeTruthy();
    expect(screen.getByLabelText("preview at 360 width")).toBeTruthy();
  });

  it("shows empty state message when deck has no widgets", () => {
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    const trigger = screen.getByRole("button", { name: "select deck to edit" });
    fireEvent.click(trigger);
    // The editor deck has 0 widgets.
    const editorOption = screen.getByText("Deck Editor");
    fireEvent.click(editorOption);
    expect(screen.getByText("0 widgets")).toBeTruthy();
    expect(screen.getByText(/No widgets/)).toBeTruthy();
  });

  it("renders placeholder badge on unsupported widget kinds", () => {
    // Select the 'default' deck which has a 'media' widget.
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    const trigger = screen.getByRole("button", { name: "select deck to edit" });
    fireEvent.click(trigger);
    const defaultOption = screen.getByText("default");
    fireEvent.click(defaultOption);
    // 'default' has 2 widgets: button and media.
    expect(screen.getByText("2 widgets")).toBeTruthy();
    expect(screen.getByText("placeholder")).toBeTruthy();
    const mediaCell = screen.getByText("VLC").closest(".editor-canvas-cell");
    expect(mediaCell?.className).toContain("editor-canvas-cell-unsupported");
  });

  it("toggles overflow mode when clicking toolbar buttons", () => {
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    const shrinkBtn = screen.getByLabelText("shrink to fit");
    const clipBtn = screen.getByLabelText("clip");

    expect(shrinkBtn.getAttribute("aria-pressed")).toBe("true");
    expect(clipBtn.getAttribute("aria-pressed")).toBe("false");

    fireEvent.click(clipBtn);
    expect(shrinkBtn.getAttribute("aria-pressed")).toBe("false");
    expect(clipBtn.getAttribute("aria-pressed")).toBe("true");
  });

  it("activates a viewport-preview width button", () => {
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    const fullBtn = screen.getByLabelText("preview at full width");
    const btn480 = screen.getByLabelText("preview at 480 width");

    expect(fullBtn.getAttribute("aria-pressed")).toBe("true");
    expect(btn480.getAttribute("aria-pressed")).toBe("false");

    fireEvent.click(btn480);
    expect(btn480.getAttribute("aria-pressed")).toBe("true");
    expect(fullBtn.getAttribute("aria-pressed")).toBe("false");
  });

  it("save sends widgets and overflow in the PUT body", async () => {
    const fetchSpy = vi.fn().mockResolvedValue({ ok: true });
    vi.stubGlobal("fetch", fetchSpy);

    render(
      <Editor
        deck={{
          type: "deck",
          app: "firefox",
          display_name: "Firefox",
          jogstrip_enabled: true,
          widgets: [{ id: "new-tab", kind: "button" as const, label: "New tab" }],
          overflow: "shrink-to-fit",
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );

    const saveBtn = screen.getByRole("button", { name: "save deck" });
    fireEvent.click(saveBtn);

    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalled();
    });

    const callArgs = fetchSpy.mock.calls[0];
    const body = JSON.parse(callArgs[1].body as string);
    // The deck's full pattern list, not just its id (the mock has two).
    expect(body.match).toEqual(["firefox", "Firefox"]);
    expect(body.overflow).toBe("shrink-to-fit");
    expect(Array.isArray(body.widgets)).toBe(true);
    expect(body.widgets[0].id).toBe("new-tab");

    vi.unstubAllGlobals();
  });

  it("picker includes a 'New deck' entry with Plus icon", () => {
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    const trigger = screen.getByRole("button", { name: "select deck to edit" });
    fireEvent.click(trigger);
    const newOption = screen.getByText("New deck");
    expect(newOption).toBeTruthy();
  });

  it("clicking 'New deck' opens the manual creation form", () => {
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    const trigger = screen.getByRole("button", { name: "select deck to edit" });
    fireEvent.click(trigger);
    fireEvent.click(screen.getByText("New deck"));
    expect(screen.getByText("New deck")).toBeTruthy();
    expect(screen.getByPlaceholderText("e.g. firefox or title:*YouTube*")).toBeTruthy();
    expect(screen.getByPlaceholderText("(optional, derived from match)")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Create deck" })).toBeTruthy();
  });

  it("shows detect-and-offer prompt when app is 'default' with focused app", () => {
    render(
      <Editor
        deck={{
          type: "deck",
          app: "default",
          jogstrip_enabled: true,
          widgets: [{ id: "dummy", kind: "button" as const }],
          focused_app: { app_id: "org.example.App", wm_class: "example-app", title: "Example App", is_browser: false },
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );
    expect(screen.getByText(/No deck for example-app yet/)).toBeTruthy();
    const matchInput = screen.getByPlaceholderText("e.g. firefox or title:*YouTube*") as HTMLInputElement;
    expect(matchInput.value).toBe("example-app");
  });

  it("shows browser branch prompt when focused app is a browser", () => {
    render(
      <Editor
        deck={{
          type: "deck",
          app: "default",
          jogstrip_enabled: true,
          widgets: [{ id: "dummy", kind: "button" as const }],
          focused_app: { app_id: "firefox", wm_class: "firefox", title: "YouTube", is_browser: true },
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );
    expect(screen.getByText(/No deck for.*yet/)).toBeTruthy();
    expect(screen.getByText(/Deck for/)).toBeTruthy();
  });

  it("creates a new deck and saves via POST", async () => {
    const fetchSpy = vi.fn();
    fetchSpy.mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        ok: true,
        deck: {
          id: "example-app",
          match: ["example-app"],
          display_name: "Example App",
          widgets: [],
          overflow: "shrink-to-fit",
        },
      }),
    });
    vi.stubGlobal("fetch", fetchSpy);

    render(
      <Editor
        deck={{
          type: "deck",
          app: "default",
          jogstrip_enabled: true,
          widgets: [{ id: "dummy", kind: "button" as const }],
          focused_app: { app_id: "org.example.App", wm_class: "example-app", title: "Example App", is_browser: false },
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Create deck" }));

    expect(screen.getByText("New deck")).toBeTruthy();
    expect(screen.getByText("match: example-app")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "save deck" }));
    await waitFor(() => {
      const postCall = fetchSpy.mock.calls.find(
        (call: unknown[]) => {
          const arr = call as [string, { method: string; body: string }];
          return arr[1]?.method === "POST";
        },
      );
      expect(postCall).toBeTruthy();
      const body = JSON.parse((postCall as [string, { method: string; body: string }])[1].body);
      expect(body.match).toEqual(["example-app"]);
    });

    vi.unstubAllGlobals();
  });

  it("cancel button dismisses creation form", () => {
    render(
      <Editor
        deck={{
          type: "deck",
          app: "default",
          jogstrip_enabled: true,
          widgets: [{ id: "dummy", kind: "button" as const }],
          focused_app: { app_id: "org.example.App", wm_class: "example-app", title: "Example App", is_browser: false },
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );
    expect(screen.getByText(/No deck for/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    // The canvas placeholder shows because the default deck isn't in MOCK_DECKS.
    expect(screen.queryByText(/No deck for/)).toBeFalsy();
  });

  it("empty match disables the create button", () => {
    render(
      <Editor
        deck={{
          type: "deck",
          app: "default",
          jogstrip_enabled: true,
          widgets: [{ id: "dummy", kind: "button" as const }],
          focused_app: { app_id: "org.example.App", wm_class: "example-app", title: "Example App", is_browser: false },
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );
    const input = screen.getByPlaceholderText("e.g. firefox or title:*YouTube*") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "" } });
    expect((screen.getByRole("button", { name: "Create deck" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("entering new-deck mode resets deck-level edit fields (#104)", () => {
    // A brand-new deck has no theme/icon, so the previous deck's values must not linger.
    render(
      <Editor
        deck={{
          type: "deck",
          app: "firefox",
          display_name: "Firefox",
          theme: "#ff7139",
          icon: { source: "simple-icons", name: "firefox" },
          jogstrip_enabled: false,
          widgets: [{ id: "btn-1", kind: "button" as const }],
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );

    // The firefox deck loads with display_name/theme/icon set.
    expect((screen.getByPlaceholderText("(derived from match)") as HTMLInputElement).value).toBe("Firefox");
    expect(screen.getByDisplayValue("#ff7139")).toBeTruthy();

    const trigger = screen.getByRole("button", { name: "select deck to edit" });
    fireEvent.click(trigger);
    fireEvent.click(screen.getByText("New deck"));
    const matchInput = screen.getByPlaceholderText("e.g. firefox or title:*YouTube*");
    fireEvent.change(matchInput, { target: { value: "newapp" } });
    fireEvent.click(screen.getByRole("button", { name: "Create deck" }));

    const displayNameInput = screen.getByPlaceholderText("(derived from match)") as HTMLInputElement;
    expect(displayNameInput.value).toBe("newapp");
    const themeInput = screen.getByPlaceholderText("e.g. #ff7139 or hsl(...)") as HTMLInputElement;
    expect(themeInput.value).toBe("");
    const iconButton = screen.getByRole("button", { name: "Browse icons…" });
    expect(iconButton).toBeTruthy();
    const jogstripCheckbox = screen.getByRole("checkbox") as HTMLInputElement;
    expect(jogstripCheckbox.checked).toBe(true);
  });

  it("clicking the browser alt-button swaps match and display-name inputs", () => {
    render(
      <Editor
        deck={{
          type: "deck",
          app: "default",
          jogstrip_enabled: true,
          widgets: [{ id: "dummy", kind: "button" as const }],
          focused_app: {
            app_id: "firefox",
            wm_class: "firefox",
            title: "YouTube",
            is_browser: true,
          },
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );

    const matchInput = screen.getByPlaceholderText("e.g. firefox or title:*YouTube*") as HTMLInputElement;
    expect(matchInput.value).toBe("firefox");
    const altBtn = screen.getByRole("button", { name: /Deck for/ });
    fireEvent.click(altBtn);
    expect(matchInput.value).toBe("title:*YouTube*");
    const displayNameInput = screen.getByPlaceholderText("(optional, derived from match)") as HTMLInputElement;
    expect(displayNameInput.value).toBe("YouTube");
  });

  it("exit in new-deck mode shows the abandon confirm (#104)", () => {
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValueOnce(false);

    render(
      <Editor
        deck={{
          type: "deck",
          app: "default",
          jogstrip_enabled: true,
          widgets: [{ id: "dummy", kind: "button" as const }],
          focused_app: { app_id: "org.example.App", wm_class: "example-app", title: "Example App", is_browser: false },
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );

    // Enter new-deck mode via the detect-and-offer prompt.
    fireEvent.click(screen.getByRole("button", { name: "Create deck" }));

    // Exit must ask before abandoning the not-yet-saved draft.
    fireEvent.click(screen.getByRole("button", { name: "close editor" }));
    expect(confirmSpy).toHaveBeenCalledWith("Abandon this new deck? Nothing is saved yet.");
    expect(send).not.toHaveBeenCalledWith({ type: "clear_view" });
    expect(onExit).not.toHaveBeenCalled();

    confirmSpy.mockRestore();
  });

  it("shows deck-level fields in the properties panel when no widget is selected", () => {
    render(
      <Editor
        deck={{
          type: "deck",
          app: "firefox",
          display_name: "Firefox",
          theme: "#ff7139",
          jogstrip_enabled: true,
          widgets: [{ id: "btn-1", kind: "button" as const, label: "Test" }],
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );
    expect(screen.getByText("Deck")).toBeTruthy();
    expect(screen.getByText("Display name")).toBeTruthy();
  });

  it("shows widget properties when a canvas cell is clicked", () => {
    render(
      <Editor
        deck={{
          type: "deck",
          app: "firefox",
          display_name: "Firefox",
          jogstrip_enabled: true,
          widgets: [
            { id: "btn-1", kind: "button" as const, label: "Test button" },
          ],
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );
    const cell = document.querySelector('[data-widget-id="btn-1"]');
    expect(cell).toBeTruthy();
    fireEvent.click(cell!);
    expect(screen.getByRole("heading", { name: "Button" })).toBeTruthy();
    expect(screen.getByText("ID")).toBeTruthy();
    expect(screen.getByDisplayValue("btn-1")).toBeTruthy();
    expect(screen.getByDisplayValue("Test button")).toBeTruthy();
  });

  it("shows meter fields when a meter widget is selected", () => {
    render(
      <Editor
        deck={{
          type: "deck",
          app: "firefox",
          jogstrip_enabled: true,
          widgets: [
            {
              id: "meter-1",
              kind: "meter" as const,
              label: "CPU",
              source: "cpu_percent",
              min: 0,
              max: 100,
            },
          ],
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );
    const cell = document.querySelector('[data-widget-id="meter-1"]');
    fireEvent.click(cell!);
    expect(screen.getAllByText("Meter").length).toBeGreaterThanOrEqual(1);
    const sources = screen.getAllByText("Source");
    expect(sources.length).toBeGreaterThanOrEqual(1);
    expect(screen.getByDisplayValue("cpu_percent")).toBeTruthy();
  });

  it("shows unsupported placeholder for media widgets", () => {
    render(
      <Editor
        deck={{
          type: "deck",
          app: "firefox",
          jogstrip_enabled: true,
          widgets: [
            { id: "media-1", kind: "media" as const, label: "VLC" },
          ],
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );
    const cell = document.querySelector('[data-widget-id="media-1"]');
    fireEvent.click(cell!);
    expect(screen.getByText("Reorder / delete only")).toBeTruthy();
  });

  it("selected cell has highlight class", () => {
    render(
      <Editor
        deck={{
          type: "deck",
          app: "firefox",
          jogstrip_enabled: true,
          widgets: [
            { id: "btn-1", kind: "button" as const, label: "Test" },
          ],
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );
    const cell = document.querySelector('[data-widget-id="btn-1"]');
    fireEvent.click(cell!);
    expect(cell?.className).toContain("editor-canvas-cell-selected");
  });

  it("save includes deck-level presentation fields", async () => {
    const fetchSpy = vi.fn().mockResolvedValue({ ok: true });
    vi.stubGlobal("fetch", fetchSpy);

    render(
      <Editor
        deck={{
          type: "deck",
          app: "firefox",
          display_name: "Firefox",
          theme: "#ff7139",
          icon: { source: "lucide", name: "globe" },
          jogstrip_enabled: true,
          widgets: [{ id: "new-tab", kind: "button" as const, label: "New tab" }],
          overflow: "shrink-to-fit",
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );

    const saveBtn = screen.getByRole("button", { name: "save deck" });
    fireEvent.click(saveBtn);

    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalled();
    });

    const body = JSON.parse(fetchSpy.mock.calls[0][1].body as string);
    expect(body.display_name).toBe("Firefox");
    expect(body.theme).toBe("#ff7139");
    expect(body.jogstrip).toBe(true);
    expect(body.icon).toEqual({ source: "lucide", name: "globe" });

    vi.unstubAllGlobals();
  });

  it("save preserves unrendered widget fields (opaque pass-through)", async () => {
    const fetchSpy = vi.fn().mockResolvedValue({ ok: true });
    vi.stubGlobal("fetch", fetchSpy);

    render(
      <Editor
        deck={{
          type: "deck",
          app: "firefox",
          jogstrip_enabled: true,
          widgets: [
            {
              id: "btn-1",
              kind: "button" as const,
              label: "Macro btn",
              macro: { steps: [{ type: "key", value: "ctrl+a" }], continue_on_error: false },
            },
          ],
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );

    const saveBtn = screen.getByRole("button", { name: "save deck" });
    fireEvent.click(saveBtn);

    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalled();
    });

    const body = JSON.parse(fetchSpy.mock.calls[0][1].body as string);
    expect(body.widgets[0].macro).toEqual({
      steps: [{ type: "key", value: "ctrl+a" }],
      continue_on_error: false,
    });
    expect(body.widgets[0].label).toBe("Macro btn");

    vi.unstubAllGlobals();
  });

  it("clicking the canvas background deselects widget", () => {
    render(
      <Editor
        deck={{
          type: "deck",
          app: "firefox",
          jogstrip_enabled: true,
          widgets: [
            { id: "btn-1", kind: "button" as const, label: "Test" },
          ],
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );
    const cell = document.querySelector('[data-widget-id="btn-1"]');
    fireEvent.click(cell!);
    expect(screen.getByRole("heading", { name: "Button" })).toBeTruthy();

    const grid = document.querySelector(".editor-canvas-grid");
    fireEvent.click(grid!);
    expect(screen.getByText("Deck")).toBeTruthy();
  });
});

describe("Editor — fetch decks path (no mockDecks)", () => {
  afterEach(() => {
    cleanup();
    delete (globalThis as Record<string, unknown>).fetch;
  });
  beforeEach(() => {
    send.mockReset();
    onExit.mockReset();
  });

  const FETCH_DECKS = [
    {
      id: "firefox",
      match: ["firefox"],
      display_name: "Firefox",
      theme: "#ff7139",
      icon: { source: "simple-icons", name: "firefox" },
      widgets: [{ id: "btn-1", kind: "button" as const, label: "Click", icon: { source: "lucide", name: "mouse-pointer-click" }, color: "#1e3a8a" }],
    },
    {
      id: "editor",
      match: ["editor"],
      display_name: "Deck Editor",
      widgets: [],
    },
    {
      id: "terminal",
      match: ["alacritty"],
      display_name: "Terminal",
      widgets: [],
    },
  ];

  it("fetches decks and shows them in the picker", async () => {
    (globalThis as Record<string, unknown>).fetch = vi.fn().mockResolvedValue({
      json: () =>
        Promise.resolve({ ok: true, decks: FETCH_DECKS }),
    });

    render(
      <Editor deck={null} send={send} onExit={onExit} />,
    );

    await waitFor(() => {
      expect(screen.getAllByText("Firefox").length).toBeGreaterThan(0);
    });

    fireEvent.click(screen.getByLabelText("select deck to edit"));
    expect(screen.getByText("Terminal")).toBeTruthy();
    expect(screen.queryByText("YouTube")).toBeFalsy();
  });

  it("auto-selects first non-editor deck from fetch response", async () => {
    (globalThis as Record<string, unknown>).fetch = vi.fn().mockResolvedValue({
      json: () =>
        Promise.resolve({ ok: true, decks: FETCH_DECKS }),
    });

    render(
      <Editor deck={null} send={send} onExit={onExit} />,
    );

    await waitFor(() => {
      expect(screen.getAllByText("Firefox").length).toBeGreaterThan(0);
    });

    expect(screen.getByText("Click")).toBeTruthy();
    expect(screen.queryByText("Deck Editor")).toBeFalsy();
  });

  it("shows 'Select deck' when fetch returns empty list", async () => {
    (globalThis as Record<string, unknown>).fetch = vi.fn().mockResolvedValue({
      json: () =>
        Promise.resolve({ ok: true, decks: [] }),
    });

    render(
      <Editor deck={null} send={send} onExit={onExit} />,
    );

    await waitFor(() => {
      expect(screen.getByText("Select deck")).toBeTruthy();
    });
  });

  it("shows 'Select deck' when fetch returns non-ok", async () => {
    (globalThis as Record<string, unknown>).fetch = vi.fn().mockResolvedValueOnce({
      json: () =>
        Promise.resolve({ ok: false, decks: [] }),
    });

    render(
      <Editor deck={null} send={send} onExit={onExit} />,
    );

    await waitFor(() => {
      expect(screen.getByText("Select deck")).toBeTruthy();
    });
  });

  it("shows 'Select deck' when fetch fails", async () => {
    (globalThis as Record<string, unknown>).fetch = vi.fn().mockRejectedValueOnce(new Error("network error"));

    render(
      <Editor deck={null} send={send} onExit={onExit} />,
    );

    await waitFor(() => {
      expect(screen.getByText("Select deck")).toBeTruthy();
    });
  });
});

describe("Editor — full save-cycle integration", () => {
  beforeEach(() => {
    send.mockReset();
    onExit.mockReset();
  });

  afterEach(() => {
    cleanup();
    delete (globalThis as Record<string, unknown>).fetch;
  });

  function renderAndSave(opts: {
    deck?: Record<string, unknown>;
    edit?: () => Promise<void> | void;
  }) {
    const fetchSpy = vi.fn().mockResolvedValue({ ok: true });
    (globalThis as Record<string, unknown>).fetch = fetchSpy;

    render(
      <Editor
        deck={(opts.deck as unknown as ServerDeck) ?? null}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );

    return { fetchSpy, clickSave: async () => {
      if (opts.edit) await opts.edit();
      fireEvent.click(screen.getByRole("button", { name: "save deck" }));
      await waitFor(() => { expect(fetchSpy).toHaveBeenCalled(); });
      return fetchSpy.mock.calls[0] as [string, RequestInit];
    }};
  }

  it("PUT body includes all deck-level fields", async () => {
    const { clickSave } = renderAndSave({
      deck: {
        type: "deck",
        app: "firefox",
        widgets: [{ id: "btn-1", kind: "button" as const }],
      },
    });

    const [, req] = await clickSave();
    const body = JSON.parse(req.body as string);

    // The deck's full pattern list, not just its id (the mock has two).
    expect(body.match).toEqual(["firefox", "Firefox"]);
    expect(body.widgets).toEqual([{ id: "btn-1", kind: "button" }]);
    expect(body.overflow).toBe("shrink-to-fit");
    expect(body.display_name).toBe(null);
    expect(body.theme).toBe(null);
    expect(body.icon).toBe(null);
    expect(body.jogstrip).toBe(true);
  });

  it("PUT body includes presentation fields from active deck", async () => {
    const { clickSave } = renderAndSave({
      deck: {
        type: "deck",
        app: "firefox",
        display_name: "My Firefox",
        theme: "#ff0000",
        icon: { source: "lucide", name: "globe" },
        jogstrip_enabled: false,
        overflow: "clip",
        widgets: [{ id: "btn-1", kind: "button" as const }],
      },
    });

    const [, req] = await clickSave();
    const body = JSON.parse(req.body as string);

    expect(body.display_name).toBe("My Firefox");
    expect(body.theme).toBe("#ff0000");
    expect(body.icon).toEqual({ source: "lucide", name: "globe" });
    expect(body.jogstrip).toBe(false);
    expect(body.overflow).toBe("clip");
  });

  it("PUT body reflects widget changes (label, icon, color, size)", async () => {
    const { clickSave } = renderAndSave({
      deck: {
        type: "deck",
        app: "firefox",
        jogstrip_enabled: true,
        widgets: [{
          id: "btn-1",
          kind: "button" as const,
          label: "Old label",
          icon: { source: "lucide", name: "play" },
          color: "#1e3a8a",
          size: [1, 1] as [number, number],
        }],
      },
    });

    const [, req] = await clickSave();
    const body = JSON.parse(req.body as string);
    expect(body.widgets[0].label).toBe("Old label");
    expect(body.widgets[0].icon).toEqual({ source: "lucide", name: "play" });
    expect(body.widgets[0].color).toBe("#1e3a8a");
    expect(body.widgets[0].size).toEqual([1, 1]);
  });

  it("PUT body preserves unrendered fields (macro)", async () => {
    const { clickSave } = renderAndSave({
      deck: {
        type: "deck",
        app: "firefox",
        jogstrip_enabled: true,
        widgets: [{
          id: "btn-1",
          kind: "button" as const,
          label: "Macro",
          macro: { steps: [{ type: "key", value: "ctrl+a" }], continue_on_error: false },
        }],
      },
    });

    const [, req] = await clickSave();
    const body = JSON.parse(req.body as string);
    expect(body.widgets[0].macro).toEqual({
      steps: [{ type: "key", value: "ctrl+a" }],
      continue_on_error: false,
    });
    expect(body.widgets[0].label).toBe("Macro");
  });

  it("clearing a widget field omits it from the PUT body (#89 deletion = omission)", async () => {
    const { clickSave } = renderAndSave({
      deck: {
        type: "deck",
        app: "firefox",
        jogstrip_enabled: true,
        widgets: [
          { id: "btn-1", kind: "button" as const, label: "Has label", color: "#123456" },
        ],
      },
      edit: async () => {
        const cell = document.querySelector('[data-widget-id="btn-1"]');
        fireEvent.click(cell!);
        await waitFor(() => { expect(screen.getByDisplayValue("Has label")).toBeTruthy(); });
        fireEvent.change(screen.getByDisplayValue("Has label"), { target: { value: "" } });
      },
    });

    const [, req] = await clickSave();
    const body = JSON.parse(req.body as string);
    expect("label" in body.widgets[0]).toBe(false);
    // Untouched fields ride along.
    expect(body.widgets[0].color).toBe("#123456");
  });

  it("PUT body reflects widget delete", async () => {
    const { clickSave } = renderAndSave({
      deck: {
        type: "deck",
        app: "firefox",
        jogstrip_enabled: true,
        widgets: [
          { id: "btn-1", kind: "button" as const, label: "Keep" },
          { id: "btn-2", kind: "button" as const, label: "Delete me" },
        ],
      },
      edit: async () => {
        const cell = document.querySelector('[data-widget-id="btn-2"]');
        fireEvent.click(cell!);
        await waitFor(() => { expect(screen.getByText("Delete widget")).toBeTruthy(); });
        fireEvent.click(screen.getByText("Delete widget"));
      },
    });

    const [, req] = await clickSave();
    const body = JSON.parse(req.body as string);
    expect(body.widgets).toHaveLength(1);
    expect(body.widgets[0].id).toBe("btn-1");
  });

  it("PUT body reflects widget reorder via keyboard drag", async () => {
    // jsdom has no layout, and dnd-kit's keyboard sensor picks the drop
    // target from element rects, so lay the cells out in a row.
    const rectSpy = vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      const cell = this.closest("[data-widget-id]");
      const i = cell?.parentElement ? Array.from(cell.parentElement.children).indexOf(cell) : 0;
      return { x: i * 100, y: 0, left: i * 100, top: 0, right: i * 100 + 80, bottom: 80, width: 80, height: 80, toJSON: () => ({}) } as DOMRect;
    });
    try {
      const { clickSave } = renderAndSave({
        deck: {
          type: "deck",
          app: "firefox",
          jogstrip_enabled: true,
          widgets: [
            { id: "first", kind: "button" as const, label: "First" },
            { id: "second", kind: "button" as const, label: "Second" },
          ],
        },
        edit: async () => {
          const handle = screen.getByLabelText("drag to reorder First");
          handle.focus();
          fireEvent.keyDown(handle, { code: "Space" });
          await waitFor(() => { expect(handle.getAttribute("aria-pressed")).toBe("true"); });
          fireEvent.keyDown(handle, { code: "ArrowRight" });
          fireEvent.keyDown(handle, { code: "Space" });
        },
      });

      const [, req] = await clickSave();
      const body = JSON.parse(req.body as string);
      expect(body.widgets.map((w: Widget) => w.id)).toEqual(["second", "first"]);
    } finally {
      rectSpy.mockRestore();
    }
  });

  it("PUT request includes X-Deckd-Password header when password is stored", async () => {
    const storage = { getItem: vi.fn((k: string) => k === "deckd.password" ? "test-password" : null), setItem: vi.fn(), removeItem: vi.fn(), clear: vi.fn() };
    const origStorage = window.localStorage;
    Object.defineProperty(window, "localStorage", { value: storage, writable: true });

    try {
      const fetchSpy = vi.fn().mockResolvedValue({ ok: true });
      (globalThis as Record<string, unknown>).fetch = fetchSpy;

      render(
        <Editor
          deck={{
            type: "deck",
            app: "firefox",
            jogstrip_enabled: true,
            widgets: [{ id: "btn-1", kind: "button" as const }],
          }}
          send={send}
          onExit={onExit}
          mockDecks={MOCK_DECKS}
        />,
      );

      fireEvent.click(screen.getByRole("button", { name: "save deck" }));
      await waitFor(() => { expect(fetchSpy).toHaveBeenCalled(); });
      const req = fetchSpy.mock.calls[0][1] as RequestInit;
      expect(req.headers).toHaveProperty("X-Deckd-Password", "test-password");
    } finally {
      Object.defineProperty(window, "localStorage", { value: origStorage, writable: true });
    }
  });

  it("PUT request omits auth header when no password stored", async () => {
    const storage = { getItem: vi.fn(() => null), setItem: vi.fn(), removeItem: vi.fn(), clear: vi.fn() };
    const origStorage = window.localStorage;
    Object.defineProperty(window, "localStorage", { value: storage, writable: true });

    try {
      const fetchSpy = vi.fn().mockResolvedValue({ ok: true });
      (globalThis as Record<string, unknown>).fetch = fetchSpy;

      render(
        <Editor
          deck={{
            type: "deck",
            app: "firefox",
            jogstrip_enabled: true,
            widgets: [{ id: "btn-1", kind: "button" as const }],
          }}
          send={send}
          onExit={onExit}
          mockDecks={MOCK_DECKS}
        />,
      );

      fireEvent.click(screen.getByRole("button", { name: "save deck" }));
      await waitFor(() => { expect(fetchSpy).toHaveBeenCalled(); });
      const req = fetchSpy.mock.calls[0][1] as RequestInit;
      expect(req.headers).not.toHaveProperty("X-Deckd-Password");
    } finally {
      Object.defineProperty(window, "localStorage", { value: origStorage, writable: true });
    }
  });

  it("shows error message when save fails", async () => {
    const fetchSpy = vi.fn().mockResolvedValue({
      ok: false,
      json: () => Promise.resolve({ error: "match[0] must equal the deck id" }),
    });
    (globalThis as Record<string, unknown>).fetch = fetchSpy;

    render(
      <Editor
        deck={{
          type: "deck",
          app: "firefox",
          jogstrip_enabled: true,
          widgets: [{ id: "btn-1", kind: "button" as const }],
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "save deck" }));
    await waitFor(() => {
      expect(screen.getByText("match[0] must equal the deck id")).toBeTruthy();
    });
  });

  it("warns on exit when deck has unsaved changes", async () => {
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValueOnce(false);

    render(
      <Editor
        deck={{
          type: "deck",
          app: "firefox",
          jogstrip_enabled: true,
          widgets: [{ id: "btn-1", kind: "button" as const, label: "Test" }],
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );

    fireEvent.click(screen.getByText("Test")); // select widget
    await waitFor(() => { expect(screen.getByText("Label")).toBeTruthy(); });
    const labelInput = screen.getByDisplayValue("Test");
    fireEvent.change(labelInput, { target: { value: "Changed" } });

    fireEvent.click(screen.getByRole("button", { name: "close editor" }));
    expect(confirmSpy).toHaveBeenCalledWith("You have unsaved changes. Leave anyway?");
    expect(onExit).not.toHaveBeenCalled();

    confirmSpy.mockRestore();
  });

  it("overflow select in properties panel updates edit state", async () => {
    const fetchSpy = vi.fn().mockResolvedValue({ ok: true });
    (globalThis as Record<string, unknown>).fetch = fetchSpy;

    render(
      <Editor
        deck={{
          type: "deck",
          app: "firefox",
          jogstrip_enabled: true,
          widgets: [{ id: "btn-1", kind: "button" as const }],
          overflow: "shrink-to-fit",
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );

    // With no widget selected, the deck-level overflow select is visible
    const combobox = screen.getByRole("combobox");
    expect((combobox as HTMLSelectElement).value).toBe("shrink-to-fit");
    fireEvent.change(combobox, { target: { value: "clip" } });

    fireEvent.click(screen.getByRole("button", { name: "save deck" }));
    await waitFor(() => { expect(fetchSpy).toHaveBeenCalled(); });
    const body = JSON.parse(fetchSpy.mock.calls[0][1].body as string);
    expect(body.overflow).toBe("clip");
  });

  it("canvas cell renders icon glyph for widget with icon data", async () => {
    render(
      <Editor
        deck={{
          type: "deck",
          app: "firefox",
          jogstrip_enabled: true,
          widgets: [{
            id: "btn-1",
            kind: "button" as const,
            label: "Icon btn",
            icon: { source: "lucide", name: "play" },
          }],
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("Icon btn")).toBeTruthy();
    });

    // A lucide icon renders as an SVG; the fallback is a ⬛ glyph span.
    const cell = document.querySelector('[data-widget-id="btn-1"]');
    const fallback = cell?.querySelector(".editor-canvas-cell-glyph");
    expect(fallback).toBeFalsy();

    const iconContainer = cell?.querySelector(".editor-canvas-cell-icon");
    expect(iconContainer?.querySelector("svg")).toBeTruthy();
  });

  it("canvas cell shows fallback glyph for widget without icon", async () => {
    render(
      <Editor
        deck={{
          type: "deck",
          app: "firefox",
          jogstrip_enabled: true,
          widgets: [{
            id: "btn-1",
            kind: "button" as const,
            label: "No icon",
          }],
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("No icon")).toBeTruthy();
    });

    const cell = document.querySelector('[data-widget-id="btn-1"]');
    const glyph = cell?.querySelector(".editor-canvas-cell-glyph");
    expect(glyph).toBeTruthy();
    expect(glyph?.textContent).toBe("⬛");
  });

  it("canvas cell shows macro badge when widget has macro", async () => {
    render(
      <Editor
        deck={{
          type: "deck",
          app: "firefox",
          jogstrip_enabled: true,
          widgets: [{
            id: "btn-1",
            kind: "button" as const,
            label: "Macro btn",
            macro: { steps: [{ type: "key", value: "ctrl+a" }], continue_on_error: false },
          }],
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("Macro btn")).toBeTruthy();
    });

    const cell = document.querySelector('[data-widget-id="btn-1"]');
    const macroBadge = cell?.querySelector(".editor-canvas-cell-macro-badge");
    expect(macroBadge).toBeTruthy();
    expect(macroBadge?.textContent).toBe("macro");
  });

  it("PUT body preserves per-kind fields (metrics for stats, source for meter)", async () => {
    const fetchSpy = vi.fn().mockResolvedValue({ ok: true });
    (globalThis as Record<string, unknown>).fetch = fetchSpy;

    render(
      <Editor
        deck={{
          type: "deck",
          app: "firefox",
          jogstrip_enabled: true,
          widgets: [
            {
              id: "stats-1",
              kind: "stats" as const,
              label: "System",
              metrics: [{ source: "cpu_percent", label: "CPU" }],
            },
            {
              id: "meter-1",
              kind: "meter" as const,
              label: "Temp",
              source: "cpu_temp",
              min: 0,
              max: 100,
            },
          ],
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "save deck" }));
    await waitFor(() => { expect(fetchSpy).toHaveBeenCalled(); });
    const body = JSON.parse(fetchSpy.mock.calls[0][1].body as string);

    const statsWidget = body.widgets.find((w: { id: string }) => w.id === "stats-1");
    expect(statsWidget.metrics).toEqual([{ source: "cpu_percent", label: "CPU" }]);

    const meterWidget = body.widgets.find((w: { id: string }) => w.id === "meter-1");
    expect(meterWidget.source).toBe("cpu_temp");
    expect(meterWidget.min).toBe(0);
    expect(meterWidget.max).toBe(100);
  });

  it("stripReadOnly removes has_action and kind_specific but preserves other fields", async () => {
    const fetchSpy = vi.fn().mockResolvedValue({ ok: true });
    (globalThis as Record<string, unknown>).fetch = fetchSpy;

    render(
      <Editor
        deck={{
          type: "deck",
          app: "firefox",
          jogstrip_enabled: true,
          widgets: [
            {
              id: "btn-1",
              kind: "button" as const,
              label: "Test",
              has_action: true,    // GET-read-only field — should be stripped
              kind_specific: {},   // GET-read-only field — should be stripped
              icon: { source: "lucide", name: "play" },
            } as unknown as Widget,
          ],
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "save deck" }));
    await waitFor(() => { expect(fetchSpy).toHaveBeenCalled(); });
    const body = JSON.parse(fetchSpy.mock.calls[0][1].body as string);

    const w = body.widgets[0];
    expect(w.has_action).toBeUndefined();
    expect(w.kind_specific).toBeUndefined();
    expect(w.icon).toEqual({ source: "lucide", name: "play" });
    expect(w.id).toBe("btn-1");
    expect(w.label).toBe("Test");
  });
});

describe("Editor — widget palette (issue #103)", () => {
  beforeEach(() => {
    send.mockReset();
    onExit.mockReset();
  });

  afterEach(() => {
    cleanup();
    delete (globalThis as Record<string, unknown>).fetch;
  });

  async function saveAndParsePut(fetchSpy: ReturnType<typeof vi.fn>) {
    fireEvent.click(screen.getByRole("button", { name: "save deck" }));
    await waitFor(() => { expect(fetchSpy).toHaveBeenCalled(); });
    const putCall = fetchSpy.mock.calls.find(
      (call) => (call as [string, RequestInit])[1]?.method === "PUT",
    ) as [string, RequestInit];
    return JSON.parse(putCall[1].body as string);
  }

  it("renders the palette with the insertable kinds", () => {
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    // The media family is not palette-insertable.
    expect(screen.getByRole("button", { name: "add button" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "add meter" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "add stats" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "add blank" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "add media" })).toBeFalsy();
    expect(screen.queryByRole("button", { name: "add nowplaying" })).toBeFalsy();
  });

  it("clicking a palette item appends a minted widget and selects it", async () => {
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    // Firefox starts with 1 widget ("new-tab").
    expect(screen.getByText("1 widget")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "add button" }));

    await waitFor(() => { expect(screen.getByText("2 widgets")).toBeTruthy(); });
    expect(document.querySelector('[data-widget-id="button-1"]')).toBeTruthy();
    // The new widget is selected so its minted id is immediately editable.
    expect(screen.getByDisplayValue("button-1")).toBeTruthy();
  });

  it("minted ids avoid collisions with existing widget ids", async () => {
    render(
      <Editor
        deck={{
          type: "deck",
          app: "firefox",
          jogstrip_enabled: true,
          widgets: [{ id: "button-1", kind: "button" as const }],
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "add button" }));

    await waitFor(() => { expect(screen.getByText("2 widgets")).toBeTruthy(); });
    expect(document.querySelector('[data-widget-id="button-2"]')).toBeTruthy();
    expect(screen.getByDisplayValue("button-2")).toBeTruthy();
  });

  it("minted ids are per-kind", async () => {
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);

    fireEvent.click(screen.getByRole("button", { name: "add meter" }));
    await waitFor(() => { expect(screen.getByDisplayValue("meter-1")).toBeTruthy(); });
    fireEvent.click(screen.getByRole("button", { name: "add blank" }));
    await waitFor(() => { expect(screen.getByDisplayValue("blank-1")).toBeTruthy(); });
  });

  it("the minted id is editable and persists via save", async () => {
    const fetchSpy = vi.fn().mockResolvedValue({ ok: true });
    (globalThis as Record<string, unknown>).fetch = fetchSpy;

    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);

    fireEvent.click(screen.getByRole("button", { name: "add button" }));
    await waitFor(() => { expect(screen.getByDisplayValue("button-1")).toBeTruthy(); });

    fireEvent.change(screen.getByDisplayValue("button-1"), { target: { value: "my-btn" } });
    const body = await saveAndParsePut(fetchSpy);
    const ids = body.widgets.map((w: { id: string }) => w.id);
    expect(ids).toContain("my-btn");
    expect(ids).not.toContain("button-1");
  });

  it("an added blank widget carries only id and kind in the PUT body", async () => {
    const fetchSpy = vi.fn().mockResolvedValue({ ok: true });
    (globalThis as Record<string, unknown>).fetch = fetchSpy;

    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);

    fireEvent.click(screen.getByRole("button", { name: "add blank" }));
    await waitFor(() => { expect(screen.getByText("2 widgets")).toBeTruthy(); });

    const body = await saveAndParsePut(fetchSpy);
    const blank = body.widgets.find((w: { id: string }) => w.id === "blank-1");
    expect(blank).toEqual({ id: "blank-1", kind: "blank" });
  });

  it("palette items are disabled when no deck is selected", () => {
    render(<Editor deck={null} send={send} onExit={onExit} mockDecks={[]} />);
    expect(screen.getByText("Select deck")).toBeTruthy();
    expect(
      (screen.getByRole("button", { name: "add button" }) as HTMLButtonElement).disabled,
    ).toBe(true);
  });
});

describe("Editor — site decks and match patterns", () => {
  beforeEach(() => {
    send.mockReset();
    onExit.mockReset();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  const BROWSER_ON_APPLE_TV = {
    type: "deck" as const,
    app: "default",
    jogstrip_enabled: true,
    widgets: [{ id: "dummy", kind: "button" as const }],
    focused_app: {
      app_id: "firefox",
      wm_class: "firefox",
      title: "Watch Dark Matter - Apple\u00a0TV — Mozilla Firefox",
      is_browser: true,
    },
  };

  it("offers the site's name, not the whole tab title", () => {
    render(<Editor deck={BROWSER_ON_APPLE_TV} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    const options = screen.getAllByRole("button", { name: /^Deck for/ });
    expect(options.map((b) => b.textContent)).toEqual([
      "Deck for Apple TVtitle:*Apple TV*",
      "Deck for Watch Dark Mattertitle:*Watch Dark Matter*",
    ]);
    expect(screen.queryByText(/Mozilla Firefox/)).toBeNull();
  });

  it("picking the site option fills the pattern and name", () => {
    render(<Editor deck={BROWSER_ON_APPLE_TV} send={send} onExit={onExit} mockDecks={MOCK_DECKS} />);
    fireEvent.click(screen.getByRole("button", { name: /^Deck for Apple TV/ }));
    const matchInput = screen.getByPlaceholderText("e.g. firefox or title:*YouTube*") as HTMLInputElement;
    expect(matchInput.value).toBe("title:*Apple TV*");
    const nameInput = screen.getByPlaceholderText("(optional, derived from match)") as HTMLInputElement;
    expect(nameInput.value).toBe("Apple TV");
  });

  function renderFirefox() {
    const fetchSpy = vi.fn().mockResolvedValue({ ok: true });
    vi.stubGlobal("fetch", fetchSpy);
    render(
      <Editor
        deck={{ type: "deck", app: "firefox", jogstrip_enabled: true, widgets: [{ id: "new-tab", kind: "button" as const }] }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );
    const save = async () => {
      fireEvent.click(screen.getByRole("button", { name: "save deck" }));
      await waitFor(() => expect(fetchSpy).toHaveBeenCalled());
      return JSON.parse(fetchSpy.mock.calls[0][1].body as string) as { match: string[] };
    };
    return { save };
  }

  it("lists every pattern as editable (ADR-0016: the id is the file name)", () => {
    renderFirefox();
    const first = screen.getByLabelText("pattern 1", { exact: true }) as HTMLInputElement;
    expect(first.value).toBe("firefox");
    expect(first.readOnly).toBe(false);
    expect((screen.getByLabelText("pattern 2", { exact: true }) as HTMLInputElement).value).toBe("Firefox");
  });

  it("changes the first pattern and saves to the same deck", async () => {
    const { save } = renderFirefox();
    fireEvent.change(screen.getByLabelText("pattern 1", { exact: true }), { target: { value: "org.mozilla.firefox" } });
    expect((await save()).match).toEqual(["org.mozilla.firefox", "Firefox"]);
  });

  it("adds a pattern and saves it", async () => {
    const { save } = renderFirefox();
    fireEvent.click(screen.getByRole("button", { name: "add pattern" }));
    fireEvent.change(screen.getByLabelText("pattern 3", { exact: true }), { target: { value: "title:*Apple TV*" } });
    expect((await save()).match).toEqual(["firefox", "Firefox", "title:*Apple TV*"]);
  });

  it("removes a pattern and saves without it", async () => {
    const { save } = renderFirefox();
    fireEvent.click(screen.getByRole("button", { name: "remove pattern 2" }));
    expect((await save()).match).toEqual(["firefox"]);
  });

  it("drops blank patterns on save", async () => {
    const { save } = renderFirefox();
    fireEvent.click(screen.getByRole("button", { name: "add pattern" }));
    expect((await save()).match).toEqual(["firefox", "Firefox"]);
  });

  it("removes the first pattern too", async () => {
    const { save } = renderFirefox();
    fireEvent.click(screen.getByRole("button", { name: "remove pattern 1" }));
    expect((await save()).match).toEqual(["Firefox"]);
  });
});

describe("Editor — creation form hides the pattern list", () => {
  afterEach(() => cleanup());

  it("shows no patterns while the creation form is open", () => {
    render(
      <Editor
        deck={{
          type: "deck",
          app: "default",
          jogstrip_enabled: true,
          widgets: [],
          focused_app: { app_id: "firefox", wm_class: "firefox", title: "YouTube", is_browser: true },
        }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );
    expect(screen.queryByLabelText("pattern 1", { exact: true })).toBeNull();
  });
});

describe("Editor — rename a deck (ADR-0016)", () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  function renderDeck(app = "firefox") {
    const fetchSpy = vi.fn().mockImplementation(async (_url: string, init: { body: string }) => ({
      ok: true,
      json: async () => ({ ok: true, deck: { ...MOCK_DECKS[0], id: JSON.parse(init.body).id } }),
    }));
    vi.stubGlobal("fetch", fetchSpy);
    render(
      <Editor
        deck={{ type: "deck", app, jogstrip_enabled: true, widgets: [] }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );
    return fetchSpy;
  }

  it("shows the deck's file name and renames it", async () => {
    const fetchSpy = renderDeck();
    const name = screen.getByLabelText("deck file name") as HTMLInputElement;
    expect(name.value).toBe("firefox");
    const rename = screen.getByRole("button", { name: "Rename" }) as HTMLButtonElement;
    expect(rename.disabled).toBe(true);
    fireEvent.change(name, { target: { value: "browser" } });
    fireEvent.click(rename);
    await waitFor(() => expect(fetchSpy).toHaveBeenCalled());
    const [url, init] = fetchSpy.mock.calls[0] as [string, RequestInit];
    expect(url).toMatch(/\/decks\/firefox\/rename$/);
    expect(JSON.parse(init.body as string)).toEqual({ id: "browser" });
    await waitFor(() => expect(screen.getByText("Renamed")).toBeTruthy());
    expect((screen.getByLabelText("deck file name") as HTMLInputElement).value).toBe("browser");
  });

  it("refuses a name that isn't a clean file name", () => {
    renderDeck();
    fireEvent.change(screen.getByLabelText("deck file name"), { target: { value: "My Browser" } });
    expect((screen.getByRole("button", { name: "Rename" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/try "my-browser"/)).toBeTruthy();
  });

  it("the default deck can't be renamed", () => {
    renderDeck("default");
    expect(screen.queryByRole("button", { name: "Rename" })).toBeNull();
  });
});

describe("Editor — start a new deck from a template or a copy (#215)", () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  function openNewDeck(match = "newapp") {
    const fetchSpy = vi.fn().mockImplementation(async (_url: string, init: { body: string }) => ({
      ok: true,
      json: async () => ({ ok: true, deck: { id: match, ...JSON.parse(init.body) } }),
    }));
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
    fireEvent.change(screen.getByPlaceholderText("e.g. firefox or title:*YouTube*"), { target: { value: match } });
    const startFrom = screen.getByLabelText("Start from") as HTMLSelectElement;
    const save = async () => {
      fireEvent.click(screen.getByRole("button", { name: "save deck" }));
      await waitFor(() => expect(fetchSpy).toHaveBeenCalled());
      return JSON.parse(fetchSpy.mock.calls[0][1].body as string);
    };
    return { startFrom, save };
  }

  it("offers empty, the templates, and a copy of each deck except the editor", () => {
    const { startFrom } = openNewDeck();
    expect([...startFrom.options].map((o) => o.textContent)).toEqual([
      "Empty",
      "Video player",
      "Copy of Firefox",
      "Copy of YouTube",
      "Copy of default",
    ]);
    expect(startFrom.value).toBe("empty");
  });

  it("starts empty by default", async () => {
    const { save } = openNewDeck();
    fireEvent.click(screen.getByRole("button", { name: "Create deck" }));
    expect(screen.getByText("0 widgets")).toBeTruthy();
    expect((await save()).widgets).toEqual([]);
  });

  it("the Video player template fills in the media buttons", async () => {
    const { startFrom, save } = openNewDeck();
    fireEvent.change(startFrom, { target: { value: "template:video-player" } });
    fireEvent.click(screen.getByRole("button", { name: "Create deck" }));
    expect(screen.getByText("6 widgets")).toBeTruthy();
    const body = await save();
    expect(body.widgets.map((w: { label: string; action: { key: string } }) => [w.label, w.action.key])).toEqual([
      ["Play/Pause", "space"],
      ["Back", "left"],
      ["Forward", "right"],
      ["Mute", "m"],
      ["Fullscreen", "f"],
      ["Subtitles", "c"],
    ]);
  });

  it("a copy takes the deck's widgets and look, but not its patterns", async () => {
    const { startFrom, save } = openNewDeck("copied");
    fireEvent.change(startFrom, { target: { value: "copy:firefox" } });
    fireEvent.click(screen.getByRole("button", { name: "Create deck" }));
    const body = await save();
    expect(body.match).toEqual(["copied"]);
    expect(body.widgets).toEqual(MOCK_DECKS[0].widgets);
    expect(body.theme).toBe("#ff7139");
    expect(body.icon).toEqual({ source: "simple-icons", name: "firefox" });
    // Display name is the new deck's, not "Firefox".
    expect(body.display_name).toBe("copied");
  });

  it("editing the copy leaves the original untouched", () => {
    const { startFrom } = openNewDeck("copied");
    fireEvent.change(startFrom, { target: { value: "copy:firefox" } });
    fireEvent.click(screen.getByRole("button", { name: "Create deck" }));
    fireEvent.click(document.querySelector('[data-widget-id="new-tab"]')!);
    fireEvent.change(screen.getByDisplayValue("New tab"), { target: { value: "Changed" } });
    expect(MOCK_DECKS[0].widgets[0].label).toBe("New tab");
  });
});

describe("Editor — key names from the daemon (#214)", () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("flags an unknown key in a widget's action, and offers Try it", async () => {
    vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string) => ({
      ok: true,
      json: async () => url.endsWith("/keys")
        ? { ok: true, modifiers: ["ctrl"], keys: ["t", "space"] }
        : { ok: true, decks: [{ id: "app", match: ["app"], widgets: [{ id: "b", kind: "button", label: "B", action: { key: "ctrl+mute" } }] }] },
    })));
    render(<Editor deck={null} send={send} onExit={onExit} />);
    await waitFor(() => expect(document.querySelector('[data-widget-id="b"]')).toBeTruthy());
    fireEvent.click(document.querySelector('[data-widget-id="b"]')!);
    expect((await screen.findByRole("alert")).textContent).toMatch(/Unknown key: mute/);
    expect(screen.getByRole("button", { name: "Try it" })).toBeTruthy();
  });

  it("hides Try it in demo mode", () => {
    render(
      <Editor
        deck={{ type: "deck", app: "firefox", jogstrip_enabled: true, widgets: [{ id: "new-tab", kind: "button" as const, action: { key: "ctrl+t" } }] }}
        send={send}
        onExit={onExit}
        mockDecks={MOCK_DECKS}
      />,
    );
    fireEvent.click(document.querySelector('[data-widget-id="new-tab"]')!);
    expect(screen.getByText("Key combo")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Try it" })).toBeNull();
  });
});
