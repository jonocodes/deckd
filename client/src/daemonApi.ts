/** The editor's HTTP helpers beyond deck save: key names and "Try it".
 *  Both go to the daemon's authed routes, like ``/decks``. */
import { getAuthHeaders } from "./http-auth";
import { ROUTES } from "./protocol";
import type { ActionFields } from "./ActionEditor";

/** The daemon's HTTP origin: ``VITE_DECKD_WS`` (dev proxy) or this page. */
export function resolveBaseUrl(): string {
  const env = ((import.meta.env.VITE_DECKD_WS ?? "") as string).trim();
  if (env) {
    try {
      const url = new URL(env);
      url.protocol = url.protocol === "wss:" ? "https:" : "http:";
      url.pathname = "";
      return url.toString().replace(/\/$/, "");
    } catch {
      // fall through
    }
  }
  return window.location.origin;
}

/** Key names the daemon's key-combo parser understands (``GET /keys``). */
export interface KeyNames {
  modifiers: string[];
  keys: string[];
}

export type TryResult = { ok: true } | { ok: false; error: string };

let keyNamesRequest: Promise<KeyNames | null> | null = null;

/** Fetch the key names once per page; ``null`` if the daemon can't be
 *  reached or is too old to have ``/keys`` (the editor then just skips the
 *  key checks). */
export function fetchKeyNames(): Promise<KeyNames | null> {
  // Started inside a ``.then`` so a throwing or non-promise ``fetch`` lands
  // in the ``.catch`` instead of escaping into the caller's effect.
  keyNamesRequest ??= Promise.resolve()
    .then(() => fetch(`${resolveBaseUrl()}${ROUTES.KEYS}`, { headers: getAuthHeaders() }))
    .then(async (r) => {
      const body = (await r.json()) as { ok?: boolean } & Partial<KeyNames>;
      return r.ok && body.ok && body.modifiers && body.keys
        ? { modifiers: body.modifiers, keys: body.keys }
        : null;
    })
    .catch(() => null)
    .then((names) => {
      if (!names) keyNamesRequest = null; // retry next time
      return names;
    });
  return keyNamesRequest;
}

function tokens(combo: string): string[] {
  return combo.split("+").map((t) => t.trim().toLowerCase());
}

/** Tokens the daemon would drop from a key combo. Mirrors
 *  ``deckd.input.unknown_key_tokens``: every token but the last must be a
 *  modifier; the last may be a modifier or a key. */
export function unknownKeyTokens(combo: string, names: KeyNames): string[] {
  const mods = new Set(names.modifiers);
  const keys = new Set(names.keys);
  const parts = tokens(combo);
  const main = parts.pop()!;
  const unknown = parts.filter((t) => !mods.has(t));
  if (!mods.has(main) && !keys.has(main)) unknown.push(main);
  return unknown;
}

/** Completions for the token being typed (after the last ``+``), each with
 *  the rest of the combo kept, e.g. ``ctrl+f`` → ``ctrl+f``, ``ctrl+f1``… */
export function keySuggestions(combo: string, names: KeyNames | null, limit = 40): string[] {
  if (!names) return [];
  const cut = combo.lastIndexOf("+");
  const before = combo.slice(0, cut + 1);
  const partial = combo.slice(cut + 1).trim().toLowerCase();
  const used = new Set(tokens(before));
  const out: string[] = [];
  for (const name of [...names.modifiers, ...names.keys]) {
    if (name.startsWith(partial) && !used.has(name)) out.push(before + name);
    if (out.length >= limit) break;
  }
  return out;
}

/** Run an unsaved action once against the focused window (``POST /actions/try``). */
export async function tryAction(action: ActionFields): Promise<TryResult> {
  try {
    const r = await fetch(`${resolveBaseUrl()}${ROUTES.ACTIONS_TRY}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...getAuthHeaders() },
      body: JSON.stringify({ action }),
    });
    const body = (await r.json().catch(() => ({}))) as { ok?: boolean; error?: string };
    if (r.ok && body.ok) return { ok: true };
    return { ok: false, error: body.error || `Status ${r.status}` };
  } catch {
    return { ok: false, error: "Couldn't reach deckd" };
  }
}
