import { useEffect, useState } from "react";

/** The open (pre-auth) ``/health`` body the client reads. */
export type Health = {
  version?: string;
  hostname?: string;
  os?: string;
  desktop?: string;
  /** Pairing URL a phone should open (issue #66 bind surface). */
  url?: string;
};

/** One-shot fetch of the daemon's ``/health`` when the settings panel
 * mounts. The response carries hostname / OS / desktop-env identity that
 * the browser can't discover on its own. Failures fall through silently:
 * the settings panel just shows ``…`` for those rows. */
export function useDaemonHealth(): Health | null {
  const [health, setHealth] = useState<Health | null>(null);
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const r = await fetch(daemonHttpUrl("/health"), { cache: "no-store" });
        if (!r.ok) return;
        const body = (await r.json()) as Health;
        if (!cancelled) setHealth(body);
      } catch {
        // Network or CORS error — leave the placeholder rows blank.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);
  return health;
}

/** Resolve an HTTP URL for a daemon endpoint. Same-origin by default —
 * ``vite.config.ts`` proxies ``/health`` to the daemon during dev, and the
 * daemon serves it directly when the built client is loaded via
 * --client-dist. The ``VITE_DECKD_WS`` env override lets a caller point
 * at an off-origin daemon; the http host is derived from the ws URL. */
function daemonHttpUrl(path: string): string {
  const env = ((import.meta.env.VITE_DECKD_WS ?? "") as string).trim();
  if (env) {
    try {
      const ws = new URL(env);
      const proto = ws.protocol === "wss:" ? "https:" : "http:";
      return `${proto}//${ws.host}${path}`;
    } catch {
      // fall through to same-origin resolution
    }
  }
  return new URL(path, window.location.href).toString();
}
