import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ActionEditor } from "./ActionEditor";
import type { ActionFields } from "./ActionEditor";

describe("ActionEditor", () => {
  afterEach(cleanup);

  it("renders an 'Add' button when no action is present", () => {
    const onChange = vi.fn();
    render(<ActionEditor action={null} onChange={onChange} />);
    expect(screen.getByText("Action")).toBeTruthy();
    expect(screen.getByText("Add")).toBeTruthy();
  });

  it("fires onChange when clicking Add to create an empty action", () => {
    const onChange = vi.fn();
    render(<ActionEditor action={null} onChange={onChange} />);
    fireEvent.click(screen.getByText("Add"));
    expect(onChange).toHaveBeenCalledWith({});
  });

  it("renders all action fields when action is present", () => {
    const onChange = vi.fn();
    render(<ActionEditor action={{ key: "ctrl+t" }} onChange={onChange} />);
    expect(screen.getByText("Key combo")).toBeTruthy();
    expect(screen.getByText("Shell")).toBeTruthy();
    expect(screen.getByText("D-Bus")).toBeTruthy();
    expect(screen.getByText("AppleScript")).toBeTruthy();
    expect(screen.getByText("URL")).toBeTruthy();
    expect(screen.getByText("Text")).toBeTruthy();
    expect(screen.getByText("Open terminal")).toBeTruthy();
  });

  it("removes the action when the trash button is clicked", () => {
    const onChange = vi.fn();
    render(<ActionEditor action={{ key: "ctrl+t" }} onChange={onChange} />);
    fireEvent.click(screen.getByLabelText("remove action"));
    expect(onChange).toHaveBeenCalledWith(null);
  });

  it("updates key combovalue", () => {
    const onChange = vi.fn();
    render(<ActionEditor action={{}} onChange={onChange} />);
    const input = screen.getByPlaceholderText("e.g. ctrl+t");
    fireEvent.change(input, { target: { value: "ctrl+w" } });
    expect(onChange).toHaveBeenCalledWith({ key: "ctrl+w" });
  });

  it("updates shell value", () => {
    const onChange = vi.fn();
    render(<ActionEditor action={{}} onChange={onChange} />);
    const input = screen.getByPlaceholderText("e.g. firefox");
    fireEvent.change(input, { target: { value: "notify-send hello" } });
    expect(onChange).toHaveBeenCalledWith({ shell: "notify-send hello" });
  });

  it("edits a multi-line AppleScript", () => {
    const onChange = vi.fn();
    render(<ActionEditor action={{}} onChange={onChange} />);
    const input = screen.getByLabelText("AppleScript");
    expect(input.tagName).toBe("TEXTAREA");
    const script = 'tell application "Music"\n  playpause\nend tell';
    fireEvent.change(input, { target: { value: script } });
    expect(onChange).toHaveBeenCalledWith({ applescript: script });
  });

  it("clears empty string fields", () => {
    const onChange = vi.fn();
    render(<ActionEditor action={{ key: "ctrl+t" }} onChange={onChange} />);
    const input = screen.getByDisplayValue("ctrl+t") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "" } });
    const last = onChange.mock.lastCall?.[0];
    expect(last?.key).toBeUndefined();
  });

  it("toggles terminal checkbox", () => {
    const onChange = vi.fn();
    render(<ActionEditor action={{}} onChange={onChange} />);
    const checkbox = screen.getByRole("checkbox");
    fireEvent.click(checkbox);
    expect(onChange).toHaveBeenCalledWith({ terminal: true });
  });

  it("disables URL and Text fields when terminal is checked", () => {
    const onChange = vi.fn();
    render(<ActionEditor action={{ terminal: true }} onChange={onChange} />);
    const urlInput = screen.getByPlaceholderText("https://...");
    const textInput = screen.getByPlaceholderText("type a string");
    expect((urlInput as HTMLInputElement).disabled).toBe(true);
    expect((textInput as HTMLInputElement).disabled).toBe(true);
  });

  it("handles all four action primitives", () => {
    const onChange = vi.fn();
    const action: ActionFields = {
      key: "ctrl+t",
      shell: "firefox",
      dbus: "org.example.Method",
      url: "https://example.com",
    };
    render(<ActionEditor action={action} onChange={onChange} />);
    expect((screen.getByPlaceholderText("e.g. ctrl+t") as HTMLInputElement).value).toBe("ctrl+t");
    expect((screen.getByPlaceholderText("e.g. firefox") as HTMLInputElement).value).toBe("firefox");
    expect((screen.getByPlaceholderText("https://...") as HTMLInputElement).value).toBe("https://example.com");
  });
});

describe("ActionEditor — key help and Try it (#214)", () => {
  afterEach(cleanup);

  const NAMES = { modifiers: ["ctrl", "shift"], keys: ["a", "f", "f1", "space"] };

  it("flags a key the daemon doesn't know", () => {
    render(<ActionEditor action={{ key: "ctrl+mute" }} onChange={vi.fn()} keyNames={NAMES} />);
    expect(screen.getByRole("alert").textContent).toMatch(/Unknown key: mute/);
  });

  it("doesn't flag known keys, or anything when the names aren't loaded", () => {
    const { rerender } = render(<ActionEditor action={{ key: "ctrl+f" }} onChange={vi.fn()} keyNames={NAMES} />);
    expect(screen.queryByRole("alert")).toBeNull();
    rerender(<ActionEditor action={{ key: "ctrl+mute" }} onChange={vi.fn()} keyNames={null} />);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("suggests completions for the key being typed", () => {
    render(<ActionEditor action={{ key: "ctrl+f" }} onChange={vi.fn()} keyNames={NAMES} />);
    const input = screen.getByPlaceholderText("e.g. ctrl+t") as HTMLInputElement;
    const list = document.getElementById(input.getAttribute("list")!)!;
    expect([...list.querySelectorAll("option")].map((o) => o.value)).toEqual(["ctrl+f", "ctrl+f1"]);
  });

  it("Try it runs the current action and shows the result", async () => {
    const onTry = vi.fn().mockResolvedValue({ ok: true });
    render(<ActionEditor action={{ key: "space" }} onChange={vi.fn()} keyNames={NAMES} onTry={onTry} />);
    fireEvent.click(screen.getByRole("button", { name: "Try it" }));
    expect(onTry).toHaveBeenCalledWith({ key: "space" });
    expect(await screen.findByText("Sent to the focused window")).toBeTruthy();
  });

  it("Try it shows the daemon's error", async () => {
    const onTry = vi.fn().mockResolvedValue({ ok: false, error: "the desktop is locked" });
    render(<ActionEditor action={{ key: "space" }} onChange={vi.fn()} onTry={onTry} />);
    fireEvent.click(screen.getByRole("button", { name: "Try it" }));
    expect(await screen.findByText("the desktop is locked")).toBeTruthy();
  });

  it("Try it is disabled while a key is unknown, and hidden without a daemon", () => {
    const { rerender } = render(
      <ActionEditor action={{ key: "ctrl+mute" }} onChange={vi.fn()} keyNames={NAMES} onTry={vi.fn()} />,
    );
    expect((screen.getByRole("button", { name: "Try it" }) as HTMLButtonElement).disabled).toBe(true);
    rerender(<ActionEditor action={{ key: "space" }} onChange={vi.fn()} keyNames={NAMES} />);
    expect(screen.queryByRole("button", { name: "Try it" })).toBeNull();
  });
});
