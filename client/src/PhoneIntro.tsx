import { useState } from "react";
import { PhoneConnect } from "./PhoneConnect";
import { useDaemonHealth } from "./daemon-health";
import { isLoopbackUrl } from "./pairing-url";

const SEEN_KEY = "deckd.phoneIntroSeen";

/** First-run "use your phone" dialog, so a new user learns the surface is
 * meant to be opened on a phone. Only on the computer running deckd (a
 * loopback origin; a phone that scanned the QR is already where it needs
 * to be), and only until dismissed once. The same block stays available
 * under Settings → Connect a phone. */
export function PhoneIntro() {
  const [open, setOpen] = useState(() => {
    try {
      return isLoopbackUrl(window.location.href) && window.localStorage.getItem(SEEN_KEY) !== "1";
    } catch {
      return false;
    }
  });
  if (!open) return null;
  const close = () => {
    try {
      window.localStorage.setItem(SEEN_KEY, "1");
    } catch {
      // Storage blocked: the dialog may show again next load; harmless.
    }
    setOpen(false);
  };
  return <PhoneIntroDialog onClose={close} />;
}

function PhoneIntroDialog({ onClose }: { onClose: () => void }) {
  const health = useDaemonHealth();
  return (
    <div
      className="confirm-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="phone-intro-title"
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.stopPropagation();
          onClose();
        }
      }}
    >
      <div className="confirm-modal-card phone-intro-card">
        <h2 className="confirm-modal-title" id="phone-intro-title">
          Use deckd from your phone
        </h2>
        <PhoneConnect url={health?.url} />
        <p className="phone-intro-hint">
          You can find this again in Settings → Connect a phone.
        </p>
        <div className="confirm-modal-buttons">
          <button
            type="button"
            className="confirm-modal-button confirm-modal-confirm"
            autoFocus
            onClick={onClose}
          >
            Got it
          </button>
        </div>
      </div>
    </div>
  );
}
