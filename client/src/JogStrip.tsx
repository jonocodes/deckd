import { useRef } from "react";
import type { CSSProperties, KeyboardEvent } from "react";
import { ChevronsUpDown } from "lucide-react";

/** Lets the chrome strip pass just an id, with no grid placement. */
export type JogHandle = {
  id: string;
  label?: string | null;
};

export type JogStripProps = {
  widget: JogHandle;
  style?: CSSProperties;
  className?: string;
  variant?: "grid" | "chrome";
  /** High-resolution wheel units per CSS pixel. */
  scale: number;
  invert: boolean;
  onJog: (id: string, delta: number) => void;
  onJogEnd: (id: string, velocity: number) => void;
};

/** One mouse-wheel notch, so a keypress feels like one wheel click. */
const KEY_STEP = 120;

const KEY_MAP: Record<string, { sign: number; big: boolean } | undefined> = {
  ArrowUp: { sign: -1, big: false },
  ArrowRight: { sign: -1, big: false },
  ArrowDown: { sign: 1, big: false },
  ArrowLeft: { sign: 1, big: false },
  PageUp: { sign: -1, big: true },
  PageDown: { sign: 1, big: true },
};

export function JogStrip({
  widget,
  style,
  className,
  variant = "grid",
  scale,
  invert,
  onJog,
  onJogEnd,
}: JogStripProps) {
  const activePointer = useRef<number | null>(null);
  const lastY = useRef(0);
  const lastT = useRef(0);
  const velocity = useRef(0);
  const pending = useRef(0);
  const raf = useRef<number | null>(null);
  // Refs so a mid-gesture re-render can't leave pointer callbacks with stale values.
  const scaleRef = useRef(scale);
  scaleRef.current = scale;
  const signRef = useRef(invert ? -1 : 1);
  signRef.current = invert ? -1 : 1;
  const repeatTimer = useRef<number | null>(null);
  const repeatDelta = useRef(0);

  const flush = () => {
    raf.current = null;
    const whole = Math.trunc(pending.current);
    pending.current -= whole;
    if (whole !== 0) onJog(widget.id, whole);
  };

  const scheduleFlush = () => {
    if (raf.current === null) raf.current = window.requestAnimationFrame(flush);
  };

  const finish = (el: HTMLElement, pointerId: number, sendMomentum: boolean) => {
    if (activePointer.current !== pointerId) return;
    activePointer.current = null;
    if (el.hasPointerCapture(pointerId)) el.releasePointerCapture(pointerId);
    if (raf.current !== null) {
      window.cancelAnimationFrame(raf.current);
      flush();
    }
    onJogEnd(widget.id, sendMomentum ? Math.round(velocity.current) : 0);
  };

  const stopRepeat = () => {
    if (repeatTimer.current !== null) {
      window.clearTimeout(repeatTimer.current);
      repeatTimer.current = null;
    }
    repeatDelta.current = 0;
  };

  // A held key moves only on the component's own timer: OS auto-repeat
  // keydowns arrive at the OS's rate and would add to it.
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    // There is no "scroll to end" message; one huge delta has the same effect.
    if (e.key === "Home") {
      e.preventDefault();
      if (!e.repeat) onJog(widget.id, -10000);
      return;
    }
    if (e.key === "End") {
      e.preventDefault();
      if (!e.repeat) onJog(widget.id, 10000);
      return;
    }
    const keySpec = KEY_MAP[e.key];
    if (!keySpec) return;
    e.preventDefault();
    if (e.repeat) return;
    const { sign: rawSign, big } = keySpec;
    const delta = (big ? KEY_STEP * 8 : KEY_STEP) * rawSign * signRef.current;
    onJog(widget.id, delta);
    stopRepeat();
    repeatDelta.current = delta;
    // 250 ms initial delay (the OS convention), then every 50 ms.
    repeatTimer.current = window.setTimeout(() => {
      repeatTimer.current = window.setInterval(() => {
        onJog(widget.id, repeatDelta.current);
      }, 50);
    }, 250);
  };

  const onKeyUp = (e: KeyboardEvent<HTMLDivElement>) => {
    if (
      e.key === "ArrowUp" ||
      e.key === "ArrowDown" ||
      e.key === "ArrowLeft" ||
      e.key === "ArrowRight" ||
      e.key === "PageUp" ||
      e.key === "PageDown"
    ) {
      stopRepeat();
    }
  };

  const accessibleLabel = variant === "chrome"
    ? `scroll strip (use arrow keys or page up/down to scroll)`
    : `${widget.label ?? widget.id} scroll strip (use arrow keys or page up/down to scroll)`;

  return (
    <div
      className={["cell", "cell-jogstrip", className].filter(Boolean).join(" ")}
      style={style}
      tabIndex={0}
      aria-label={accessibleLabel}
      onKeyDown={onKeyDown}
      onKeyUp={onKeyUp}
      onBlur={stopRepeat}
      onPointerDown={(e) => {
        e.preventDefault();
        activePointer.current = e.pointerId;
        lastY.current = e.clientY;
        lastT.current = e.timeStamp;
        velocity.current = 0;
        pending.current = 0;
        e.currentTarget.setPointerCapture(e.pointerId);
      }}
      onPointerMove={(e) => {
        if (activePointer.current !== e.pointerId) return;
        e.preventDefault();
        const dt = Math.max((e.timeStamp - lastT.current) / 1000, 0.001);
        const delta = (lastY.current - e.clientY) * scaleRef.current * signRef.current;
        pending.current += delta;
        velocity.current = delta / dt;
        lastY.current = e.clientY;
        lastT.current = e.timeStamp;
        scheduleFlush();
      }}
      onPointerUp={(e) => finish(e.currentTarget, e.pointerId, true)}
      onPointerCancel={(e) => finish(e.currentTarget, e.pointerId, false)}
    >
      {variant === "grid" ? (
        <>
          <ChevronsUpDown className="jog-mark" aria-hidden />
          <span className="label">{widget.label ?? widget.id}</span>
          <span className="hint">scale {scale} · drag or arrow keys</span>
        </>
      ) : (
        <>
          <ChevronsUpDown className="jog-mark" aria-hidden />
          <span className="hint chrome-jogstrip-hint">scroll · arrow keys</span>
        </>
      )}
    </div>
  );
}
