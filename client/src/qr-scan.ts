/** Read a QR code out of a photo. Uses a file photo rather than a live
 * camera stream on purpose: ``getUserMedia`` needs a secure context, and a
 * phone reaching deckd over plain ``http://<lan-ip>`` isn't one. A file
 * input with ``capture`` still opens the camera there.
 *
 * Phone photos are 12 MP+. Decoding one at full size can exhaust a mobile
 * tab's memory (the browser silently reloads it), so the photo is
 * downscaled while it is decoded and never held at full resolution. The
 * platform ``BarcodeDetector`` (Android Chrome — fast, robust to screen
 * moiré) is tried first; otherwise jsQR runs in a worker so the page stays
 * responsive, with a hard time limit. */

// Long-edge sizes to try, in order. Photos of a screen carry the monitor's
// pixel grid and moiré, which defeats jsQR's binariser at full size;
// downscaling averages it out. Measured on a real iPhone photo of the
// Settings QR (code ~1/3 of the frame): 300–550 px decode, 600 px+
// mostly fail. Small sizes are also the cheap ones (~10–30 ms each), so
// they go first; larger sizes cover a code that is small in the frame.
const SCAN_SIZES = [420, 520, 340, 640, 800, 1024, 1280];
// Same idea on the middle of the photo, for a code that was centred
// but shot from further away.
const CROP_SIZES = [420, 640];
const CENTRE_CROP = 0.6;
const WORKER_TIMEOUT_MS = 8000;

type Decoded = { text: string | null };

export async function decodeQrFromFile(file: Blob): Promise<string | null> {
  if (file.type && !file.type.startsWith("image/")) {
    throw new Error("not-an-image");
  }
  const bitmap = await loadDownscaled(file, Math.max(...SCAN_SIZES));
  try {
    const native = await detectNative(bitmap);
    if (native.text) return native.text;
    const frames = [
      ...SCAN_SIZES.map((max) => rasterise(bitmap, max, 1)),
      ...CROP_SIZES.map((max) => rasterise(bitmap, max, CENTRE_CROP)),
    ].filter((f): f is ImageData => f !== null);
    return await decodeInWorker(frames);
  } finally {
    if ("close" in bitmap) bitmap.close();
  }
}

type Source = (ImageBitmap | HTMLImageElement) & { width: number; height: number };

async function loadDownscaled(file: Blob, max: number): Promise<Source> {
  if (typeof createImageBitmap === "function") {
    // Ask the decoder for a small bitmap directly (height follows the
    // aspect ratio), so the full-resolution photo is never materialised.
    // A browser that ignores the resize options just hands back the full
    // size, which ``rasterise`` still scales down.
    try {
      return await createImageBitmap(file, {
        imageOrientation: "from-image",
        resizeWidth: max,
        resizeQuality: "high",
      });
    } catch {
      try {
        return await createImageBitmap(file, { imageOrientation: "from-image" });
      } catch {
        // fall through to <img>
      }
    }
  }
  const url = URL.createObjectURL(file);
  try {
    const img = new Image();
    img.src = url;
    await img.decode();
    return img;
  } finally {
    URL.revokeObjectURL(url);
  }
}

/** ``src`` (or its centred ``crop`` fraction) scaled so the long edge is
 * at most ``max`` px. */
function rasterise(src: Source, max: number, crop: number): ImageData | null {
  const sw = src.width * crop;
  const sh = src.height * crop;
  const sx = (src.width - sw) / 2;
  const sy = (src.height - sh) / 2;
  const scale = Math.min(1, max / Math.max(sw, sh));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(sw * scale));
  canvas.height = Math.max(1, Math.round(sh * scale));
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  if (!ctx) return null;
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = "high";
  ctx.drawImage(src, sx, sy, sw, sh, 0, 0, canvas.width, canvas.height);
  return ctx.getImageData(0, 0, canvas.width, canvas.height);
}

type BarcodeDetectorCtor = new (opts: { formats: string[] }) => {
  detect(src: CanvasImageSource): Promise<Array<{ rawValue: string }>>;
};

async function detectNative(src: Source): Promise<Decoded> {
  const Detector = (globalThis as { BarcodeDetector?: BarcodeDetectorCtor }).BarcodeDetector;
  if (!Detector) return { text: null };
  try {
    const found = await new Detector({ formats: ["qr_code"] }).detect(src);
    return { text: found[0]?.rawValue || null };
  } catch {
    return { text: null };
  }
}

function decodeInWorker(frames: ImageData[]): Promise<string | null> {
  return new Promise((resolve, reject) => {
    const worker = new Worker(new URL("./qr-worker.ts", import.meta.url), { type: "module" });
    const timer = window.setTimeout(() => {
      worker.terminate();
      reject(new Error("timeout"));
    }, WORKER_TIMEOUT_MS);
    worker.onmessage = (e: MessageEvent<string | null>) => {
      window.clearTimeout(timer);
      worker.terminate();
      resolve(e.data);
    };
    worker.onerror = () => {
      window.clearTimeout(timer);
      worker.terminate();
      reject(new Error("worker-failed"));
    };
    worker.postMessage(frames);
  });
}
