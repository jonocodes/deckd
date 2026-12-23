import { useState } from "react";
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
      </form>
    </div>
  );
}
