import { useRef } from "react";
import type { KeyboardEvent } from "react";

type Props = {
  onPad: (dx: number, dy: number) => void;
  onTap: (fingers: number) => void;
  onDrag: (state: "start" | "end") => void;
  /** 1.0 is raw: 1 CSS pixel = 1 uinput unit. */
  sensitivity: number;
};

const TAP_MAX_MS = 250;
const TAP_MAX_PX = 10;
const DOUBLE_TAP_WINDOW_MS = 400;
const KEY_STEP = 1;
const BIG_STEP = 16;
const REPEAT_DELAY_MS = 250;
const REPEAT_INTERVAL_MS = 50;

type PointerState = {
  startX: number;
  startY: number;
  lastX: number;
  lastY: number;
  startT: number;
  moved: boolean;
};

/** Gestures are detected client-side. Tap-and-a-half (tap, then quickly
 * touch and drag) holds a ``pad_drag`` until lift.
 *
 * State lives in refs so re-renders never touch the pointer hot path, and
 * pointer capture keeps a finger that slides off the pad reporting moves. */
export function Trackpad({ onPad, onTap, onDrag, sensitivity }: Props) {
  // Mid-gesture setting changes take effect on the next move, without a stale closure.
  const sensRef = useRef(sensitivity);
  sensRef.current = sensitivity;
  const pointers = useRef<Map<number, PointerState>>(new Map());
  const maxFingers = useRef(0);
  const lastTapAt = useRef(0);
  const dragLocked = useRef(false);
  const dragPointerId = useRef<number | null>(null);
  // pointermove deltas are fractional but uinput REL_X/REL_Y (and PadMessage)
  // take ints, so the remainder carries into the next frame.
  const pendingDx = useRef(0);
  const pendingDy = useRef(0);
  const repeatTimer = useRef<number | null>(null);
  const repeatDir = useRef<{ dx: number; dy: number } | null>(null);

  const flushPad = () => {
    const wx = Math.trunc(pendingDx.current);
    const wy = Math.trunc(pendingDy.current);
    if (wx === 0 && wy === 0) return;
    pendingDx.current -= wx;
    pendingDy.current -= wy;
    onPad(wx, wy);
  };

  const resetGesture = () => {
    maxFingers.current = 0;
    pendingDx.current = 0;
    pendingDy.current = 0;
  };

  const stopRepeat = () => {
    if (repeatTimer.current !== null) {
      window.clearTimeout(repeatTimer.current);
      repeatTimer.current = null;
    }
    repeatDir.current = null;
  };

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    let dx = 0;
    let dy = 0;
    let big = false;
    switch (e.key) {
      case "ArrowLeft":
      case "Numpad4":
        dx = -1;
        break;
      case "ArrowRight":
      case "Numpad6":
        dx = 1;
        break;
      case "ArrowUp":
      case "Numpad8":
        dy = -1;
        break;
      case "ArrowDown":
      case "Numpad2":
        dy = 1;
        break;
      case "Numpad7":
        dx = -1;
        dy = -1;
        break;
      case "Numpad9":
        dx = 1;
        dy = -1;
        break;
      case "Numpad1":
        dx = -1;
        dy = 1;
        break;
      case "Numpad3":
        dx = 1;
        dy = 1;
        break;
      case "PageUp":
        dy = -1;
        big = true;
        break;
      case "PageDown":
        dy = 1;
        big = true;
        break;
      case "Home":
        e.preventDefault();
        // Relative jumps far enough to pin the cursor to a screen corner.
        onPad(-10000, -10000);
        return;
      case "End":
        e.preventDefault();
        onPad(10000, 10000);
        return;
      case " ":
      case "Enter":
        e.preventDefault();
        onTap(1);
        return;
      default:
        return;
    }
    e.preventDefault();
    const step = (big ? BIG_STEP : KEY_STEP) * sensRef.current;
    const fdx = Math.round(dx * step);
    const fdy = Math.round(dy * step);
    if (fdx !== 0 || fdy !== 0) onPad(fdx, fdy);
    // OS key repeat fires keydown again with the same direction, which
    // mustn't restart the timer.
    const dir = { dx, dy };
    if (
      repeatTimer.current === null ||
      !repeatDir.current ||
      repeatDir.current.dx !== dir.dx ||
      repeatDir.current.dy !== dir.dy
    ) {
      stopRepeat();
      repeatDir.current = dir;
      repeatTimer.current = window.setTimeout(() => {
        repeatTimer.current = window.setInterval(() => {
          const d = repeatDir.current;
          if (!d) return;
          const s = KEY_STEP * sensRef.current;
          onPad(Math.round(d.dx * s), Math.round(d.dy * s));
        }, REPEAT_INTERVAL_MS);
      }, REPEAT_DELAY_MS);
    }
  };

  const onKeyUp = () => {
    stopRepeat();
  };

  return (
    <div
      className="trackpad"
      role="application"
      tabIndex={0}
      aria-label="Trackpad (use arrow keys to move, space or enter to click, page up/down for bigger steps)"
      onKeyDown={onKeyDown}
      onKeyUp={onKeyUp}
      onBlur={stopRepeat}
      onPointerDown={(e) => {
        e.preventDefault();
        e.currentTarget.setPointerCapture(e.pointerId);
        const now = e.timeStamp;

        // Tap-and-a-half: a touch inside the double-tap window promotes to a drag lock.
        if (
          pointers.current.size === 0 &&
          !dragLocked.current &&
          now - lastTapAt.current < DOUBLE_TAP_WINDOW_MS
        ) {
          dragLocked.current = true;
          dragPointerId.current = e.pointerId;
          lastTapAt.current = 0;
          onDrag("start");
        }

        pointers.current.set(e.pointerId, {
          startX: e.clientX,
          startY: e.clientY,
          lastX: e.clientX,
          lastY: e.clientY,
          startT: now,
          moved: false,
        });
        maxFingers.current = Math.max(maxFingers.current, pointers.current.size);
      }}
      onPointerMove={(e) => {
        const p = pointers.current.get(e.pointerId);
        if (!p) return;
        e.preventDefault();
        const dx = e.clientX - p.lastX;
        const dy = e.clientY - p.lastY;
        p.lastX = e.clientX;
        p.lastY = e.clientY;
        if (
          Math.abs(e.clientX - p.startX) > TAP_MAX_PX ||
          Math.abs(e.clientY - p.startY) > TAP_MAX_PX
        ) {
          p.moved = true;
        }

        // A second finger suppresses movement so pinching doesn't jitter the cursor.
        const routeMove =
          dragLocked.current
            ? e.pointerId === dragPointerId.current
            : pointers.current.size === 1;
        if (routeMove) {
          pendingDx.current += dx * sensRef.current;
          pendingDy.current += dy * sensRef.current;
          flushPad();
        }
      }}
      onPointerUp={(e) => {
        const p = pointers.current.get(e.pointerId);
        if (!p) return;
        e.preventDefault();
        pointers.current.delete(e.pointerId);
        if (e.currentTarget.hasPointerCapture(e.pointerId)) {
          e.currentTarget.releasePointerCapture(e.pointerId);
        }

        if (dragLocked.current && e.pointerId === dragPointerId.current) {
          dragLocked.current = false;
          dragPointerId.current = null;
          onDrag("end");
          if (pointers.current.size === 0) resetGesture();
          return;
        }

        const isTap =
          e.timeStamp - p.startT < TAP_MAX_MS && !p.moved;

        if (pointers.current.size === 0) {
          // Three or more fingers is a stray touch during a gesture: fire nothing.
          if (isTap && maxFingers.current === 2) {
            onTap(2);
          } else if (isTap && maxFingers.current === 1) {
            onTap(1);
            lastTapAt.current = e.timeStamp;
          }
          resetGesture();
        }
      }}
      onPointerCancel={(e) => {
        const p = pointers.current.get(e.pointerId);
        if (!p) return;
        pointers.current.delete(e.pointerId);
        if (dragLocked.current && e.pointerId === dragPointerId.current) {
          dragLocked.current = false;
          dragPointerId.current = null;
          onDrag("end");
        }
        if (pointers.current.size === 0) {
          // So the next touch doesn't accidentally drag-lock.
          lastTapAt.current = 0;
          resetGesture();
        }
      }}
    >
      <span className="trackpad-hint">trackpad</span>
    </div>
  );
}
