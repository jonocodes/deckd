import type { Widget } from "./protocol";

export type HostPlatform = "linux" | "macos";

/** Labels follow the daemon's host, not the phone: ``primary`` is Ctrl on
 * Linux and Cmd on macOS, matching what the daemon sends. */
const MODIFIER_LABELS: Record<HostPlatform, Record<string, string>> = {
  linux: { primary: "Ctrl" },
  macos: { primary: "Cmd", super: "Cmd", meta: "Cmd", alt: "Option" },
};

export function prettifyCombo(combo: string, host: HostPlatform = "linux"): string {
  return combo
    .split("+")
    .map((part) => {
      const label = MODIFIER_LABELS[host][part.toLowerCase()];
      if (label) return label;
      return part.length <= 1 ? part.toUpperCase() : part[0].toUpperCase() + part.slice(1);
    })
    .join("+");
}

/** For a macro, the first ``key`` step stands in for the whole sequence. */
export function keyHint(w: Widget, host: HostPlatform = "linux"): string | null {
  const actionKey = w.action?.key;
  if (typeof actionKey === "string" && actionKey.length > 0) return prettifyCombo(actionKey, host);
  const step = w.macro?.steps.find((s) => s.type === "key" && s.value);
  if (step) return prettifyCombo(step.value, host);
  return null;
}
