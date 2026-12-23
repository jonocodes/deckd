/** No Retry: the OS refuses the same way until the permission is granted, and
 * the health banner carries the fix steps. */
export function ActionErrorToast({
  message,
  onDismiss,
}: {
  message: string;
  onDismiss: () => void;
}) {
  return (
    <div className="media-error-toast" aria-live="polite">
      <span className="media-error-text">{message}</span>
      <span className="media-error-actions">
        <button className="media-error-btn" onClick={onDismiss}>
          Dismiss
        </button>
      </span>
    </div>
  );
}
