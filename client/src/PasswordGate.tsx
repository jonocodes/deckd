import { useRef, useState } from "react";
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
  const { hint, busy, error } = SCAN[scan];

  const onPhoto = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.currentTarget.files?.[0];
    e.currentTarget.value = ""; // allow picking the same photo again
    if (!file) return;
    setScan("reading");
    // If the tab dies mid-decode (mobile browsers reload a tab that runs
    // out of memory), the next load reads this and says so instead of
    // silently showing a fresh screen.
    setScanInFlight(true);
    const result = await readPhoto(file);
    setScanInFlight(false);
    if ("failed" in result) return setScan(result.failed);
    setScan("signing-in");
    onSubmit(result.password);
  };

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
          disabled={!!busy}
          aria-busy={!!busy}
          onClick={() => fileRef.current?.click()}
        >
          {busy ? (
            <span className="password-gate-spinner" aria-hidden="true" />
          ) : (
            <ScanIcon size={18} aria-hidden="true" />
          )}
          <span>{busy ?? "Scan sign-in QR code"}</span>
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
          className={`password-gate-scan-hint${error ? " password-gate-scan-error" : ""}`}
          aria-live="polite"
        >
          {hint}
        </p>
      </form>
    </div>
  );
}

type ScanFailure = "not-found" | "no-password" | "not-image" | "interrupted";
type ScanState = "idle" | "reading" | "signing-in" | ScanFailure;

/** Per state: the hint under the button, the button label while busy,
 * and whether the hint is an error. */
const SCAN: Record<ScanState, { hint: string; busy?: string; error?: true }> = {
  idle: {
    hint: "On the computer: Settings → Connect a phone → turn on “Sign in automatically”.",
  },
  reading: { hint: "Looking for a QR code in the photo…", busy: "Reading QR code…" },
  "signing-in": { hint: "Found it. Signing in…", busy: "Signing in…" },
  "not-found": {
    hint: "Couldn’t read a QR code in that photo. Fill the frame with the code, hold steady, and try again — or point your phone’s camera app at it instead.",
    error: true,
  },
  "no-password": {
    hint: "That QR code only has the address, not the password. On the computer, turn on “Sign in automatically” and scan again.",
    error: true,
  },
  "not-image": { hint: "That file isn’t a photo. Take a picture of the QR code.", error: true },
  interrupted: {
    hint: "The last scan didn’t finish — the browser may have run out of memory. Try again, or point your phone’s camera app at the QR code instead.",
    error: true,
  },
};

/** A photo → the password in its sign-in QR, or why there isn't one. */
async function readPhoto(file: File): Promise<{ password: string } | { failed: ScanFailure }> {
  if (file.type && !file.type.startsWith("image/")) return { failed: "not-image" };
  try {
    const { decodeQrFromFile } = await import("./qr-scan");
    const text = await decodeQrFromFile(file);
    if (!text) return { failed: "not-found" };
    const password = passwordFromLink(text);
    return password ? { password } : { failed: "no-password" };
  } catch {
    return { failed: "not-found" };
  }
}

const SCAN_FLAG_KEY = "deckd.qrScanInFlight";

function setScanInFlight(on: boolean): void {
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
