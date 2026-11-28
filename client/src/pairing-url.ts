/** True for a URL a phone can't open: loopback (``127.x``, ``::1``,
 * ``localhost``) or nothing at all. */
export function isLoopbackUrl(url: string | null | undefined): boolean {
  if (!url) return true;
  let host: string;
  try {
    host = new URL(url).hostname;
  } catch {
    return true;
  }
  host = host.replace(/^\[|\]$/g, "");
  return host === "localhost" || host === "::1" || /^127\./.test(host);
}

const PHONE_INTRO_SEEN_KEY = "deckd.phoneIntroSeen";

/** Whether to show the first-run phone dialog: only on the computer
 * running deckd (a loopback origin — a phone that scanned the QR is
 * already where it needs to be), and only until dismissed once. */
export function shouldShowPhoneIntro(): boolean {
  if (!isLoopbackUrl(window.location.href)) return false;
  try {
    return window.localStorage.getItem(PHONE_INTRO_SEEN_KEY) !== "1";
  } catch {
    return false;
  }
}

export function markPhoneIntroSeen(): void {
  try {
    window.localStorage.setItem(PHONE_INTRO_SEEN_KEY, "1");
  } catch {
    // Storage blocked: the dialog may show again next load; harmless.
  }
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

/** Read and strip a ``#password=…`` fragment from the current location,
 * so the secret doesn't linger in the address bar, history entry, or a
 * home-screen shortcut. Returns ``""`` when absent. */
export function takePasswordFromHash(): string {
  const hash = window.location.hash.replace(/^#/, "");
  if (!hash) return "";
  const password = new URLSearchParams(hash).get(PASSWORD_PARAM) ?? "";
  if (password) {
    const clean = window.location.pathname + window.location.search;
    window.history.replaceState(window.history.state, "", clean);
  }
  return password;
}

/** The password in a scanned sign-in link (``…#password=…``), or ``""``
 * when the text isn't one — e.g. the plain, password-less QR. */
export function passwordFromLink(text: string): string {
  try {
    const hash = new URL(text.trim()).hash.replace(/^#/, "");
    return new URLSearchParams(hash).get(PASSWORD_PARAM) ?? "";
  } catch {
    return "";
  }
}
