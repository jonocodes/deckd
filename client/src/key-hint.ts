import type { Widget } from "./protocol";

export type HostPlatform = "linux" | "macos";

/** How each modifier reads on the host the daemon runs on. ``primary`` is
 * Ctrl on Linux and Cmd on macOS (#251), matching what the daemon sends; on
 * a Mac, ``super``/``meta`` are the Cmd key and ``alt`` is Option. */
const MODIFIER_LABELS: Record<HostPlatform, Record<string, string>> = {
  linux: { primary: "Ctrl" },
  macos: { primary: "Cmd", super: "Cmd", meta: "Cmd", alt: "Option" },
};

/** Title-case each token of a key combo so ``ctrl+a`` reads as ``Ctrl+A``,
 * naming modifiers the way the host's keyboard does. Purely presentational —
 * the daemon-side combo string is untouched. */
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

/** The key combo a button sends on press, for the optional key-hint caption.
 * Reads ``action.key`` (the shortcut form) and, for macros, the first ``key``
 * step. Returns null for buttons whose action isn't a key combo (shell, url,
 * dbus, …) so those render without a hint. */
export function keyHint(w: Widget, host: HostPlatform = "linux"): string | null {
  const actionKey = w.action?.key;
  if (typeof actionKey === "string" && actionKey.length > 0) return prettifyCombo(actionKey, host);
  const step = w.macro?.steps.find((s) => s.type === "key" && s.value);
  if (step) return prettifyCombo(step.value, host);
  return null;
}
