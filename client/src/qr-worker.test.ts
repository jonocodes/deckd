import { describe, expect, it, vi } from "vitest";

vi.mock("jsqr", () => ({ default: vi.fn() }));

import jsQR from "jsqr";
import { attempt } from "./qr-worker";

const frame = { data: new Uint8ClampedArray(4), width: 1, height: 1 } as ImageData;

describe("qr-worker attempt", () => {
  it("treats a jsQR crash as 'not found' so the scan moves on", () => {
    // Real iPhone photo of a screen: jsQR threw "Cannot read properties of
    // undefined (reading 'height')" and killed the whole scan.
    vi.mocked(jsQR).mockImplementationOnce(() => {
      throw new TypeError("Cannot read properties of undefined (reading 'height')");
    });
    expect(attempt(frame, "dontInvert")).toBeNull();
  });

  it("ignores empty payloads and returns real ones", () => {
    vi.mocked(jsQR).mockReturnValueOnce({ data: "" } as ReturnType<typeof jsQR>);
    expect(attempt(frame, "dontInvert")).toBeNull();
    vi.mocked(jsQR).mockReturnValueOnce({ data: "http://x/#password=p" } as ReturnType<typeof jsQR>);
    expect(attempt(frame, "dontInvert")).toBe("http://x/#password=p");
  });
});
