export type View =
  | "deck"
  | "trackpad"
  | "settings"
  | "nowplaying"
  | "editor"
  | "windows"
  | "help";

const PATH_BY_VIEW: Record<View, string> = {
  deck: "/",
  trackpad: "/trackpad",
  settings: "/settings",
  nowplaying: "/now-playing",
  editor: "/editor",
  windows: "/windows",
  help: "/help",
};

const VIEW_BY_PATH: Record<string, View> = Object.fromEntries(
  Object.entries(PATH_BY_VIEW).map(([view, path]) => [path, view]),
) as Record<string, View>;

// The base is "/" when the daemon serves the client and a subpath on GitHub
// Pages; the trailing slash is dropped so "/" joins as "".
const prefix = (base: string) => base.replace(/\/+$/, "");

export function viewFromPath(pathname: string, base: string = import.meta.env.BASE_URL): View {
  const p = prefix(base);
  if (p && pathname !== p && !pathname.startsWith(`${p}/`)) return "deck";
  return VIEW_BY_PATH[pathname.slice(p.length) || "/"] ?? "deck";
}

export function pathForView(view: View, base: string = import.meta.env.BASE_URL): string {
  return `${prefix(base)}${PATH_BY_VIEW[view]}`;
}
