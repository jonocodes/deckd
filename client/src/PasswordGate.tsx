import { useEffect, useRef, useState } from "react";
import type { ChangeEvent, FormEvent } from "react";
import { ScanLine as ScanIcon } from "lucide-react";
import { passwordFromLink } from "./pairing-url";

/** Landing screen shown when the daemon rejects the connection as
 * ``unauthorized`` (issue #16). A password field, plus "Scan sign-in QR
 * code": photograph the sign-in QR the computer shows (Settings → Connect
 * a phone → Sign in automatically) and the password is read from it.
 * Submitting hands the value back to the socket, which stores it and
 * reconnects. ``retry`` is true once a stored password has already been
 * rejected, so the copy can say so. */
export function PasswordGate({
  onSubmit,
  retry,
}: {
  onSubmit: (password: string) => void;
  retry: boolean;
}) {
  const [value, setValue] = useState("");
  const [scan, setScan] = useState<ScanState>(recoverInterruptedScan);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const mounted = useRef(true);
  useEffect(() => () => {
    mounted.current = false;
  }, []);

  const onPhoto = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.currentTarget.files?.[0];
    e.currentTarget.value = ""; // allow picking the same photo again
    if (!file) return;
    setScan("reading");
    // If the tab dies mid-decode (mobile browsers reload a tab that runs
    // out of memory), the next load reads this and says so instead of
    // silently showing a fresh screen.
    markScanInFlight(true);
    let next: ScanState;
    let password = "";
    try {
      const { decodeQrFromFile } = await import("./qr-scan");
      const text = await decodeQrFromFile(file);
      password = text ? passwordFromLink(text) : "";
      next = !text ? "not-found" : password ? "signing-in" : "no-password";
    } catch (err) {
      next = err instanceof Error && err.message === "not-an-image" ? "not-image" : "not-found";
    } finally {
      markScanInFlight(false);
    }
    if (mounted.current) setScan(next);
    if (password) onSubmit(password);
  };

  const busy = scan === "reading" || scan === "signing-in";

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const password = value.trim();
    if (password) onSubmit(password);
  };

  return (
    <div className="password-gate">
      <form className="password-gate-form" onSubmit={submit}>
        <h1 className="password-gate-title">deckd</h1>
        <p className="password-gate-hint">
          {retry
            ? "Incorrect password. Try again."
            : "Enter the password to connect."}
        </p>
        <input
          className="password-gate-input"
          type="password"
          autoFocus
          autoComplete="current-password"
          aria-label="Password"
          placeholder="Password"
          value={value}
          onChange={(e) => setValue(e.currentTarget.value)}
        />
        <button className="password-gate-submit" type="submit" disabled={!value.trim()}>
          Connect
        </button>
        <div className="password-gate-or" aria-hidden="true">or</div>
        <button
          type="button"
          className="password-gate-scan"
          disabled={busy}
          aria-busy={busy}
          onClick={() => fileRef.current?.click()}
        >
          {busy ? (
            <span className="password-gate-spinner" aria-hidden="true" />
          ) : (
            <ScanIcon size={18} aria-hidden="true" />
          )}
          <span>
            {scan === "reading"
              ? "Reading QR code…"
              : scan === "signing-in"
                ? "Signing in…"
                : "Scan sign-in QR code"}
          </span>
        </button>
        <input
          ref={fileRef}
          type="file"
          accept="image/*"
          capture="environment"
          hidden
          data-testid="qr-photo"
          onChange={onPhoto}
        />
        <p
          className={`password-gate-scan-hint${SCAN_ERRORS.has(scan) ? " password-gate-scan-error" : ""}`}
          aria-live="polite"
        >
          {SCAN_MESSAGES[scan]}
        </p>
      </form>
    </div>
  );
}

type ScanState =
  | "idle"
  | "reading"
  | "signing-in"
  | "not-found"
  | "no-password"
  | "not-image"
  | "interrupted";

const HOW_TO = "On the computer: Settings \u2192 Connect a phone \u2192 turn on \u201cSign in automatically\u201d.";

const SCAN_MESSAGES: Record<ScanState, string> = {
  idle: HOW_TO,
  reading: "Looking for a QR code in the photo\u2026",
  "signing-in": "Found it. Signing in\u2026",
  "not-found":
    "Couldn\u2019t read a QR code in that photo. Fill the frame with the code, hold steady, and try again \u2014 or point your phone\u2019s camera app at it instead.",
  "no-password":
    "That QR code only has the address, not the password. On the computer, turn on \u201cSign in automatically\u201d and scan again.",
  "not-image": "That file isn\u2019t a photo. Take a picture of the QR code.",
  interrupted:
    "The last scan didn\u2019t finish \u2014 the browser may have run out of memory. Try again, or point your phone\u2019s camera app at the QR code instead.",
};

const SCAN_ERRORS = new Set<ScanState>(["not-found", "no-password", "not-image", "interrupted"]);

const SCAN_FLAG_KEY = "deckd.qrScanInFlight";

function markScanInFlight(on: boolean): void {
  try {
    if (on) window.sessionStorage.setItem(SCAN_FLAG_KEY, "1");
    else window.sessionStorage.removeItem(SCAN_FLAG_KEY);
  } catch {
    // storage blocked: no crash recovery, nothing else changes
  }
}

function recoverInterruptedScan(): ScanState {
  try {
    if (window.sessionStorage.getItem(SCAN_FLAG_KEY) !== "1") return "idle";
    window.sessionStorage.removeItem(SCAN_FLAG_KEY);
    return "interrupted";
  } catch {
    return "idle";
  }
}
