/** Reflow geometry (ADR-0011): capacity (minCell -> visible count), then
 * shape (visible count -> cols + cell size). Row filling is left to CSS grid
 * auto-placement, so this only produces the column count and cell size. */

export type OverflowMode = "clip" | "shrink-to-fit";

export type ReflowInput = {
  containerWidth: number;
  containerHeight: number;
  /** Hard floor under ``clip`` (the visible set is trimmed to meet it); unused under ``shrink-to-fit``. */
  minCell: number;
  /** Stops two widgets on a 4K panel from becoming two enormous buttons. */
  maxCell: number;
  gap: number;
  /** Counts spans: the sum of ``w*h`` over flow widgets. */
  totalUnits: number;
  mode: OverflowMode;
};

export type ReflowResult = {
  cols: number;
  rows: number;
  cellPx: number;
  visibleUnits: number;
  hiddenUnits: number;
};

/** Keeps a pathological viewport from driving cells to zero or negative size. */
export const HARD_FLOOR = 16;

/** Whole ``cols * rows`` deliberately, so ``clip`` shows complete cells rather than slicing a row at the fold. */
export function capacityUnits(
  containerWidth: number,
  containerHeight: number,
  minCell: number,
  gap: number,
): number {
  const pitch = minCell + gap;
  if (pitch <= 0) return 0;
  const cols = Math.floor((containerWidth + gap) / pitch);
  const rows = Math.floor((containerHeight + gap) / pitch);
  return Math.max(0, cols) * Math.max(0, rows);
}

/** 10 units at 3 columns -> ``[3, 3, 3, 1]``. The grid gets this from CSS
 * auto-placement; this is for surfaces that draw their own rectangles (the help page). */
export function fillRows(visibleUnits: number, cols: number): number[] {
  const units = Math.max(0, Math.floor(visibleUnits));
  const perRow = Math.max(1, Math.floor(cols));
  const rows: number[] = [];
  for (let left = units; left > 0; left -= perRow) rows.push(Math.min(perRow, left));
  return rows;
}

type Shape = { cols: number; rows: number; cell: number };

/** Picks the row count that makes cells largest.
 *
 * The dominance prune is load-bearing, not an optimisation: skipping the ``R``
 * whose columns would already hold every unit in ``R - 1`` rows keeps the
 * candidate set closed under ``(rows, cols) -> (cols, rows)``, so portrait and
 * landscape resolve consistently, and fill-wrapping yields exactly ``R`` rows. */
function bestShape(
  units: number,
  width: number,
  height: number,
  gap: number,
  maxCell: number,
): Shape | null {
  if (units <= 0 || width <= 0 || height <= 0) return null;
  const aspect = width / height;
  // Only breaks ties, which happen once ``maxCell`` clamps several candidates to the same size.
  const shapeErr = (cols: number, rows: number) =>
    Math.abs(Math.log(cols / rows / aspect));

  let best: Shape | null = null;
  let bestErr = Infinity;
  for (let rows = 1; rows <= units; rows++) {
    const cols = Math.ceil(units / rows);
    if ((rows - 1) * cols >= units) continue; // dominated by `rows - 1`
    const byWidth = (width - (cols - 1) * gap) / cols;
    const byHeight = (height - (rows - 1) * gap) / rows;
    const cell = Math.min(byWidth, byHeight);
    if (cell <= 0) continue;
    const err = shapeErr(cols, rows);
    if (
      best === null ||
      Math.min(cell, maxCell) - Math.min(best.cell, maxCell) > 1e-9 ||
      (Math.abs(Math.min(cell, maxCell) - Math.min(best.cell, maxCell)) <= 1e-9 && err < bestErr)
    ) {
      best = { cols, rows, cell };
      bestErr = err;
    }
  }
  return best;
}

export function computeReflow(input: ReflowInput): ReflowResult {
  const { containerWidth, containerHeight, minCell, maxCell, gap, totalUnits, mode } = input;
  const units = Math.max(0, totalUnits);
  // Unmeasured (first paint, or no ResizeObserver): trimming to nothing would
  // blank the surface for a frame, or forever without a ResizeObserver.
  if (units === 0 || containerWidth <= 0 || containerHeight <= 0) {
    return { cols: 1, rows: units, cellPx: 0, visibleUnits: units, hiddenUnits: 0 };
  }

  // ``clip`` always shows at least one widget so a hostile viewport can't blank the surface.
  const visibleUnits =
    mode === "shrink-to-fit"
      ? units
      : Math.min(units, Math.max(1, capacityUnits(containerWidth, containerHeight, minCell, gap)));

  const shape = bestShape(visibleUnits, containerWidth, containerHeight, gap, maxCell);
  if (shape === null) return { cols: 1, rows: units, cellPx: 0, visibleUnits: units, hiddenUnits: 0 };

  return {
    cols: shape.cols,
    rows: shape.rows,
    cellPx: Math.max(HARD_FLOOR, Math.min(shape.cell, maxCell)),
    visibleUnits,
    hiddenUnits: units - visibleUnits,
  };
}
