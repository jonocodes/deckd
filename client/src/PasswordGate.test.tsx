import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PasswordGate } from "./PasswordGate";

describe("PasswordGate", () => {
  afterEach(cleanup);

  it("renders a single password input and connect button", () => {
    render(<PasswordGate onSubmit={() => {}} retry={false} />);
    const input = screen.getByPlaceholderText("Password") as HTMLInputElement;
    expect(input.type).toBe("password");
    expect(screen.getByText("Enter the password to connect.")).not.toBeNull();
  });

  it("shows and hides the password without submitting or losing the selection", () => {
    const onSubmit = vi.fn();
    render(<PasswordGate onSubmit={onSubmit} retry={false} />);
    const input = screen.getByLabelText("Password") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "sample" } });
    input.setSelectionRange(1, 4);
    const show = screen.getByRole("button", { name: "Show password", pressed: false });
    expect(show.getAttribute("type")).toBe("button");
    fireEvent.click(show);
    expect(input.type).toBe("text");
    expect(input.value).toBe("sample");
    expect(input.autocomplete).toBe("current-password");
    expect(input.getAttribute("autocapitalize")).toBe("off");
    expect(input.getAttribute("autocorrect")).toBe("off");
    expect(input.getAttribute("spellcheck")).toBe("false");

    const hide = screen.getByRole("button", { name: "Hide password", pressed: true });
    hide.focus();
    fireEvent.click(hide);
    expect(input.type).toBe("password");
    expect(document.activeElement).toBe(input);
    expect([input.selectionStart, input.selectionEnd]).toEqual([1, 4]);
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it.each([false, true])("submits the trimmed password with visible=%s", (visible) => {
    const onSubmit = vi.fn();
    render(<PasswordGate onSubmit={onSubmit} retry={false} />);
    const input = screen.getByPlaceholderText("Password") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "  hunter2  " } });
    if (visible) fireEvent.click(screen.getByRole("button", { name: "Show password" }));
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));
    expect(onSubmit).toHaveBeenCalledWith("hunter2");
  });

  it("keeps the submit button disabled while empty", () => {
    render(<PasswordGate onSubmit={() => {}} retry={false} />);
    const button = screen.getByRole("button", { name: "Connect" }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
  });

  it("shows the retry copy after a rejected attempt", () => {
    render(<PasswordGate onSubmit={() => {}} retry />);
    expect(screen.getByText("Incorrect password. Try again.")).not.toBeNull();
  });
});
