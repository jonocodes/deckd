/** Speed-chip gating for the expanded now-playing player (issue #230). */

/** The playback speeds the expanded player offers. */
export const SPEED_CHIPS: readonly number[] = [0.75, 1, 1.25, 1.5, 2];

/** Float slack for the range bounds and the current-rate match: a player
 * may read its rate back as e.g. ``1.2500001``. */
const EPSILON = 1e-3;

/** The chips to show for a player's MPRIS ``MinimumRate`` / ``MaximumRate``.
 * Gated on observable data, not a ``Can*`` flag: both bounds present and
 * ``minimum < maximum``, then only the chips inside the range. Firefox
 * publishes no range, Chrome and Rhythmbox a fixed 1/1, so in practice only
 * VLC and mpv get chips. Fewer than two chips in range leaves nothing to
 * choose between, so that shows nothing too. */
export function speedChips(
  minimum: number | null | undefined,
  maximum: number | null | undefined,
): number[] {
  if (minimum == null || maximum == null || !(minimum < maximum)) return [];
  const chips = SPEED_CHIPS.filter((s) => s >= minimum - EPSILON && s <= maximum + EPSILON);
  return chips.length >= 2 ? chips : [];
}

/** Whether ``chip`` is the player's current ``rate`` (the highlighted chip). */
export function isCurrentSpeed(rate: number | null | undefined, chip: number): boolean {
  return rate != null && Math.abs(rate - chip) < EPSILON;
}
