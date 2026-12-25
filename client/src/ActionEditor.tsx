import { useCallback, useEffect, useId, useState } from "react";
import { Play, Trash2 } from "lucide-react";
import { keySuggestions, unknownKeyTokens } from "./daemonApi";
import type { KeyNames, TryResult } from "./daemonApi";

export type ActionFields = {
  key?: string | null;
  shell?: string | null;
  dbus?: string | null;
  /** macOS only: run through osascript. May be multi-line. */
  applescript?: string | null;
  terminal?: boolean | null;
  url?: string | null;
  text?: string | null;
  text_mode?: "simulate" | "paste" | null;
  restore_clipboard?: boolean;
  restore_clipboard_delay_ms?: number;
};

type Props = {
  action: ActionFields | null | undefined;
  onChange: (action: ActionFields | null) => void;
  /** Key names from the daemon (``GET /keys``), for completions and typo
   * flags; ``null``/absent skips both. */
  keyNames?: KeyNames | null;
  /** Runs the unsaved action once (``POST /actions/try``); absent hides
   * "Try it" (e.g. the backend-free demo). */
  onTry?: (action: ActionFields) => Promise<TryResult>;
};

type TryState = { state: "idle" } | { state: "trying" } | { state: "done"; result: TryResult };

function fieldVal(action: ActionFields | null | undefined, k: keyof ActionFields): string {
  const v = action?.[k];
  if (v === null || v === undefined || v === false) return "";
  return String(v);
}

function setAction<K extends keyof ActionFields>(
  field: K,
  action: ActionFields | null | undefined,
  value: ActionFields[K],
): ActionFields | null {
  const next = { ...(action ?? {}), [field]: value };
  if (value === null || value === undefined || value === "" || value === false) {
    delete next[field];
  }
  if (field === "terminal" && value === true) {
    delete next.text;
    delete next.text_mode;
    delete next.restore_clipboard;
    delete next.restore_clipboard_delay_ms;
  }
  if ((field === "text" || field === "text_mode") && (next.text || next.text_mode)) {
    delete next.terminal;
  }
  const nonOpt = Object.keys(next).filter(
    (k) => k !== "restore_clipboard" && k !== "restore_clipboard_delay_ms" && k !== "text_mode",
  );
  const hasPayload = nonOpt.some(
    (k) => next[k as keyof ActionFields] != null && next[k as keyof ActionFields] !== false,
  );
  if (!hasPayload && !next.text && !next.terminal) return null;
  return next;
}

function hasAction(action: ActionFields | null | undefined): boolean {
  if (!action) return false;
  return Object.keys(action).some(
    (k) =>
      k !== "restore_clipboard" &&
      k !== "restore_clipboard_delay_ms" &&
      k !== "text_mode" &&
      (action[k as keyof ActionFields] != null) &&
      (action[k as keyof ActionFields] !== false),
  ) || Object.keys(action).length === 0;
}

export function ActionEditor({ action, onChange, keyNames, onTry }: Props) {
  const handleRemove = useCallback(() => onChange(null), [onChange]);
  const listId = useId();
  const [tryState, setTryState] = useState<TryState>({ state: "idle" });
  // A result describes the action as it was when tried; editing clears it.
  const actionKey = JSON.stringify(action ?? null);
  // eslint-disable-next-line react-hooks/set-state-in-effect
  useEffect(() => setTryState({ state: "idle" }), [actionKey]);

  const keyCombo = fieldVal(action, "key");
  const unknownKeys = keyNames && keyCombo ? unknownKeyTokens(keyCombo, keyNames) : [];
  const suggestions = keySuggestions(keyCombo, keyNames ?? null);

  const handleTry = useCallback(async () => {
    if (!onTry || !action) return;
    setTryState({ state: "trying" });
    setTryState({ state: "done", result: await onTry(action) });
  }, [onTry, action]);

  if (!hasAction(action)) {
    return (
      <div className="prop-section">
        <div className="prop-section-header">
          <span className="prop-section-title">Action</span>
          <button
            type="button"
            className="prop-field-btn prop-field-btn-add"
            onClick={() => onChange({})}
          >
            Add
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="prop-section">
      <div className="prop-section-header">
        <span className="prop-section-title">Action</span>
        <span className="prop-section-actions">
          {onTry && (
            <button
              type="button"
              className="prop-field-btn prop-field-btn-try"
              title="Run this action now on the focused window, without saving"
              disabled={tryState.state === "trying" || unknownKeys.length > 0}
              onClick={handleTry}
            >
              <Play size={12} />
              Try it
            </button>
          )}
          <button
            type="button"
            className="prop-field-btn prop-field-btn-remove"
            aria-label="remove action"
            onClick={handleRemove}
          >
            <Trash2 size={14} />
          </button>
        </span>
      </div>
      {tryState.state === "done" && (
        <p className={`prop-field-note ${tryState.result.ok ? "prop-field-ok" : "prop-field-warn"}`}>
          {tryState.result.ok ? "Sent to the focused window" : tryState.result.error}
        </p>
      )}
      <label className="prop-field">
        <span className="prop-field-label">Key combo</span>
        <input
          className="prop-field-input"
          type="text"
          value={keyCombo}
          onChange={(e) => onChange(setAction("key", action, e.target.value || null))}
          placeholder="e.g. ctrl+t"
          list={listId}
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
        />
        <datalist id={listId}>
          {suggestions.map((s) => <option key={s} value={s} />)}
        </datalist>
      </label>
      {unknownKeys.length > 0 && (
        <p className="prop-field-note prop-field-warn" role="alert">
          Unknown key: {unknownKeys.map((k) => k || "(empty)").join(", ")}. deckd would skip it.
        </p>
      )}
      <label className="prop-field">
        <span className="prop-field-label">Shell</span>
        <input
          className="prop-field-input"
          type="text"
          value={fieldVal(action, "shell")}
          onChange={(e) => onChange(setAction("shell", action, e.target.value || null))}
          placeholder="e.g. firefox"
        />
      </label>
      <label className="prop-field">
        <span className="prop-field-label">D-Bus</span>
        <input
          className="prop-field-input"
          type="text"
          value={fieldVal(action, "dbus")}
          onChange={(e) => onChange(setAction("dbus", action, e.target.value || null))}
          placeholder="method call string"
        />
      </label>
      <label className="prop-field">
        <span className="prop-field-label">AppleScript</span>
        <textarea
          className="prop-field-input prop-field-textarea"
          rows={3}
          value={fieldVal(action, "applescript")}
          onChange={(e) => onChange(setAction("applescript", action, e.target.value || null))}
          placeholder={'macOS: tell application "Music" to playpause'}
          spellCheck={false}
        />
      </label>
      <label className="prop-field">
        <span className="prop-field-label">URL</span>
        <input
          className="prop-field-input"
          type="text"
          value={fieldVal(action, "url")}
          onChange={(e) => onChange(setAction("url", action, e.target.value || null))}
          placeholder="https://..."
          disabled={action?.terminal === true}
        />
      </label>
      <label className="prop-field">
        <span className="prop-field-label">Text</span>
        <input
          className="prop-field-input"
          type="text"
          value={fieldVal(action, "text")}
          onChange={(e) => onChange(setAction("text", action, e.target.value || null))}
          placeholder="type a string"
          disabled={action?.terminal === true}
        />
      </label>
      <label className="prop-field prop-field-check">
        <input
          type="checkbox"
          checked={action?.terminal === true}
          onChange={(e) => onChange(setAction("terminal", action, e.target.checked || null))}
        />
        <span className="prop-field-label">Open terminal</span>
      </label>
    </div>
  );
}
