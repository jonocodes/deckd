import { useEffect } from "react";
import { CLIENT_BUILD_META, ROUTES } from "./protocol";

const RELOADED_FOR_KEY = "deckd.reloadedForBuild";

/** The build the daemon stamped into the shell this page loaded from; ``null``
 * when something else served it (the Vite dev server, the Pages demo). */
export function loadedClientBuild(): string | null {
  const meta = document.querySelector<HTMLMetaElement>(`meta[name="${CLIENT_BUILD_META}"]`);
  return meta?.content || null;
}

/** ``served`` is ``null`` when the daemon is unreachable or serves no client.
 * ``reloadedFor`` is the served build this tab last reloaded to reach, which
 * stops a loop if the reload still lands on the old shell. */
export function shouldReload(
  loaded: string | null,
  served: string | null,
  reloadedFor: string | null,
): boolean {
  return loaded !== null && served !== null && served !== loaded && served !== reloadedFor;
}

export type BuildCheck = {
  loaded: string | null;
  fetchServed: () => Promise<string | null>;
  reloadedFor: { get: () => string | null; set: (build: string) => void };
  reload: () => void;
};

export async function checkClientBuild(check: BuildCheck): Promise<void> {
  if (check.loaded === null) return;
  let served: string | null;
  try {
    served = await check.fetchServed();
  } catch {
    return;
  }
  if (served === null || !shouldReload(check.loaded, served, check.reloadedFor.get())) return;
  try {
    check.reloadedFor.set(served);
  } catch {
    return;
  }
  check.reload();
}

async function fetchServedBuild(): Promise<string | null> {
  const r = await fetch(new URL(ROUTES.HEALTH, window.location.href), { cache: "no-store" });
  if (!r.ok) return null;
  const body = (await r.json()) as { client_build?: unknown };
  return typeof body.client_build === "string" && body.client_build ? body.client_build : null;
}

const browserCheck: BuildCheck = {
  loaded: null,
  fetchServed: fetchServedBuild,
  reloadedFor: {
    get: () => {
      try {
        return window.sessionStorage.getItem(RELOADED_FOR_KEY);
      } catch {
        return null;
      }
    },
    set: (build) => window.sessionStorage.setItem(RELOADED_FOR_KEY, build),
  },
  reload: () => window.location.reload(),
};

/** Reload onto the daemon's current build when this page is older. Checked
 * whenever the daemon could have been upgraded underneath it: a page restored
 * from the back-forward cache, the network returning, the WebSocket opening. */
export function useClientBuildCheck(connected: boolean): void {
  useEffect(() => {
    if (!connected) return;
    const check = { ...browserCheck, loaded: loadedClientBuild() };
    if (check.loaded === null) return;
    const run = () => void checkClientBuild(check);
    run();
    window.addEventListener("pageshow", run);
    window.addEventListener("online", run);
    return () => {
      window.removeEventListener("pageshow", run);
      window.removeEventListener("online", run);
    };
  }, [connected]);
}
