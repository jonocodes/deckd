import type { MediaReading } from "./media-store";
import type { NowPlayingCommand } from "./NowPlayingTransport";

/** Capability gating for the now-playing rows and expanded player (issue
 * #232, epic #225). One place decides whether a control is live, so the row
 * and the expanded view can't drift apart.
 *
 * Every rule follows the same convention as ``can_seek``: only an explicit
 * ``false`` from the player disables a control. ``null`` / absent means the
 * player didn't say (or isn't an MPRIS row), and stays live rather than
 * guessing. Most players hard-code these flags to true
 * (``docs/research/mpris-capabilities.md``), so this rarely changes what's
 * shown; the epic's observable-data gates (``mpris:length > 0`` for the
 * scrubber, ``MinimumRate < MaximumRate`` for speed, …) sit on top. */

/** ``CanControl = false``: the player can be watched but not driven. The row
 * shows a "view only" marker and the expanded player a banner.
 *
 * **Every control the expanded player adds must consult this** — scrubber,
 * volume, speed, bring-to-front — and render disabled when it's true, on top
 * of its own gate. Transport buttons get it through {@link commandEnabled}. */
export function isViewOnly(reading: Pick<MediaReading, "can_control">): boolean {
  return reading.can_control === false;
}

/** Whether a transport button is live for this player.
 *
 * - ``CanControl`` false disables everything.
 * - Previous / next follow ``CanGoPrevious`` / ``CanGoNext``; the ±10 s skips
 *   follow ``CanSeek``; bring-to-front follows ``can_raise`` (#233).
 * - Play-pause is disabled when the action it would take isn't allowed:
 *   ``CanPause`` while playing, ``CanPlay`` while paused or stopped. An
 *   unknown playback state counts as not playing, matching the Play icon the
 *   button shows then. A paused player with ``CanPause`` false keeps a live
 *   Play button: the daemon sends it ``Play``, not ``PlayPause`` (which the
 *   MPRIS spec has fail when ``CanPause`` is false). */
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
      // Unlike the flags above, ``can_raise`` is the daemon's own verdict
      // (#233: a matching window, or MPRIS ``CanRaise``), so only an
      // explicit ``true`` makes it live.
      return reading.can_raise === true;
  }
}
