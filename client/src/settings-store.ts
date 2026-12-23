import { useCallback, useState } from "react";

/** Per-device settings. Read precedence: URL query param > localStorage >
 * default; the URL params (docs/GUIDE.md) win on every load that carries them. */

const SCALE_KEY = "deckd.scrollScale";
const INVERT_KEY = "deckd.scrollInvert";
const PAD_SENS_KEY = "deckd.trackpadSensitivity";
const WAKE_LOCK_KEY = "deckd.wakeLock";
const CONTENT_SCALE_KEY = "deckd.contentScale";
const MIN_CELL_KEY = "deckd.minCell";
const MAX_CELL_KEY = "deckd.maxCell";
const OVERFLOW_KEY = "deckd.overflow";
const JOG_WIDTH_KEY = "deckd.jogWidth";
const BOTTOM_SCALE_KEY = "deckd.bottomScale";
const LABEL_SCALE_KEY = "deckd.labelScale";
const LARGER_CONTROLS_KEY = "deckd.largerControls";
const HIGH_CONTRAST_KEY = "deckd.highContrast";
const REDUCE_MOTION_KEY = "deckd.reduceMotion";
const SHOW_KEY_HINTS_KEY = "deckd.showKeyHints";

const WAKE_LOCK_DEFAULT = true;

export const SCROLL_SCALE_MIN = 1;
export const SCROLL_SCALE_MAX = 20;
export const SCROLL_SCALE_DEFAULT = 3;

// Cell size is derived from the viewport (ADR-0011): under `clip` the floor is a
// promise, and the cap only stops a near-empty deck becoming a few huge buttons.
export const CELL_SIZE_MIN = 48;
export const CELL_SIZE_MAX = 400;
export const CELL_SIZE_STEP = 4;
export const MIN_CELL_DEFAULT = 100;
export const MAX_CELL_DEFAULT = 240;

// A nudge on top of the cell-derived content size; the band sets the size, this only trims it.
export const CONTENT_SCALE_MIN = 0.75;
export const CONTENT_SCALE_MAX = 2.5;
export const CONTENT_SCALE_STEP = 0.1;
export const CONTENT_SCALE_DEFAULT = 1.0;

// Capped at 1.0: the setting answers "the scroll strip is too wide", not "too narrow".
export const JOG_WIDTH_MIN = 0.4;
export const JOG_WIDTH_MAX = 1.0;
export const JOG_WIDTH_STEP = 0.05;
export const JOG_WIDTH_DEFAULT = 1.0;

// Capped at 1.0: the setting answers "the bottom bar is too big", not "too small".
export const BOTTOM_SCALE_MIN = 0.4;
export const BOTTOM_SCALE_MAX = 1.0;
export const BOTTOM_SCALE_STEP = 0.05;
export const BOTTOM_SCALE_DEFAULT = 1.0;

export const LABEL_SCALE_MIN = 0.5;
export const LABEL_SCALE_MAX = 1.5;
export const LABEL_SCALE_STEP = 0.1;
export const LABEL_SCALE_DEFAULT = 1.0;

// 1.0 = one CSS pixel of finger travel per relative-motion unit.
export const PAD_SENS_MIN = 0.5;
export const PAD_SENS_MAX = 5.0;
export const PAD_SENS_STEP = 0.1;
export const PAD_SENS_DEFAULT = 1.0;

export function clampScale(n: number): number {
  if (!Number.isFinite(n)) return SCROLL_SCALE_DEFAULT;
  return Math.max(SCROLL_SCALE_MIN, Math.min(SCROLL_SCALE_MAX, Math.round(n)));
}

export function clampPadSensitivity(n: number): number {
  if (!Number.isFinite(n)) return PAD_SENS_DEFAULT;
  const clamped = Math.max(PAD_SENS_MIN, Math.min(PAD_SENS_MAX, n));
  return Math.round(clamped / PAD_SENS_STEP) * PAD_SENS_STEP;
}

