export function hasDemoRoute(search: string): boolean {
  const params = new URLSearchParams(search);
  return params.has("demo") || params.has("playground") || params.has("deck");
}

/** On GitHub Pages there's no daemon, so a bare visit would just say
 * "Reconnecting…"; the Pages build sets ``VITE_DEMO_PAGE`` to forward it.
 * Unset elsewhere, so a daemon-served client never redirects. */
export function demoLanding(search: string, target: string | undefined): string | null {
  if (!target) return null;
  return hasDemoRoute(search) ? null : target;
}
