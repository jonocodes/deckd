import { afterEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { PhoneConnect } from "./PhoneConnect";
import { isLoopbackUrl, takePasswordFromHash, withPassword } from "./pairing-url";

afterEach(cleanup);

describe("isLoopbackUrl", () => {
  it.each([
    ["http://127.0.0.1:8765/", true],
    ["http://[::1]:8765/", true],
    ["http://localhost:8765/", true],
    ["", true],
    [null, true],
    ["http://192.168.1.20:8765/", false],
    ["http://[fd00::5]:8765/", false],
  ])("%s -> %s", (url, expected) => {
    expect(isLoopbackUrl(url)).toBe(expected);
  });
});

describe("PhoneConnect", () => {
  it("shows the LAN URL with a QR code", () => {
    render(<PhoneConnect url="http://192.168.1.20:8765/" />);
    expect(screen.getByText("http://192.168.1.20:8765/")).toBeTruthy();
    const qr = screen.getByRole("img", { name: /QR code for http:\/\/192\.168\.1\.20/ });
    expect(qr.querySelector("svg")).not.toBeNull();
    expect(screen.getByRole("button", { name: "Copy address" })).toBeTruthy();
  });

  it("explains how to bind when only loopback is available", () => {
    render(<PhoneConnect url="http://127.0.0.1:8765/" />);
    expect(screen.queryByRole("img")).toBeNull();
    expect(screen.getByText(/only listening on this computer/)).toBeTruthy();
  });

  it("shows a placeholder while /health is loading", () => {
    render(<PhoneConnect url={undefined} />);
    expect(screen.getByText(/Looking up the address/)).toBeTruthy();
  });
});

describe("PhoneConnect — sign-in QR", () => {
  afterEach(() => window.localStorage.clear());

  it("hides the switch when no password is stored", () => {
    render(<PhoneConnect url="http://192.168.1.20:8765/" />);
    expect(screen.queryByRole("switch")).toBeNull();
  });

  it("is off by default and adds the password only when switched on", () => {
    window.localStorage.setItem("deckd.password", "s3cret");
    render(<PhoneConnect url="http://192.168.1.20:8765/" />);
    const toggle = screen.getByRole("switch") as HTMLInputElement;
    expect(toggle.checked).toBe(false);
    expect(screen.getByRole("img").getAttribute("aria-label")).not.toMatch(/signs in/);
    fireEvent.click(toggle);
    expect(screen.getByRole("img").getAttribute("aria-label")).toMatch(/signs in automatically/);
    expect(screen.getByRole("note").textContent).toMatch(/Anyone who scans/);
    // The visible address never shows the secret.
    expect(screen.queryByText(/s3cret/)).toBeNull();
  });
});

describe("password link", () => {
  it("round-trips through the fragment and strips it", () => {
    const link = withPassword("http://192.168.1.20:8765/", "a b&c");
    expect(new URL(link).hash).toBe("#password=a+b%26c");
    window.history.replaceState(null, "", "/?x=1" + new URL(link).hash);
    expect(takePasswordFromHash()).toBe("a b&c");
    expect(window.location.hash).toBe("");
    expect(window.location.search).toBe("?x=1");
    expect(takePasswordFromHash()).toBe("");
  });
});
