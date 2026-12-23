import type { Story } from "@ladle/react";
import { RunningWindowsList } from "./RunningWindowsList";
import type { WindowListEntry } from "./protocol";
import type { ServerWindowListEntry } from "./protocol";

export default { title: "RunningWindowsList" };

const noop = () => {};

// Branded rows carry Simple Icons glyphs; ``icon: null`` rows get the muted fallback glyph.
const WINDOWS: WindowListEntry[] = [
  { window_id: "1", label: "Firefox", icon: { source: "simple-icons", name: "firefox" } },
  { window_id: "2", label: "Spotify", icon: { source: "simple-icons", name: "spotify" } },
  { window_id: "3", label: "foot", icon: null },
  { window_id: "4", label: "Untitled — Text Editor", icon: null },
];

export const Default: Story = () => (
  <div style={{ display: "grid", width: 480, height: 360, border: "1px solid #30363d" }}>
    <RunningWindowsList windows={WINDOWS as unknown as ServerWindowListEntry[]} onRowTap={noop} />
  </div>
);

export const Empty: Story = () => (
  <div style={{ display: "grid", width: 480, height: 360, border: "1px solid #30363d" }}>
    <RunningWindowsList windows={[]} onRowTap={noop} />
  </div>
);

// ``windows === undefined``: the backend lacks ``watch_windows``, or no frame has landed yet.
export const Unsupported: Story = () => (
  <div style={{ display: "grid", width: 480, height: 360, border: "1px solid #30363d" }}>
    <RunningWindowsList windows={undefined} onRowTap={noop} />
  </div>
);

// No ``onRowTap``: rows render without a button role, as in a read-only embedding.
export const NonInteractive: Story = () => (
  <div style={{ display: "grid", width: 480, height: 360, border: "1px solid #30363d" }}>
    <RunningWindowsList windows={WINDOWS as unknown as ServerWindowListEntry[]} />
  </div>
);
