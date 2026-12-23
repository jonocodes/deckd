export function MediaErrorToast({
  player,
  message,
  retryable,
  onRetry,
  onDismiss,
}: {
  player: string;
  message: string;
  retryable: boolean;
  onRetry: () => void;
  onDismiss: () => void;
}) {
  return (
    <div className="media-error-toast" aria-live="polite">
      <span className="media-error-text">
        <span className="media-error-player">{player}</span>
        {" — "}
        {message}
      </span>
      <span className="media-error-actions">
        {retryable ? (
          <button className="media-error-btn" onClick={onRetry}>
            Retry
          </button>
        ) : null}
        <button className="media-error-btn" onClick={onDismiss}>
          Dismiss
        </button>
      </span>
    </div>
  );
}
