import { describe, expect, it } from "vitest";
import qrcode from "qrcode-generator";
import jsQR from "jsqr";
import { passwordFromLink, withPassword } from "./pairing-url";

// The QR the computer draws (qrcode-generator) must be readable by the
// phone's decoder (jsQR). Rasterise the matrix to RGBA and decode it.
describe("sign-in QR round trip", () => {
  it("decodes back to the password", () => {
    const link = withPassword("http://192.168.1.20:8765/", "Ab3dEf6hIj9kLm2nOp5qRs8tUv1wXy4z");
    const qr = qrcode(0, "M");
    qr.addData(link);
    qr.make();
    const cell = 4, margin = 4, n = qr.getModuleCount();
    const size = (n + margin * 2) * cell;
    const data = new Uint8ClampedArray(size * size * 4).fill(255);
    for (let y = 0; y < size; y++) {
      for (let x = 0; x < size; x++) {
        const r = Math.floor(y / cell) - margin, c = Math.floor(x / cell) - margin;
        if (r >= 0 && c >= 0 && r < n && c < n && qr.isDark(r, c)) {
          const i = (y * size + x) * 4;
          data[i] = data[i + 1] = data[i + 2] = 0;
        }
      }
    }
    const decoded = jsQR(data, size, size)?.data ?? "";
    expect(decoded).toBe(link);
    expect(passwordFromLink(decoded)).toBe("Ab3dEf6hIj9kLm2nOp5qRs8tUv1wXy4z");
  });
});
