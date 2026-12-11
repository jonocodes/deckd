import { useState } from "react";
import type { Story } from "@ladle/react";
import { ActionEditor } from "./ActionEditor";
import type { ActionFields } from "./ActionEditor";

export default { title: "ActionEditor" };

const KEY_NAMES = {
  modifiers: ["ctrl", "shift", "alt", "super"],
  keys: ["a", "c", "f", "f1", "f11", "m", "space", "left", "right", "escape"],
};

function Harness({ initial }: { initial: ActionFields }) {
  const [action, setAction] = useState<ActionFields | null>(initial);
  return (
    <div className="prop-panel" style={{ width: 240 }}>
      <ActionEditor
        action={action}
        onChange={setAction}
        keyNames={KEY_NAMES}
        onTry={async (a) =>
          a.key === "m" ? { ok: false, error: "the desktop is locked" } : { ok: true }
        }
      />
    </div>
  );
}

/** "Try it" runs the unsaved action on the focused window (#214). */
export const TryIt: Story = () => <Harness initial={{ key: "space" }} />;

/** A key deckd doesn't know is flagged, and Try it is disabled (#214). */
export const UnknownKey: Story = () => <Harness initial={{ key: "ctrl+mute" }} />;
