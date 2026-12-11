import type { Story } from "@ladle/react";
import { Editor } from "./Editor";
import { DEMO_DECKS, EDITOR_DEMO_DECKS } from "./demo";

export default { title: "Editor" };

const noop = () => {};

export const Firefox: Story = () => (
  <div style={{ height: 700, maxWidth: 960, border: "1px solid #30363d" }}>
    <Editor
      deck={DEMO_DECKS.firefox}
      send={noop}
      onExit={noop}
      mockDecks={EDITOR_DEMO_DECKS}
    />
  </div>
);

export const NoActiveDeck: Story = () => (
  <div style={{ height: 700, maxWidth: 960, border: "1px solid #30363d" }}>
    <Editor
      deck={null}
      send={noop}
      onExit={noop}
      mockDecks={EDITOR_DEMO_DECKS}
    />
  </div>
);

export const EmptyPickers: Story = () => (
  <div style={{ height: 700, maxWidth: 960, border: "1px solid #30363d" }}>
    <Editor
      deck={null}
      send={noop}
      onExit={noop}
      mockDecks={[]}
    />
  </div>
);

/** Creation prompt with a browser focused on a streaming site: offers the
 *  site's name ("Apple TV") as its own pattern, not the whole tab title. */
export const NewSiteDeck: Story = () => (
  <div style={{ height: 700, maxWidth: 960, border: "1px solid #30363d" }}>
    <Editor
      deck={{
        type: "deck",
        app: "default",
        jogstrip_enabled: true,
        widgets: [],
        focused_app: {
          app_id: "firefox",
          wm_class: "firefox",
          title: "Watch Dark Matter - Apple TV — Mozilla Firefox",
          is_browser: true,
        },
      }}
      send={noop}
      onExit={noop}
      mockDecks={EDITOR_DEMO_DECKS}
    />
  </div>
);
