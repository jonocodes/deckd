import { Eye, EyeOff } from "lucide-react";
import { useLayoutEffect, useRef, useState } from "react";
import type { FormEvent } from "react";

/** ``retry`` is true once a stored password has already been rejected. */
export function PasswordGate({
  onSubmit,
  retry,
}: {
  onSubmit: (password: string) => void;
  retry: boolean;
}) {
  const [value, setValue] = useState("");
  const [visible, setVisible] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const caret = useRef<[number, number, "forward" | "backward" | "none"] | null>(null);
  useLayoutEffect(() => {
    const el = input.current;
    if (el && caret.current) {
      // Flush layout before restoring selection: Chromium can reset it on a type change.
      void el.offsetWidth;
      el.setSelectionRange(...caret.current);
    }
    caret.current = null;
  }, [visible]);

  const Icon = visible ? EyeOff : Eye;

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
        <div className="password-gate-field">
          <input
            ref={input}
            className="password-gate-input"
            type={visible ? "text" : "password"}
            autoFocus
            autoComplete="current-password"
            autoCapitalize="off"
            autoCorrect="off"
            spellCheck={false}
            aria-label="Password"
            placeholder="Password"
            value={value}
            onChange={(e) => setValue(e.currentTarget.value)}
          />
          <button
            type="button"
            className="password-gate-toggle"
            aria-label={visible ? "Hide password" : "Show password"}
            aria-pressed={visible}
            onPointerDown={(e) => e.preventDefault()}
            onClick={() => {
              const el = input.current;
              if (el) {
                caret.current = [el.selectionStart ?? 0, el.selectionEnd ?? 0, el.selectionDirection ?? "none"];
              }
              setVisible((v) => !v);
            }}
          >
            <Icon size={20} aria-hidden="true" />
          </button>
        </div>
        <button className="password-gate-submit" type="submit" disabled={!value.trim()}>
          Connect
        </button>
      </form>
    </div>
  );
}