export function clampContentScale(n: number): number {
  if (!Number.isFinite(n)) return CONTENT_SCALE_DEFAULT;
  const clamped = Math.max(CONTENT_SCALE_MIN, Math.min(CONTENT_SCALE_MAX, n));
  return Math.round(clamped / CONTENT_SCALE_STEP) * CONTENT_SCALE_STEP;
}

function roundToStep(n: number, step: number): number {
  return Math.round(n / step) * step;
}

export function clampCellSize(n: number): number {
  if (!Number.isFinite(n)) return MIN_CELL_DEFAULT;
  return roundToStep(Math.max(CELL_SIZE_MIN, Math.min(CELL_SIZE_MAX, n)), CELL_SIZE_STEP);
}

export function clampJogWidth(n: number): number {
  if (!Number.isFinite(n)) return JOG_WIDTH_DEFAULT;
  const clamped = Math.max(JOG_WIDTH_MIN, Math.min(JOG_WIDTH_MAX, n));
  return Math.round(clamped / JOG_WIDTH_STEP) * JOG_WIDTH_STEP;
}

export function clampBottomScale(n: number): number {
  if (!Number.isFinite(n)) return BOTTOM_SCALE_DEFAULT;
  const clamped = Math.max(BOTTOM_SCALE_MIN, Math.min(BOTTOM_SCALE_MAX, n));
  return Math.round(clamped / BOTTOM_SCALE_STEP) * BOTTOM_SCALE_STEP;
}

export function clampLabelScale(n: number): number {
  if (!Number.isFinite(n)) return LABEL_SCALE_DEFAULT;
  const clamped = Math.max(LABEL_SCALE_MIN, Math.min(LABEL_SCALE_MAX, n));
  return Math.round(clamped / LABEL_SCALE_STEP) * LABEL_SCALE_STEP;
}

function readBoolQuery(name: string): boolean | null {
  const raw = new URLSearchParams(window.location.search).get(name);
  if (raw === null) return null;
  return ["1", "true", "yes", "on"].includes(raw.toLowerCase());
}

function readInitialScale(): number {
  try {
    const url = new URLSearchParams(window.location.search).get("scrollScale");
    if (url !== null) return clampScale(Number(url));
    const stored = localStorage.getItem(SCALE_KEY);
    if (stored !== null) return clampScale(Number(stored));
  } catch {
    // localStorage can throw (Safari private mode, disabled cookies).
  }
  return SCROLL_SCALE_DEFAULT;
}

function readInitialBool(
  queryName: string,
  storageKey: string,
  fallback: boolean,
): boolean {
  try {
    const fromUrl = readBoolQuery(queryName);
    if (fromUrl !== null) return fromUrl;
    const stored = localStorage.getItem(storageKey);
    if (stored !== null) return stored === "true";
  } catch {
    // storage unavailable: use the default
  }
  return fallback;
}

function readInitialPadSensitivity(): number {
  try {
    const url = new URLSearchParams(window.location.search).get("padSensitivity");
    if (url !== null) return clampPadSensitivity(Number(url));
    const stored = localStorage.getItem(PAD_SENS_KEY);
    if (stored !== null) return clampPadSensitivity(Number(stored));
  } catch {
    // storage unavailable: use the default
  }
  return PAD_SENS_DEFAULT;
}

function readInitialContentScale(): number {
  try {
    const url = new URLSearchParams(window.location.search).get("contentScale");
    if (url !== null) return clampContentScale(Number(url));
    const stored = localStorage.getItem(CONTENT_SCALE_KEY);
    if (stored !== null) return clampContentScale(Number(stored));
  } catch {
    // storage unavailable: use the default
  }
  return CONTENT_SCALE_DEFAULT;
}


function readInitialCell(urlParam: string, key: string, fallback: number): number {
  try {
    const url = new URLSearchParams(window.location.search).get(urlParam);
    if (url !== null) return clampCellSize(Number(url));
    const stored = localStorage.getItem(key);
    if (stored !== null) return clampCellSize(Number(stored));
  } catch {
    // storage unavailable: use the default
  }
  return fallback;
}

