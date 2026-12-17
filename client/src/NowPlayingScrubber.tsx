import { useEffect, useRef, useState } from "react";
import type { CSSProperties } from "react";
import type { MediaReading } from "./media-store";
import { isViewOnly } from "./nowplaying-gating";
import { extrapolatePosition, formatTime, hasTrackLength, usePlaybackPosition } from "./playback-position";

/** How long a released thumb holds where it was dropped while waiting for
 * a frame that confirms the seek. The daemon re-reads ``Position`` on its
 * next 1 Hz tick after a seek; browsers apply it asynchronously, so the
 * first frame can still carry the old position. Past this, the player's
 * real position wins (the seek failed, or the player clamped it). */
export const SEEK_HOLD_MS = 3000;

/** A frame within this many seconds of the dropped position confirms the
 * seek. Firefox and Rhythmbox truncate ``Position`` to whole seconds. */
const SEEK_CONFIRM_SECONDS = 2;

type Props = {
  reading: MediaReading;
  /** One absolute seek, in seconds, when the thumb is released. */
  onSeek: (seconds: number) => void;
};

/** Where the thumb was dropped, as a playhead of its own: it keeps moving at
 * the reading's rate while playing, anchored at the release. */
type Held = { position: number; at: number };

/** Whether a frame confirms a held seek: its position is within
 * ``SEEK_CONFIRM_SECONDS`` of where the held thumb had got to when the frame
 * arrived (its ``received_at`` stamp, on the same ``performance.now`` clock
 * as ``held.at``; a stamp-less fixture frame counts as arriving at once). */
function confirmsHold(reading: MediaReading, held: Held): boolean {
  if (reading.position == null) return false;
  const elapsed = ((reading.received_at ?? held.at) - held.at) / 1000;
  const expected = extrapolatePosition({ ...reading, position: held.position }, elapsed);
  return expected !== null && Math.abs(reading.position - expected) <= SEEK_CONFIRM_SECONDS;
}

/** The expanded player's position scrubber (issue #228, epic #225).
 *
 * Elapsed / remaining times under a native range input (keyboard and
 * screen-reader support for free). Gating follows observable data, not
 * ``Can*`` flags (docs/research/mpris-capabilities.md):
 *
 * - **No ``duration``** (``mpris:length`` missing or ``<= 0`` —
 *   ``hasTrackLength``): a live stream. Show a LIVE marker and no slider —
 *   Firefox and mpv report ``CanSeek = true`` even then, so the flag can't
 *   decide. The transport hides ±10 s on the same test (#244).
 * - **``can_seek === false``**, or a view-only player (``CanControl =
 *   false``, #232 — ``isViewOnly``): the slider still shows the position
 *   but is disabled.
 *
 * Sending is release-only: dragging moves the thumb and previews the times
 * locally, and the browser's ``change`` event (fired when the finger lifts,
 * or per committed keyboard step) sends one ``seek``. While a finger is on
 * the thumb, incoming ``media_state`` frames don't move it. After release
 * the thumb holds the dropped position (see ``SEEK_HOLD_MS``) so it doesn't
 * flick back to the pre-seek position for a frame. Between frames the
 * thumb advances with the shared extrapolation from #226. */
export function NowPlayingScrubber({ reading, onSeek }: Props) {
  const duration = reading.duration;
  const seekable = hasTrackLength(duration);
  const inputRef = useRef<HTMLInputElement>(null);
  // Value under the finger, or null when not dragging: while set, it is
  // what the thumb shows, whatever frames arrive.
  const [drag, setDrag] = useState<number | null>(null);
  // The last dragged value, kept for the release's ``change`` even if the
  // display has already let go of it (see ``endGesture``).
  const lastDragRef = useRef<number | null>(null);
  const [held, setHeld] = useState<Held | null>(null);
  const onSeekRef = useRef(onSeek);
  onSeekRef.current = onSeek;

  // Release-only sending rides the native ``change`` event: React's
  // ``onChange`` is really ``input`` (it fires on every drag step).
  useEffect(() => {
    const input = inputRef.current;
    if (!input) return;
    const onCommit = () => {
      const value = lastDragRef.current ?? Number(input.value);
      lastDragRef.current = null;
      setDrag(null);
      if (!Number.isFinite(value)) return;
      setHeld({ position: value, at: performance.now() });
      onSeekRef.current(value);
    };
    input.addEventListener("change", onCommit);
    return () => input.removeEventListener("change", onCommit);
    // Re-bind when the slider (re)mounts: a live stream unmounts it.
  }, [seekable]);

  // A drag that ends where it started fires no ``change``; let frames back
  // in once the finger lifts. Deferred so the thumb doesn't flick before a
  // real ``change`` (which follows the pointer-up); that one sends
  // ``lastDragRef`` either way.
  const endGesture = () => {
    setTimeout(() => setDrag(null), 0);
  };

  // Stop holding after ``SEEK_HOLD_MS`` whatever happens...
  useEffect(() => {
    if (!held) return;
    const id = setTimeout(() => setHeld(null), SEEK_HOLD_MS);
    return () => clearTimeout(id);
  }, [held]);
  // ...or as soon as a new frame lands near where the held thumb is by the
  // time the frame arrived. Checked while rendering the new frame (React's
  // "adjust state when a prop changes" pattern), so the stale thumb never
  // paints over a confirming frame.
  const frameKey = `${reading.received_at ?? ""}|${reading.position ?? ""}`;
  const [seenFrame, setSeenFrame] = useState(frameKey);
  if (frameKey !== seenFrame) {
    setSeenFrame(frameKey);
    if (held && confirmsHold(reading, held)) setHeld(null);
  }

  const live = usePlaybackPosition(
    held ? { ...reading, position: held.position, received_at: held.at } : reading,
  );

  if (!hasTrackLength(duration)) {
    return (
      <div className="nowplaying-scrub nowplaying-scrub-live">
        <span className="nowplaying-live">
          <span className="nowplaying-live-dot" aria-hidden>
            ●
          </span>{" "}
          LIVE
        </span>
      </div>
    );
  }

  const position = drag ?? live;
  const shown = position === null ? null : Math.min(Math.max(position, 0), duration);
  const value = shown ?? 0;
  const fill = { "--scrub-fill": `${(value / duration) * 100}%` } as CSSProperties;
  return (
    <div className="nowplaying-scrub">
      <input
        ref={inputRef}
        type="range"
        className="slider nowplaying-scrub-input"
        aria-label="Playback position"
        aria-valuetext={`${shown === null ? "unknown" : formatTime(shown)} of ${formatTime(duration)}`}
        min={0}
        max={duration}
        step="any"
        value={value}
        style={fill}
        disabled={reading.can_seek === false || isViewOnly(reading)}
        onChange={(event) => {
          // The native ``change`` (release) is handled above; this is a
          // drag step.
          if (event.nativeEvent.type === "change") return;
          const value = Number(event.target.value);
          lastDragRef.current = value;
          setDrag(value);
        }}
        onPointerUp={endGesture}
        onPointerCancel={endGesture}
        onBlur={endGesture}
      />
      <div className="nowplaying-scrub-times" aria-hidden>
        <span>{shown === null ? "-:--" : formatTime(shown)}</span>
        <span>{shown === null ? "-:--" : `−${formatTime(duration - shown)}`}</span>
      </div>
    </div>
  );
}
