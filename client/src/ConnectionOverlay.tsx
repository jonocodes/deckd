/** No ``role="status"``: the app already has one live region, and a second
 * would make ``getByRole("status")`` ambiguous. */
export function ConnectionOverlay({
  reconnecting,
  attempt,
  lastError,
  onCancel,
  onRetry,
}: {
  /** Dialing or waiting out the backoff; false offers Retry instead. */
  reconnecting: boolean;
  attempt: number;
  lastError: string;
  onCancel: () => void;
  onRetry: () => void;
}) {
  const detail = lastError || "contacting the daemon…";
  return (
    <div className="conn-overlay" aria-live="polite">
      <div className="conn-overlay-card">
        {reconnecting ? <span className="conn-overlay-spinner" aria-hidden /> : null}
        <span className="conn-overlay-title">
          {reconnecting ? "Reconnecting…" : "Disconnected"}
        </span>
        <span className="conn-overlay-sub">
          {reconnecting ? `Attempt ${attempt} — ${detail}` : detail}
        </span>
        {reconnecting ? (
          <button
            className="conn-overlay-btn"
            aria-label="Cancel reconnecting"
            onClick={onCancel}
          >
            Cancel
          </button>
        ) : (
          <button
            className="conn-overlay-btn"
            aria-label="Retry connection"
            onClick={onRetry}
          >
            Retry
          </button>
        )}
      </div>
    </div>
  );
}
