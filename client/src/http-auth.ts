/** Empty with no stored password, which the daemon accepts when auth is off. */
export function getAuthHeaders(): Record<string, string> {
  try {
    const pw = window.localStorage.getItem("deckd.password") ?? "";
    if (!pw) return {};
    return { "X-Deckd-Password": pw };
  } catch {
    return {};
  }
}
