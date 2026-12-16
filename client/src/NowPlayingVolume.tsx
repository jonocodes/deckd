import { useCallback, useEffect, useRef, useState } from "react";
import type { ChangeEvent } from "react";
import { Volume, Volume1, Volume2, VolumeX } from "lucide-react";
import type { MediaReading } from "./media-store";
import { isViewOnly } from "./nowplaying-gating";

/** Minimum gap between two ``volume`` commands while a finger drags the
 * slider. Each one is a D-Bus write plus a read-back on the daemon, so a
 * drag is thinned to ~10 a second; the last value is always sent. */
export const VOLUME_SEND_INTERVAL_MS = 100;

/** How long the slider keeps showing the value the user picked before it
 * defers to the daemon. The daemon re-reads ``Volume`` after each write
 * and sends what the player really did on its next tick (≤1 s); if that
 * matches, the hold ends at once. If the player ignored or clamped the
 * write, the slider moves to the real value when the hold runs out. */
export const VOLUME_HOLD_MS = 1500;

type Props = {
  id: string;
  reading: MediaReading;
  /** Send ``media_command`` ``volume`` (0..100) for this row. */
  onVolume: (id: string, value: number) => void;
};

/** Per-player volume slider for the expanded player (issue #229, epic #225).
 *
 * This is the player's own MPRIS ``Volume``, not the system volume. It only
 * renders when the daemon sends a ``volume`` for the row: the daemon leaves
 * it out when the player reports none, and for browser players
 * (``firefox.*`` / ``chromium.*``), whose value is fake and whose writes
 * misbehave. So the browser rule lives daemon-side and this just hides.
 * A view-only player (``CanControl = false``, #232) keeps the slider so its
 * volume still reads, but disabled. */
export function NowPlayingVolume({ id, reading, onVolume }: Props) {
  if (reading.volume == null) return null;
  return (
    <VolumeSlider
      id={id}
      reported={reading.volume}
      disabled={isViewOnly(reading)}
      onVolume={onVolume}
    />
  );
}

function VolumeSlider({
  id,
  reported,
  disabled,
  onVolume,
}: {
  id: string;
  reported: number;
  disabled: boolean;
  onVolume: Props["onVolume"];
}) {
  // The value under the finger, or just released and not yet confirmed.
  // ``null`` shows the daemon's (read-back) value.
  const [held, setHeld] = useState<number | null>(null);
  const pointerDown = useRef(false);
  const holdTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const sendTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastSentAt = useRef(-Infinity);
  const pending = useRef<number | null>(null);
  // Whether ``reported`` has changed since the last command went out. Only
  // such a value can be the daemon's read-back of what was sent; the one
  // showing when the user moved the slider is not, even if it matches.
  const freshSinceSend = useRef(false);
  const lastReported = useRef(reported);
  const send = useRef({ id, onVolume });
  send.current = { id, onVolume };

  const flush = useCallback(() => {
    sendTimer.current = null;
    const value = pending.current;
    if (value === null) return;
    pending.current = null;
    freshSinceSend.current = false;
    lastSentAt.current = Date.now();
    send.current.onVolume(send.current.id, value);
  }, []);

  const queueSend = useCallback(
    (value: number) => {
      pending.current = value;
      if (sendTimer.current !== null) return;
      const wait = lastSentAt.current + VOLUME_SEND_INTERVAL_MS - Date.now();
      if (wait <= 0) flush();
      else sendTimer.current = setTimeout(flush, wait);
    },
    [flush],
  );

  const armHold = useCallback(() => {
    if (holdTimer.current !== null) clearTimeout(holdTimer.current);
    holdTimer.current = null;
    // Never snap the slider under a finger that is still on it.
    if (pointerDown.current) return;
    holdTimer.current = setTimeout(() => {
      holdTimer.current = null;
      setHeld(null);
    }, VOLUME_HOLD_MS);
  }, []);

  // The daemon confirmed the value we sent: stop holding. A value still
  // waiting out the throttle has not been sent, so nothing confirms it yet.
  useEffect(() => {
    if (reported !== lastReported.current) {
      lastReported.current = reported;
      freshSinceSend.current = true;
    }
    if (held === null || pointerDown.current || reported !== held) return;
    if (!freshSinceSend.current || pending.current !== null) return;
    if (holdTimer.current !== null) clearTimeout(holdTimer.current);
    holdTimer.current = null;
    setHeld(null);
  }, [reported, held]);

  const onPointerDown = () => {
    pointerDown.current = true;
    if (holdTimer.current !== null) clearTimeout(holdTimer.current);
    holdTimer.current = null;
  };

  // The finger / button lets go. Listened for on the window: a mouse can
  // leave the slider before it releases.
  useEffect(() => {
    const release = () => {
      if (!pointerDown.current) return;
      pointerDown.current = false;
      armHold();
    };
    window.addEventListener("pointerup", release);
    window.addEventListener("pointercancel", release);
    return () => {
      window.removeEventListener("pointerup", release);
      window.removeEventListener("pointercancel", release);
    };
  }, [armHold]);

  // Unmount (‹ Players, or the row went away): drop the timers, but still
  // deliver the last value of a drag in progress.
  useEffect(
    () => () => {
      if (holdTimer.current !== null) clearTimeout(holdTimer.current);
      if (sendTimer.current !== null) clearTimeout(sendTimer.current);
      flush();
    },
    [flush],
  );

  const onChange = (event: ChangeEvent<HTMLInputElement>) => {
    if (disabled) return;
    const value = Number(event.target.value);
    setHeld(value);
    queueSend(value);
    armHold();
  };

  const value = held ?? reported;
  const Icon = value === 0 ? VolumeX : value < 34 ? Volume : value < 67 ? Volume1 : Volume2;
  return (
    <div className="nowplaying-volume">
      <Icon className="nowplaying-volume-icon" aria-hidden />
      <input
        type="range"
        min={0}
        max={100}
        step={1}
        value={value}
        aria-label="Volume"
        aria-valuetext={`${value} percent`}
        disabled={disabled}
        onChange={onChange}
        onPointerDown={onPointerDown}
      />
      {/* Visual only: an <output> is a live region, and the slider's
          aria-valuetext already says the number. */}
      <output aria-hidden>{value}</output>
    </div>
  );
}