/** ``null`` follows the deck's own ``overflow`` policy. */
export type OverflowPreference = "clip" | "shrink-to-fit" | null;

function readInitialOverflow(): OverflowPreference {
  try {
    const url = new URLSearchParams(window.location.search).get("overflow");
    const raw = url ?? localStorage.getItem(OVERFLOW_KEY);
    if (raw === "clip" || raw === "shrink-to-fit") return raw;
  } catch {
    // storage unavailable: use the default
  }
  return null;
}

export function useOverflowPreference() {
  const [overflow, setOverflowState] = useState<OverflowPreference>(readInitialOverflow);

  const setOverflow = useCallback((next: OverflowPreference) => {
    setOverflowState(next);
    try {
      if (next === null) localStorage.removeItem(OVERFLOW_KEY);
      else localStorage.setItem(OVERFLOW_KEY, next);
    } catch {
      // storage unavailable: keep it for this session
    }
  }, []);

  return { overflow, setOverflow };
}

/** One hook so the band can never invert: pushing either bound past the other drags it along. */
export function useCellBand() {
  const [minCell, setMinState] = useState<number>(() =>
    readInitialCell("minCell", MIN_CELL_KEY, MIN_CELL_DEFAULT),
  );
  const [maxCell, setMaxState] = useState<number>(() =>
    readInitialCell("maxCell", MAX_CELL_KEY, MAX_CELL_DEFAULT),
  );

  const setMinCell = useCallback((n: number) => {
    const clamped = clampCellSize(n);
    setMinState(clamped);
    safeSet(MIN_CELL_KEY, String(clamped));
    setMaxState((currentMax) => {
      if (currentMax >= clamped) return currentMax;
      safeSet(MAX_CELL_KEY, String(clamped));
      return clamped;
    });
  }, []);

  const setMaxCell = useCallback((n: number) => {
    const clamped = clampCellSize(n);
    setMaxState(clamped);
    safeSet(MAX_CELL_KEY, String(clamped));
    setMinState((currentMin) => {
      if (currentMin <= clamped) return currentMin;
      safeSet(MIN_CELL_KEY, String(clamped));
      return clamped;
    });
  }, []);

  return { minCell, maxCell, setMinCell, setMaxCell };
}

function readInitialJogWidth(): number {
  try {
    const url = new URLSearchParams(window.location.search).get("jogWidth");
    if (url !== null) return clampJogWidth(Number(url));
    const stored = localStorage.getItem(JOG_WIDTH_KEY);
    if (stored !== null) return clampJogWidth(Number(stored));
  } catch {
    // storage unavailable: use the default
  }
  return JOG_WIDTH_DEFAULT;
}

function readInitialBottomScale(): number {
  try {
    const url = new URLSearchParams(window.location.search).get("bottomScale");
    if (url !== null) return clampBottomScale(Number(url));
    const stored = localStorage.getItem(BOTTOM_SCALE_KEY);
    if (stored !== null) return clampBottomScale(Number(stored));
  } catch {
    // storage unavailable: use the default
  }
  return BOTTOM_SCALE_DEFAULT;
}

function readInitialLabelScale(): number {
  try {
    const url = new URLSearchParams(window.location.search).get("labelScale");
    if (url !== null) return clampLabelScale(Number(url));
    const stored = localStorage.getItem(LABEL_SCALE_KEY);
    if (stored !== null) return clampLabelScale(Number(stored));
  } catch {
    // storage unavailable: use the default
  }
  return LABEL_SCALE_DEFAULT;
}


function safeSet(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    // Better a setting that lasts the session than a crashed click handler.
  }
}

export function useScrollSettings() {
  const [scale, setScaleState] = useState<number>(readInitialScale);
  const [invert, setInvertState] = useState<boolean>(() =>
    readInitialBool("scrollInvert", INVERT_KEY, false),
  );

  const setScale = useCallback((n: number) => {
    const clamped = clampScale(n);
    setScaleState(clamped);
    safeSet(SCALE_KEY, String(clamped));
  }, []);

  const setInvert = useCallback((v: boolean) => {
    setInvertState(v);
    safeSet(INVERT_KEY, String(v));
  }, []);

  return { scale, invert, setScale, setInvert };
}

