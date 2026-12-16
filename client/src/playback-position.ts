import { useEffect, useState } from "react";
import type { MediaReading } from "./media-store";

/** The playhead slice of a ``media_state`` reading. ``received_at`` is the
 * client's own ``performance.now()`` stamp for the frame (set by the media
 * store), not a wire field. */
export type PlaybackReading = Pick<MediaReading, "position" | "duration" | "rate" | "playing"> & {
  received_at?: number;
};

/** Where the playhead is ``elapsedSeconds`` after a frame arrived (issue #226).
 *
 * The daemon sends ``position`` as of the moment it sent the frame; between
 * frames the playhead moves at ``rate`` while ``playing``. A missing or
 * non-positive rate counts as 1× — Firefox reports ``Rate = 0`` while paused,
 * so ``playing`` is the only paused signal. The result never runs backwards
 * past the frame and never exceeds a known ``duration``. ``null`` when the
 * position itself is unknown. */
export function extrapolatePosition(reading: PlaybackReading, elapsedSeconds: number): number | null {
  const { position, duration } = reading;
  if (position == null) return null;
  let at = position;
  if (reading.playing === true) {
    const rate = reading.rate != null && reading.rate > 0 ? reading.rate : 1;
    at += Math.max(0, elapsedSeconds) * rate;
  }
  if (duration != null && duration > 0) at = Math.min(at, duration);
  return at;
}

/** ``position`` as a 0–1 share of ``duration``, or ``null`` when there is no
 * line to draw: the duration is unknown or ``<= 0`` (live streams), or the
 * position is unknown. */
export function progressFraction(
  position: number | null | undefined,
  duration: number | null | undefined,
): number | null {
  if (position == null || duration == null || !(duration > 0)) return null;
  return Math.min(1, Math.max(0, position / duration));
}

/** ``m:ss`` (or ``h:mm:ss`` past an hour) for a playhead time in seconds. */
export function formatTime(seconds: number): string {
  const total = Number.isFinite(seconds) && seconds > 0 ? Math.floor(seconds) : 0;
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = String(total % 60).padStart(2, "0");
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
}

const defaultNow = () => performance.now();

/** The live playhead for a reading, re-rendering every ``tickMs`` while it is
 * playing (issue #226). Shared by the now-playing row's progress line and the
 * expanded player's scrubber.
 *
 * Anchored on the reading's ``received_at`` stamp, so every new frame snaps
 * the playhead to the daemon's value; a reading without one (fixtures,
 * stories) is anchored at first render. No timer runs while paused. ``now``
 * is the clock (``performance.now`` by default), injectable for tests. */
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
