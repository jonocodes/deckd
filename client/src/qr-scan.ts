import jsQR from "jsqr";

/** Read a QR code out of a photo. A file photo rather than a live camera
 * stream on purpose: ``getUserMedia`` needs a secure context, and a phone
 * reaching deckd over plain ``http://<lan-ip>`` isn't one. A file input
 * with ``capture`` still opens the camera there. */

// [long edge px, centred crop fraction], tried in order. Photos of a
// screen carry the monitor's pixel grid and moiré, which defeats jsQR at
// full size; downscaling averages it out. Measured on a real iPhone photo
// of the Settings QR (code ~1/3 of the frame): 300–550 px decode, 600 px+
// mostly fail. Small sizes are also the cheap ones (~10–30 ms), so they go
// first; larger sizes and the crops cover a code that is small in frame.
const FRAMES: ReadonlyArray<readonly [number, number]> = [
  [420, 1], [520, 1], [340, 1], [640, 1], [800, 1], [1024, 1], [1280, 1],
  [420, 0.6], [640, 0.6],
];
const MAX_EDGE = 1280;
const DEADLINE_MS = 8000;

export async function decodeQrFromFile(file: Blob): Promise<string | null> {
  // Decode straight to a small bitmap so a 12 MP photo is never held at
  // full size (a mobile tab that runs out of memory is silently reloaded).
  // A browser that rejects the resize options gets a full decode instead.
  const orientation = { imageOrientation: "from-image" } as const;
  const bitmap = await createImageBitmap(file, {
    ...orientation,
    resizeWidth: MAX_EDGE,
    resizeQuality: "high",
  }).catch(() => createImageBitmap(file, orientation));
  try {
    return await scanFrames(FRAMES.map(([max, crop]) => () => rasterise(bitmap, max, crop)));
  } finally {
    bitmap.close();
  }
}

/** The first QR payload found across ``frames``, built and tried one at a
 * time. Yields between attempts so the page (and its spinner) keeps
 * painting, and gives up after ``DEADLINE_MS``. */
export async function scanFrames(frames: Array<() => ImageData>): Promise<string | null> {
  const deadline = performance.now() + DEADLINE_MS;
  for (const frame of frames) {
    if (performance.now() > deadline) break;
    const img = frame();
    // Dark-on-light first (the sign-in QR), then inverted for dark screens.
    const text = attempt(img, "dontInvert") ?? attempt(img, "onlyInvert");
    if (text) return text;
    await new Promise((resolve) => setTimeout(resolve));
  }
  return null;
}

/** One jsQR pass. jsQR throws on some noisy frames (a TypeError in its
 * locator, seen on real phone photos of a screen); that skips this frame
 * rather than aborting the scan. An empty payload is noise, not a code. */
function attempt(img: ImageData, inversion: "dontInvert" | "onlyInvert"): string | null {
  try {
    return jsQR(img.data, img.width, img.height, { inversionAttempts: inversion })?.data || null;
  } catch {
    return null;
  }
}

/** The centred ``crop`` fraction of ``src``, scaled so its long edge is at
 * most ``max`` px. */
function rasterise(src: ImageBitmap, max: number, crop: number): ImageData {
  const sw = src.width * crop;
  const sh = src.height * crop;
  const scale = Math.min(1, max / Math.max(sw, sh));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(sw * scale));
  canvas.height = Math.max(1, Math.round(sh * scale));
  const ctx = canvas.getContext("2d", { willReadFrequently: true })!;
  ctx.imageSmoothingQuality = "high";
  ctx.drawImage(src, (src.width - sw) / 2, (src.height - sh) / 2, sw, sh, 0, 0, canvas.width, canvas.height);
  return ctx.getImageData(0, 0, canvas.width, canvas.height);
}
