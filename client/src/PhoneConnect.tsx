import { useMemo, useState } from "react";
import qrcode from "qrcode-generator";
import { getStoredPassword } from "./http-auth";
import { isLoopbackUrl, withPassword } from "./pairing-url";

/** SVG markup for ``text`` as a QR code. Output is generated entirely by
 * the library (``<svg>``/``<rect>``/``<path>``), never echoes the input. */
function qrSvg(text: string): string {
  const qr = qrcode(0, "M");
  qr.addData(text);
  qr.make();
  return qr.createSvgTag({ cellSize: 4, margin: 4, scalable: true });
}

/** "Connect a phone" block in Settings: the daemon's pairing URL (from
 * ``/health``'s ``url``) as text, a copy button, and a scannable QR code.
 * When the daemon only listens on loopback there is no URL a phone can
 * reach, so it explains how to bind to the LAN instead.
 *
 * With a stored password, an opt-in switch puts it in the QR (URL
 * fragment) so the phone signs in without typing it. Off on every mount:
 * a QR that grants access shouldn't be on screen by accident. The shown
 * address and the Copy button never carry the password. */
export function PhoneConnect({ url }: { url: string | null | undefined }) {
  const [copied, setCopied] = useState(false);
  const [includePassword, setIncludePassword] = useState(false);
  const [password] = useState(getStoredPassword);
  const reachable = !isLoopbackUrl(url);
  const qrTarget = reachable && url
    ? (includePassword && password ? withPassword(url, password) : url)
    : "";
  const svg = useMemo(() => (qrTarget ? qrSvg(qrTarget) : ""), [qrTarget]);

  if (url === undefined) {
    return <p className="phone-connect-note">Looking up the address…</p>;
  }

  if (!reachable) {
    return (
      <p className="phone-connect-note">
        deckd is only listening on this computer, so a phone can&rsquo;t reach it.
        Restart it with <code>--bind 0.0.0.0</code> (or{" "}
        <code>--bind iface:wlan0</code>) to make it reachable on your network.
      </p>
    );
  }

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(url!);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard needs a secure context; the URL is still selectable.
    }
  };

  return (
    <div className="phone-connect">
      <div
        className="phone-connect-qr"
        role="img"
        aria-label={
          includePassword && password
            ? `QR code for ${url}, signs in automatically`
            : `QR code for ${url}`
        }
        dangerouslySetInnerHTML={{ __html: svg }}
      />
      <div className="phone-connect-body">
        <p className="phone-connect-note">
          Scan with your phone&rsquo;s camera, or open this address. The phone
          must be on the same network.
        </p>
        <code className="phone-connect-url">{url}</code>
        <button type="button" className="phone-connect-copy" onClick={copy}>
          {copied ? "Copied" : "Copy address"}
        </button>
        {password ? (
          <label className="phone-connect-auth">
            <input
              type="checkbox"
              role="switch"
              checked={includePassword}
              onChange={(e) => setIncludePassword(e.target.checked)}
            />
            <span>Sign in automatically (puts the password in the QR code)</span>
          </label>
        ) : null}
        {includePassword && password ? (
          <p className="phone-connect-warning" role="note">
            Anyone who scans this code can control this computer. Only show it
            to your own phone.
          </p>
        ) : null}
      </div>
    </div>
  );
}
