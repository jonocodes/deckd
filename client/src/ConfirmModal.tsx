import { useCallback, useEffect, useRef } from "react";
import { Icon } from "./Icon";
import type { Widget } from "./protocol";

/** Matches the daemon's ``CONFIRM_TIMEOUT_S`` so a visible prompt is always a
 *  live one; firing sends ``"cancel"`` so the daemon drops the token at once. */
const CONFIRM_TIMEOUT_MS = 30_000;

export interface ConfirmModalProps {
  confirmId: string;
  /** The daemon sends no command text, so the prompt is named from this. */
  widget: Widget;
  onConfirm: (confirmId: string) => void;
  onCancel: (confirmId: string) => void;
}

export function ConfirmModal({
  confirmId,
  widget,
  onConfirm,
  onCancel,
}: ConfirmModalProps) {
  const confirmRef = useRef<HTMLButtonElement | null>(null);
  // Refs so the timer effect below can stay keyed on ``confirmId`` alone.
  const onConfirmRef = useRef(onConfirm);
  const onCancelRef = useRef(onCancel);
  onConfirmRef.current = onConfirm;
  onCancelRef.current = onCancel;

  useEffect(() => {
    const handle = window.setTimeout(() => {
      onCancelRef.current(confirmId);
    }, CONFIRM_TIMEOUT_MS);
    return () => window.clearTimeout(handle);
  }, [confirmId]);

  // Focus Confirm, not Cancel, so Enter means "do it" as in a system dialog.
  useEffect(() => {
    confirmRef.current?.focus();
  }, []);

  const handleKey = useCallback(
    (e: React.KeyboardEvent<HTMLDivElement>) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        onCancel(confirmId);
      }
    },
    [confirmId, onCancel],
  );

  const displayName = widget.label ?? widget.id;

  return (
    <div
      className="confirm-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby={`confirm-modal-title-${confirmId}`}
      aria-describedby={`confirm-modal-body-${confirmId}`}
      onKeyDown={handleKey}
    >
      <div className="confirm-modal-card">
        <div className="confirm-modal-badge" aria-hidden="true">
          <Icon icon={{ source: "lucide", name: "alert-triangle" }} className="confirm-modal-badge-icon" />
        </div>
        <h2 className="confirm-modal-title" id={`confirm-modal-title-${confirmId}`}>
          Confirm action?
        </h2>
        <p className="confirm-modal-body" id={`confirm-modal-body-${confirmId}`}>
          Run <strong>{displayName}</strong>?
        </p>
        <div className="confirm-modal-buttons">
          <button
            type="button"
            className="confirm-modal-button confirm-modal-cancel"
            onClick={() => onCancel(confirmId)}
          >
            Cancel
          </button>
          <button
            ref={confirmRef}
            type="button"
            className="confirm-modal-button confirm-modal-confirm"
            onClick={() => onConfirm(confirmId)}
          >
            Confirm
          </button>
        </div>
      </div>
    </div>
  );
}
