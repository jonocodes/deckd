/// <reference lib="webworker" />
/** Off-main-thread jsQR: decoding a photo can take a second or more on a
 * phone, which would freeze the page (and the spinner) if run inline. */
import jsQR from "jsqr";

type Inversion = "dontInvert" | "onlyInvert";

/** One jsQR attempt. jsQR throws on some noisy frames (a TypeError deep in
 * its locator — seen on real phone photos of a screen); that must only
 * skip this attempt, not abort the whole scan. Empty payloads are noise. */
export function attempt(img: ImageData, inversion: Inversion): string | null {
  try {
    const code = jsQR(img.data, img.width, img.height, { inversionAttempts: inversion });
    return code?.data || null;
  } catch {
    return null;
  }
}

self.onmessage = (e: MessageEvent<ImageData[]>) => {
  for (const img of e.data) {
    // Normal polarity first (the sign-in QR is dark-on-light), then
    // inverted for screens in high-contrast / dark modes.
    const text = attempt(img, "dontInvert") ?? attempt(img, "onlyInvert");
    if (text) {
      self.postMessage(text);
      return;
    }
  }
  self.postMessage(null);
};
