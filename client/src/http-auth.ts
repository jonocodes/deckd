/** The ``X-Deckd-Password`` header for the daemon's authed HTTP routes, read
 * from the password the Settings panel stores. Empty when no password is set
 * (or storage is unavailable), which the daemon accepts when auth is off. */
export function getAuthHeaders(): Record<string, string> {
  const pw = getStoredPassword();
  return pw ? { "X-Deckd-Password": pw } : {};
}

/** The stored shared password, or ``""`` when unset / storage blocked. */
export function getStoredPassword(): string {
  try {
    return window.localStorage.getItem("deckd.password") ?? "";
  } catch {
    return "";
  }
}
