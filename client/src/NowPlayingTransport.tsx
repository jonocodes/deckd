import { Pause, Play, RotateCcw, RotateCw, SkipBack, SkipForward } from "lucide-react";
import type { MediaReading } from "./media-store";
import { commandEnabled } from "./nowplaying-gating";
import { hasTrackLength } from "./playback-position";

/** The value-less verbs a now-playing control can send.
 * ``seek-back`` / ``seek-forward`` jump ∓``SEEK_STEP_SECONDS`` (the daemon
 * sends MPRIS ``SetPosition``, falling back to ``Seek``). ``raise`` brings
 * the player's window to the front (#233; the expanded header only). */
export type NowPlayingCommand = "play-pause" | "next" | "previous" | "seek-back" | "seek-forward" | "raise";

/** The value-bearing ``media_command`` verbs the expanded player sends —
 * the same wire surface as the VLC widget. ``seek`` is absolute seconds
 * from the scrubber (#228, MPRIS ``SetPosition``); ``rate`` is the speed
 * chips (#230); ``volume`` is the player's own volume, 0..100 (#229). The
 * daemon clamps the value to what the player accepts. */
export type NowPlayingValueCommand = "seek" | "volume" | "rate";

/** Display-only mirror of the daemon's ``deckd.mpris.SEEK_STEP_SECONDS``:
 * the daemon owns the actual offset, this only labels the buttons. */
export const SEEK_STEP_SECONDS = 10;

type Props = {
  id: string;
  reading: MediaReading;
  onCommand: (id: string, command: NowPlayingCommand) => void;
  /** Add the ±10 s skips between previous / play-pause / next. Only the
   * expanded player sets this; list rows stay at three buttons (#227). The
   * skips still only show when the reading has a track length (#244). */
  withSeek?: boolean;
  className?: string;
};

/** Previous / [−10 s] / play-pause / [+10 s] / next for one MPRIS row.
 *
 * Buttons stay in the DOM and go non-reactive (disabled) when
 * ``commandEnabled`` says so (``nowplaying-gating.ts``): ``CanControl`` /
 * ``CanGoPrevious`` / ``CanGoNext`` / ``CanSeek`` = false, or play-pause when
 * the player can't play / pause right now (#232). An unreported flag keeps
 * the button live.
 *
 * The ±10 s skips are **hidden**, not disabled, when the reading has no
 * usable track length (``hasTrackLength``, the same test as the scrubber's
 * LIVE tag — #244): a live stream, or a page that publishes no length (Disney+
 * in Firefox). Without a length the daemon can't aim a ``SetPosition``, and
 * its ``Seek(offset)`` fallback does nothing on a live stream or jumps to the
 * live edge. So a live player's transport is just prev / play-pause / next.
 * ``CanSeek`` false still only disables them. */
export function NowPlayingTransport({ id, reading, onCommand, withSeek = false, className }: Props) {
  const seek = withSeek && hasTrackLength(reading.duration);
  return (
    <div className={className ? `nowplaying-transport ${className}` : "nowplaying-transport"}>
      <button
        type="button"
        className="nowplaying-skip"
        aria-label="Previous"
        disabled={!commandEnabled(reading, "previous")}
        onClick={() => onCommand(id, "previous")}
      >
        <SkipBack fill="currentColor" />
      </button>
      {seek ? (
        <button
          type="button"
          className="nowplaying-skip nowplaying-seek"
          aria-label={`Back ${SEEK_STEP_SECONDS} seconds`}
          disabled={!commandEnabled(reading, "seek-back")}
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
        disabled={!commandEnabled(reading, "play-pause")}
        onClick={() => onCommand(id, "play-pause")}
      >
        {reading.playing ? <Pause fill="currentColor" /> : <Play fill="currentColor" />}
      </button>
      {seek ? (
        <button
          type="button"
          className="nowplaying-skip nowplaying-seek"
          aria-label={`Forward ${SEEK_STEP_SECONDS} seconds`}
          disabled={!commandEnabled(reading, "seek-forward")}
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
        disabled={!commandEnabled(reading, "next")}
        onClick={() => onCommand(id, "next")}
      >
        <SkipForward fill="currentColor" />
      </button>
    </div>
  );
}
