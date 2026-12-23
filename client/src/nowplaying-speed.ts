export const SPEED_CHIPS: readonly number[] = [0.75, 1, 1.25, 1.5, 2];

/** A player may read its rate back as e.g. ``1.2500001``. */
const EPSILON = 1e-3;

/** Gated on the published rate range, not a ``Can*`` flag: Firefox publishes
 * none and Chrome / Rhythmbox a fixed 1/1, so in practice only VLC and mpv get chips. */
export function speedChips(
  minimum: number | null | undefined,
  maximum: number | null | undefined,
): number[] {
  if (minimum == null || maximum == null || !(minimum < maximum)) return [];
  const chips = SPEED_CHIPS.filter((s) => s >= minimum - EPSILON && s <= maximum + EPSILON);
  return chips.length >= 2 ? chips : [];
}

export function isCurrentSpeed(rate: number | null | undefined, chip: number): boolean {
  return rate != null && Math.abs(rate - chip) < EPSILON;
}
