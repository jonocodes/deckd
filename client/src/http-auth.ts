import { PASSWORD_HEADER } from "./protocol";

/** Empty with no stored password, which the daemon accepts when auth is off. */
export function getAuthHeaders(): Record<string, string> {
  try {
    const pw = window.localStorage.getItem("deckd.password") ?? "";
    if (!pw) return {};
    return { [PASSWORD_HEADER]: pw };
  } catch {
    return {};
  }
}
