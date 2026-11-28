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

  it("submits the trimmed password", () => {
    const onSubmit = vi.fn();
    render(<PasswordGate onSubmit={onSubmit} retry={false} />);
    const input = screen.getByPlaceholderText("Password") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "  hunter2  " } });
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

vi.mock("./qr-scan", () => ({ decodeQrFromFile: vi.fn() }));

describe("PasswordGate — scan sign-in QR", () => {
  afterEach(cleanup);

  async function scan(decoded: string | null) {
    const { decodeQrFromFile } = await import("./qr-scan");
    vi.mocked(decodeQrFromFile).mockResolvedValueOnce(decoded);
    const onSubmit = vi.fn();
    render(<PasswordGate onSubmit={onSubmit} retry={false} />);
    const input = screen.getByTestId("qr-photo") as HTMLInputElement;
    expect(input.accept).toBe("image/*");
    expect(input.getAttribute("capture")).toBe("environment");
    fireEvent.change(input, { target: { files: [new File(["x"], "qr.jpg", { type: "image/jpeg" })] } });
    return onSubmit;
  }

  it("signs in with the password from a sign-in QR", async () => {
    const onSubmit = await scan("http://192.168.1.20:8765/#password=s3cret");
    await vi.waitFor(() => expect(onSubmit).toHaveBeenCalledWith("s3cret"));
  });

  it("explains a plain (password-less) QR", async () => {
    const onSubmit = await scan("http://192.168.1.20:8765/");
    expect(await screen.findByText(/only has the address/)).not.toBeNull();
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("explains a photo with no QR code", async () => {
    await scan(null);
    expect(await screen.findByText(/Couldn.t read a QR code/)).not.toBeNull();
  });

  it("rejects a file that isn't a photo before decoding", async () => {
    const { decodeQrFromFile } = await import("./qr-scan");
    vi.mocked(decodeQrFromFile).mockClear();
    render(<PasswordGate onSubmit={() => {}} retry={false} />);
    fireEvent.change(screen.getByTestId("qr-photo"), {
      target: { files: [new File(["x"], "notes.txt", { type: "text/plain" })] },
    });
    expect(await screen.findByText(/isn.t a photo/)).not.toBeNull();
    expect(decodeQrFromFile).not.toHaveBeenCalled();
  });

  it("reports a scan the tab didn't survive", () => {
    window.sessionStorage.setItem("deckd.qrScanInFlight", "1");
    render(<PasswordGate onSubmit={() => {}} retry={false} />);
    expect(screen.getByText(/last scan didn.t finish/)).not.toBeNull();
    expect(window.sessionStorage.getItem("deckd.qrScanInFlight")).toBeNull();
  });

  it("shows a spinner while reading", async () => {
    const { decodeQrFromFile } = await import("./qr-scan");
    vi.mocked(decodeQrFromFile).mockReturnValueOnce(new Promise(() => {}));
    render(<PasswordGate onSubmit={() => {}} retry={false} />);
    fireEvent.change(screen.getByTestId("qr-photo"), {
      target: { files: [new File(["x"], "qr.jpg", { type: "image/jpeg" })] },
    });
    const button = await screen.findByRole("button", { name: /Reading QR code/ });
    expect(button.getAttribute("aria-busy")).toBe("true");
    expect(button.querySelector(".password-gate-spinner")).not.toBeNull();
  });
});
