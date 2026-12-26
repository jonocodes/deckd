/** Simple Icons (~3450 brand logos, rarely used) loads as one lazy chunk so its
weight is only paid when a deck uses one. Kept out of Icon.tsx so React fast
refresh keeps working there (component files should export only components).
*/

import { getAuthHeaders } from "./http-auth";
import { ROUTES, routePath } from "./protocol";

export type SimpleIcon = { slug: string; path: string; title: string };

let simpleIconsPromise: Promise<Map<string, SimpleIcon>> | null = null;

export function loadSimpleIcons(): Promise<Map<string, SimpleIcon>> {
  if (!simpleIconsPromise) {
    simpleIconsPromise = import("simple-icons").then((mod) => {
      const m = new Map<string, SimpleIcon>();
      for (const value of Object.values(mod)) {
        if (value && typeof value === "object" && "slug" in value && "path" in value) {
          const icon = value as SimpleIcon;
          m.set(icon.slug, icon);
        }
      }
      return m;
    });
  }
  return simpleIconsPromise;
}

/** ``id`` is the desktop-file id (Linux) or bundle id (macOS). */
export type DesktopApp = { id: string; name: string };

/** True when there is no daemon to ask (``?demo=`` fixtures, ``?playground``). */
function isBackendFree(): boolean {
  if (typeof window === "undefined") return false;
  const params = new URLSearchParams(window.location.search);
  return params.has("demo") || params.has("playground");
}

/** With no daemon, bundled fixture SVGs stand in; other ids 404 to the placeholder. */
export function desktopIconUrl(name: string): string {
  if (isBackendFree()) return `${import.meta.env.BASE_URL}demo-app-icons/${encodeURIComponent(name)}.svg`;
  return routePath(ROUTES.DESKTOP_APP_ICON, { desktop_id: name });
}

export async function fetchDesktopApps(): Promise<DesktopApp[]> {
  if (isBackendFree()) return DEMO_DESKTOP_APPS;
  const res = await fetch(ROUTES.DESKTOP_APPS, { headers: getAuthHeaders() });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const body = (await res.json()) as { apps: DesktopApp[] };
  return body.apps;
}

/** Must match the files in ``public/demo-app-icons/``. */
export const DEMO_DESKTOP_APPS: DesktopApp[] = [
  { id: "com.gexperts.Tilix", name: "Tilix" },
  { id: "com.slack.Slack", name: "Slack" },
  { id: "com.spotify.Client", name: "Spotify" },
  { id: "org.gimp.GIMP", name: "GIMP" },
  { id: "org.gnome.Console", name: "Console" },
  { id: "org.gnome.Nautilus", name: "Files" },
  { id: "org.gnome.Settings", name: "Settings" },
  { id: "org.keepassxc.KeePassXC", name: "KeePassXC" },
];
