/** True for an address a phone can't open: loopback (``127.x``, ``::1``,
 * ``localhost``) or not a URL at all (the daemon reports ``""`` when it
 * has no bind to offer). */
export function isLoopbackUrl(url: string): boolean {
  let host: string;
  try {
    host = new URL(url).hostname.replace(/^\[|\]$/g, "");
  } catch {
    return true;
  }
  return host === "localhost" || host === "::1" || /^127\./.test(host);
}

// The password rides in the URL *fragment*: browsers never send it to
// the server, so it stays out of request lines and access logs.
const PASSWORD_PARAM = "password";

/** ``url`` with the shared password in its fragment — the opt-in
 * "sign in automatically" QR. */
export function withPassword(url: string, password: string): string {
  const u = new URL(url);
  u.hash = new URLSearchParams({ [PASSWORD_PARAM]: password }).toString();
  return u.toString();
}

/** The password in a sign-in link (``…#password=…``), or ``""`` when the
 * text isn't one — e.g. the plain, password-less QR. */
export function passwordFromLink(text: string): string {
  try {
    const hash = new URL(text.trim()).hash.replace(/^#/, "");
    return new URLSearchParams(hash).get(PASSWORD_PARAM) ?? "";
  } catch {
    return "";
  }
}

/** Read and strip a sign-in fragment from the current location, so the
 * secret doesn't linger in the address bar, history entry, or a
 * home-screen shortcut. Returns ``""`` when absent. */
export function takePasswordFromHash(): string {
  const password = passwordFromLink(window.location.href);
  if (password) {
    const clean = window.location.pathname + window.location.search;
    window.history.replaceState(window.history.state, "", clean);
  }
  return password;
}
