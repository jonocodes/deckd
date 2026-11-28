import { useEffect, useRef } from "react";
import { PhoneConnect } from "./PhoneConnect";
import { useDaemonHealth } from "./daemon-health";

/** First-run "use your phone" dialog. Shown once per browser, on the
 * computer running deckd (see ``shouldShowPhoneIntro``), so a new user
 * learns the surface is meant to be opened on a phone. The same block
 * stays available under Settings → Connect a phone. */
export function PhoneIntroModal({ onClose }: { onClose: () => void }) {
  const health = useDaemonHealth();
  const closeRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    closeRef.current?.focus();
  }, []);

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
        <PhoneConnect url={health ? (health.url ?? null) : undefined} />
        <p className="phone-intro-hint">
          You can find this again in Settings → Connect a phone.
        </p>
        <div className="confirm-modal-buttons">
          <button
            ref={closeRef}
            type="button"
            className="confirm-modal-button confirm-modal-confirm"
            onClick={onClose}
          >
            Got it
          </button>
        </div>
      </div>
    </div>
  );
}
