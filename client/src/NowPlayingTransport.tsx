import { Pause, Play, RotateCcw, RotateCw, SkipBack, SkipForward } from "lucide-react";
import type { MediaReading } from "./media-store";

/** The value-less transport verbs a now-playing control can send.
 * ``seek-back`` / ``seek-forward`` jump ∓``SEEK_STEP_SECONDS`` (the daemon
 * sends MPRIS ``SetPosition``, falling back to ``Seek``). */
export type NowPlayingCommand = "play-pause" | "next" | "previous" | "seek-back" | "seek-forward";

/** Display-only mirror of the daemon's ``deckd.mpris.SEEK_STEP_SECONDS``:
 * the daemon owns the actual offset, this only labels the buttons. */
export const SEEK_STEP_SECONDS = 10;

type Props = {
  id: string;
  reading: MediaReading;
  onCommand: (id: string, command: NowPlayingCommand) => void;
  /** Add the ±10 s skips between previous / play-pause / next. Only the
   * expanded player sets this; list rows stay at three buttons (#227). */
  withSeek?: boolean;
  className?: string;
};

/** Previous / [−10 s] / play-pause / [+10 s] / next for one MPRIS row.
 *
 * Buttons stay in the DOM and go non-reactive (disabled) when the player
 * reports ``CanGoPrevious`` / ``CanGoNext`` / ``CanSeek`` = false; an
 * unreported flag keeps the button live. Play-pause is always reactive. */
export function NowPlayingTransport({ id, reading, onCommand, withSeek = false, className }: Props) {
  return (
    <div className={className ? `nowplaying-transport ${className}` : "nowplaying-transport"}>
      <button
        type="button"
        className="nowplaying-skip"
        aria-label="Previous"
        disabled={reading.can_go_previous === false}
        onClick={() => onCommand(id, "previous")}
      >
        <SkipBack fill="currentColor" />
      </button>
      {withSeek ? (
        <button
          type="button"
          className="nowplaying-skip nowplaying-seek"
          aria-label={`Back ${SEEK_STEP_SECONDS} seconds`}
          disabled={reading.can_seek === false}
          onClick={() => onCommand(id, "seek-back")}
        >
          <RotateCcw aria-hidden />
          <span className="nowplaying-seek-label" aria-hidden>
            {SEEK_STEP_SECONDS}
          </span>
        </button>
      ) : null}
      <button
        type="button"
        className="nowplaying-play"
        data-autofocus
        aria-label={reading.playing ? "Pause" : "Play"}
        aria-pressed={Boolean(reading.playing)}
        onClick={() => onCommand(id, "play-pause")}
      >
        {reading.playing ? <Pause fill="currentColor" /> : <Play fill="currentColor" />}
      </button>
      {withSeek ? (
        <button
          type="button"
          className="nowplaying-skip nowplaying-seek"
          aria-label={`Forward ${SEEK_STEP_SECONDS} seconds`}
          disabled={reading.can_seek === false}
          onClick={() => onCommand(id, "seek-forward")}
        >
          <RotateCw aria-hidden />
          <span className="nowplaying-seek-label" aria-hidden>
            {SEEK_STEP_SECONDS}
          </span>
        </button>
      ) : null}
      <button
        type="button"
        className="nowplaying-skip"
        aria-label="Next"
        disabled={reading.can_go_next === false}
        onClick={() => onCommand(id, "next")}
      >
        <SkipForward fill="currentColor" />
      </button>
    </div>
  );
}
