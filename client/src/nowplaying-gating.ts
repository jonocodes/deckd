import type { MediaReading } from "./media-store";
import type { NowPlayingCommand } from "./NowPlayingTransport";

/** Shared by the now-playing row and expanded player so they can't drift.
 * Only an explicit ``false`` disables a control: ``null`` means the player
 * didn't say (or isn't an MPRIS row), and guessing would hide working controls. */

/** Every expanded-player control must consult this on top of its own gate;
 * transport buttons get it through {@link commandEnabled}. */
export function isViewOnly(reading: Pick<MediaReading, "can_control">): boolean {
  return reading.can_control === false;
}

/** Play-pause gates on the action it would take. A paused player with
 * ``CanPause`` false keeps a live Play button: the daemon sends ``Play``, not
 * ``PlayPause`` (which MPRIS fails when ``CanPause`` is false). */
export function commandEnabled(reading: MediaReading, command: NowPlayingCommand): boolean {
  if (isViewOnly(reading)) return false;
  switch (command) {
    case "previous":
      return reading.can_go_previous !== false;
    case "next":
      return reading.can_go_next !== false;
    case "seek-back":
    case "seek-forward":
      return reading.can_seek !== false;
    case "play-pause":
      return reading.playing === true ? reading.can_pause !== false : reading.can_play !== false;
    case "raise":
      // ``can_raise`` is the daemon's own verdict, not a player flag, so only ``true`` counts.
      return reading.can_raise === true;
  }
}