export function useTrackpadSettings() {
  const [sensitivity, setSensitivityState] = useState<number>(readInitialPadSensitivity);

  const setSensitivity = useCallback((n: number) => {
    const clamped = clampPadSensitivity(n);
    setSensitivityState(clamped);
    safeSet(PAD_SENS_KEY, String(clamped));
  }, []);

  return { sensitivity, setSensitivity };
}

export function useContentScale() {
  const [scale, setScaleState] = useState<number>(readInitialContentScale);

  const setScale = useCallback((n: number) => {
    const clamped = clampContentScale(n);
    setScaleState(clamped);
    safeSet(CONTENT_SCALE_KEY, String(clamped));
  }, []);

  return { scale, setScale };
}

export function useJogWidth() {
  const [width, setWidthState] = useState<number>(readInitialJogWidth);

  const setWidth = useCallback((n: number) => {
    const clamped = clampJogWidth(n);
    setWidthState(clamped);
    safeSet(JOG_WIDTH_KEY, String(clamped));
  }, []);

  return { width, setWidth };
}

export function useBottomScale() {
  const [scale, setScaleState] = useState<number>(readInitialBottomScale);

  const setScale = useCallback((n: number) => {
    const clamped = clampBottomScale(n);
    setScaleState(clamped);
    safeSet(BOTTOM_SCALE_KEY, String(clamped));
  }, []);

  return { scale, setScale };
}

export function useLabelScale() {
  const [scale, setScaleState] = useState<number>(readInitialLabelScale);

  const setScale = useCallback((n: number) => {
    const clamped = clampLabelScale(n);
    setScaleState(clamped);
    safeSet(LABEL_SCALE_KEY, String(clamped));
  }, []);

  return { scale, setScale };
}

export function useWakeLockSetting() {
  const [enabled, setEnabledState] = useState<boolean>(() =>
    readInitialBool("wakeLock", WAKE_LOCK_KEY, WAKE_LOCK_DEFAULT),
  );

  const setEnabled = useCallback((v: boolean) => {
    setEnabledState(v);
    safeSet(WAKE_LOCK_KEY, String(v));
  }, []);

  return { enabled, setEnabled };
}

export function useLargerControls() {
  const [enabled, setEnabledState] = useState<boolean>(() =>
    readInitialBool("largerControls", LARGER_CONTROLS_KEY, false),
  );

  const setEnabled = useCallback((v: boolean) => {
    setEnabledState(v);
    safeSet(LARGER_CONTROLS_KEY, String(v));
  }, []);

  return { enabled, setEnabled };
}

export function useHighContrast() {
  const [enabled, setEnabledState] = useState<boolean>(() =>
    readInitialBool("highContrast", HIGH_CONTRAST_KEY, false),
  );

  const setEnabled = useCallback((v: boolean) => {
    setEnabledState(v);
    safeSet(HIGH_CONTRAST_KEY, String(v));
  }, []);

  return { enabled, setEnabled };
}

export function useReduceMotion() {
  const [enabled, setEnabledState] = useState<boolean>(() =>
    readInitialBool("reduceMotion", REDUCE_MOTION_KEY, false),
  );

  const setEnabled = useCallback((v: boolean) => {
    setEnabledState(v);
    safeSet(REDUCE_MOTION_KEY, String(v));
  }, []);

  return { enabled, setEnabled };
}

export function useShowKeyHints() {
  const [enabled, setEnabledState] = useState<boolean>(() =>
    readInitialBool("showKeyHints", SHOW_KEY_HINTS_KEY, false),
  );

  const setEnabled = useCallback((v: boolean) => {
    setEnabledState(v);
    safeSet(SHOW_KEY_HINTS_KEY, String(v));
  }, []);

  return { enabled, setEnabled };
}
