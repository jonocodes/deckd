import type { MediaReading } from "./media-store";
import { isViewOnly } from "./nowplaying-gating";
import { isCurrentSpeed, speedChips } from "./nowplaying-speed";

type Props = {
  id: string;
  reading: MediaReading;
  /** Set the row's speed: the caller sends ``media_command`` ``rate`` with
   * this value. The daemon clamps it to the player's range. */
  onRate: (id: string, rate: number) => void;
};

/** Speed chips for the expanded player (issue #230): 0.75× … 2×, filtered
 * to the player's rate range (``speedChips``), with the chip for the
 * current ``rate`` pressed. The highlight follows the daemon's read-back of
 * ``Rate`` rather than the tap, so a player that ignores the write doesn't
 * look changed. Renders nothing when the player has no usable range. A
 * view-only player (``CanControl = false``, #232) keeps its chips, disabled,
 * so the current speed still reads. */
export function NowPlayingSpeed({ id, reading, onRate }: Props) {
  const chips = speedChips(reading.minimum_rate, reading.maximum_rate);
  if (chips.length === 0) return null;
  const disabled = isViewOnly(reading);
  return (
    <div className="nowplaying-speed" role="group" aria-label="Playback speed">
      {chips.map((chip) => {
        const label = `${chip}×`;
        return (
          <button
            key={chip}
            type="button"
            className="nowplaying-speed-chip"
            aria-label={`Speed ${label}`}
            aria-pressed={isCurrentSpeed(reading.rate, chip)}
            disabled={disabled}
            onClick={() => onRate(id, chip)}
          >
            {label}
          </button>
        );
      })}
    </div>
  );
}
