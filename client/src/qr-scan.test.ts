import { describe, expect, it, vi } from "vitest";
import qrcode from "qrcode-generator";
import { passwordFromLink, withPassword } from "./pairing-url";

// Real jsQR, with a seam to make one call throw like it does on some
// real phone photos.
const jsQRSpy = vi.hoisted(() => ({ throwNext: false }));
vi.mock("jsqr", async (importOriginal) => {
  const real = (await importOriginal<typeof import("jsqr")>()).default;
  return {
    default: (...args: Parameters<typeof real>) => {
      if (jsQRSpy.throwNext) {
        jsQRSpy.throwNext = false;
        throw new TypeError("Cannot read properties of undefined (reading 'height')");
      }
      return real(...args);
    },
  };
});

import { scanFrames } from "./qr-scan";

/** ``text`` drawn as a QR code (the same library Settings uses), as RGBA. */
function qrFrame(text: string): ImageData {
  const qr = qrcode(0, "M");
  qr.addData(text);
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
  return { data, width: size, height: size } as ImageData;
}

const blank = { data: new Uint8ClampedArray(64 * 64 * 4).fill(255), width: 64, height: 64 } as ImageData;
const link = withPassword("http://192.168.1.20:8765/", "Ab3dEf6hIj9kLm2nOp5qRs8tUv1wXy4z");

describe("scanFrames", () => {
  it("reads the sign-in QR the computer draws back to its password", async () => {
    const text = await scanFrames([() => qrFrame(link)]);
    expect(text).toBe(link);
    expect(passwordFromLink(text!)).toBe("Ab3dEf6hIj9kLm2nOp5qRs8tUv1wXy4z");
  });

  it("moves past frames with no code to one that has it", async () => {
    expect(await scanFrames([() => blank, () => qrFrame(link)])).toBe(link);
  });

  it("survives jsQR throwing on a frame", async () => {
    jsQRSpy.throwNext = true;
    expect(await scanFrames([() => qrFrame(link), () => qrFrame(link)])).toBe(link);
  });

  it("reports nothing when no frame has a code", async () => {
    expect(await scanFrames([() => blank])).toBeNull();
  });
});
