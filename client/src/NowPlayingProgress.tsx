import type { MediaReading } from "./media-store";
import { formatTime, progressFraction, usePlaybackPosition } from "./playback-position";

/** The passive progress line along a now-playing row's bottom edge (issue
 * #226). Drawn only when the player reports a positive ``duration`` — MPRIS
 * ``mpris:length > 0`` — so live streams get no line. While playing it
 * advances between ``media_state`` frames (``usePlaybackPosition``) and snaps
 * to each new one. Not interactive: scrubbing lives in the expanded player. */
export function NowPlayingProgress({ reading }: { reading: MediaReading }) {
  const position = usePlaybackPosition(reading);
  const duration = reading.duration;
  const fraction = progressFraction(position, duration);
  if (fraction === null || position === null || duration == null) return null;
  return (
    <div
      className="nowplaying-progress"
      role="progressbar"
      aria-label="Track position"
      aria-valuemin={0}
      aria-valuemax={Math.round(duration)}
      aria-valuenow={Math.floor(position)}
      aria-valuetext={`${formatTime(position)} of ${formatTime(duration)}`}
    >
      <div className="nowplaying-progress-fill" style={{ transform: `scaleX(${fraction})` }} />
    </div>
  );
}
