import { useEffect, useState } from "react";
import type { MediaReading } from "./media-store";

/** ``received_at`` is the media store's ``performance.now()`` stamp, not a wire field. */
export type PlaybackReading = Pick<MediaReading, "position" | "duration" | "rate" | "playing"> & {
  received_at?: number;
};

/** The one "is this a live stream" test. Players signal it with a missing
 * ``mpris:length`` (mpv, Firefox) or ``<= 0`` (VLC's −1, Rhythmbox's 0).
 * ``CanSeek`` can't stand in: Firefox and mpv report ``true`` for live streams. */
export function hasTrackLength(duration: number | null | undefined): duration is number {
  return duration != null && duration > 0;
}

/** A non-positive rate counts as 1×: Firefox reports ``Rate = 0`` while
 * paused, so ``playing`` is the only paused signal. */
export function extrapolatePosition(reading: PlaybackReading, elapsedSeconds: number): number | null {
  const { position, duration } = reading;
  if (position == null) return null;
  let at = position;
  if (reading.playing === true) {
    const rate = reading.rate != null && reading.rate > 0 ? reading.rate : 1;
    at += Math.max(0, elapsedSeconds) * rate;
  }
  if (hasTrackLength(duration)) at = Math.min(at, duration);
  return at;
}

export function progressFraction(
  position: number | null | undefined,
  duration: number | null | undefined,
): number | null {
  if (position == null || !hasTrackLength(duration)) return null;
  return Math.min(1, Math.max(0, position / duration));
}

export function formatTime(seconds: number): string {
  const total = Number.isFinite(seconds) && seconds > 0 ? Math.floor(seconds) : 0;
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = String(total % 60).padStart(2, "0");
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
}

const defaultNow = () => performance.now();

/** Re-renders every ``tickMs`` while playing. A reading without ``received_at``
 * (fixtures, stories) is anchored at first render. */
export function usePlaybackPosition(
  reading: PlaybackReading | undefined,
  { tickMs = 250, now = defaultNow }: { tickMs?: number; now?: () => number } = {},
): number | null {
  const [mountedAt] = useState(now);
  const [tick, setTick] = useState(now);
  const ticking = reading?.playing === true && reading.position != null;
  useEffect(() => {
    if (!ticking) return;
    const id = setInterval(() => setTick(now()), tickMs);
    return () => clearInterval(id);
  }, [ticking, tickMs, now]);
  if (!reading) return null;
  const anchor = reading.received_at ?? mountedAt;
  return extrapolatePosition(reading, ticking ? (tick - anchor) / 1000 : 0);
}
