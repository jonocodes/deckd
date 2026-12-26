import { useLayoutEffect, useRef, useState } from "react";
import type { CSSProperties } from "react";
import type { Widget, WidgetFace } from "./protocol";
import { Icon } from "./Icon";
import { JogStrip } from "./JogStrip";
import { MeterCell } from "./MeterCell";
import { StatsCell } from "./StatsCell";
import { MediaCell } from "./MediaCell";
import type { MediaReading } from "./media-store";
import type { MeterReading } from "./meter-store";
import { computeReflow } from "./reflow";
import type { OverflowMode } from "./reflow";
import { MAX_CELL_DEFAULT, MIN_CELL_DEFAULT } from "./settings-store";
import { onActivate } from "./a11y";
import { keyHint } from "./key-hint";
import type { HostPlatform } from "./key-hint";
import { applyFace, hasControl } from "./widget-state";

/** Must match ``.grid { gap }`` in ``styles/grid.css``. */
const GRID_GAP = 8;

type Props = {
  widgets: Widget[];
  onPress: (id: string) => void;
  onJog: (id: string, delta: number) => void;
  onJogEnd: (id: string, velocity: number) => void;
  scrollScale: number;
  scrollInvert: boolean;
  overflow?: OverflowMode;
  minCell?: number;
  maxCell?: number;
  meterReadings?: Record<string, MeterReading>;
  mediaStates?: Record<string, MediaReading>;
  onMediaCommand?: (id: string, command: "volume" | "seek" | "rate", value: number) => void;
  labelScale?: number;
  showKeyHints?: boolean;
  /** The daemon's OS, so key hints name modifiers the way its keyboard does. */
  hostPlatform?: HostPlatform;
  widgetFaces?: Record<string, WidgetFace>;
};

/** ``full`` collapses to one cell here; it is placed separately. */
function spanOf(w: Widget): [number, number] {
  if (w.size == null || w.size === "full") return [1, 1];
  const [cw, ch] = w.size;
  return [Math.max(1, cw), Math.max(1, ch)];
}

function useMeasuredSize(): [React.RefObject<HTMLDivElement | null>, { width: number; height: number }] {
  const ref = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const update = () => setSize({ width: el.clientWidth, height: el.clientHeight });
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, size];
}

export function ButtonGrid({
  widgets,
  onPress,
  onJog,
  onJogEnd,
  scrollScale,
  scrollInvert,
  overflow = "clip",
  minCell = MIN_CELL_DEFAULT,
  maxCell = MAX_CELL_DEFAULT,
  meterReadings,
  labelScale,
  mediaStates,
  onMediaCommand,
  showKeyHints,
  hostPlatform = "linux",
  widgetFaces,
}: Props) {
  const [gridRef, size] = useMeasuredSize();

  const unitsOf = (w: Widget) => {
    if (w.size === "full") return 0;
    const [cw, ch] = spanOf(w);
    return cw * ch;
  };
  const totalUnits = widgets.reduce((sum, w) => sum + unitsOf(w), 0);

  const { cols, rows, cellPx, visibleUnits } = computeReflow({
    containerWidth: size.width,
    containerHeight: size.height,
    minCell,
    maxCell,
    gap: GRID_GAP,
    totalUnits,
    mode: overflow,
  });

  // ``clip`` trims rather than letting CSS crop, so no row is sliced at the
  // fold. A widget that doesn't fit is dropped while later ones that still
  // fit are kept; ``full`` widgets cost no units and always survive.
  const shown =
    visibleUnits >= totalUnits
      ? widgets
      : (() => {
          let used = 0;
          return widgets.filter((w) => {
            const units = unitsOf(w);
            if (used + units > visibleUnits) return false;
            used += units;
            return true;
          });
        })();

  // Fixed square tracks: CSS auto-placement does the fill-and-wrap, and
  // ``justify-content: center`` centres the block while short rows wash left.
  const gridStyle: CSSProperties = {
    gridTemplateColumns: `repeat(${cols}, ${cellPx}px)`,
    gridAutoRows: `${cellPx}px`,
    // Only when it genuinely fits: a spanned widget can wrap into more rows
    // than predicted, and centring an overflowing grid would crop its top.
    alignContent:
      rows * cellPx + Math.max(0, rows - 1) * GRID_GAP <= size.height ? "center" : "start",
  };

  return (
    <div ref={gridRef} className="grid" style={gridStyle}>
      {shown.map((declared) => {
        let w = declared;
        const full = w.size === "full";
        const [cw, ch] = spanOf(w);
        // Cap the span so a too-wide widget doesn't force horizontal overflow.
        const style: CSSProperties = full
          ? { gridColumn: "1 / -1" }
          : { gridColumn: `span ${Math.min(cw, cols)}`, gridRow: `span ${ch}` };

        if (w.kind === "blank") {
          return <div key={w.id} className="cell cell-empty" style={style} aria-hidden="true" />;
        }
        if (w.kind === "jogstrip") {
          return (
            <JogStrip
              key={w.id}
              widget={w}
              style={style}
              scale={scrollScale}
              invert={scrollInvert}
              onJog={onJog}
              onJogEnd={onJogEnd}
            />
          );
        }
        if (w.kind === "meter") {
          return (
            <MeterCell
              key={w.id}
              widget={w}
              reading={(w.source ? meterReadings?.[w.source] : null) ?? null}
              style={style}
              labelScale={labelScale ?? 1}
            />
          );
        }
        if (w.kind === "media") {
          return (
            <MediaCell
              key={w.id}
              widget={w}
              state={mediaStates?.[w.id] ?? null}
              style={style}
              onPress={onPress}
              onCommand={onMediaCommand ?? (() => undefined)}
            />
          );
        }
        if (w.kind === "stats") {
          return (
            <StatsCell
              key={w.id}
              widget={w}
              readings={meterReadings ?? {}}
              style={style}
              labelScale={labelScale ?? 1}
            />
          );
        }
        const faceState = widgetFaces?.[w.id];
        const mirrors = hasControl(w);
        const isActive = mirrors && faceState?.active === true;
        w = applyFace(w, faceState);
        const buttonStyle: CSSProperties = w.color ? { ...style, backgroundColor: w.color } : style;
        const hint = showKeyHints ? keyHint(w, hostPlatform) : null;
        const isDangerous = w.confirm === true;
        const isIconOnly = !!w.icon && !w.label;
        const cellClassName = [
          "cell cell-button",
          isDangerous ? "cell-danger" : null,
          isIconOnly ? "cell-icon-only" : null,
          isActive ? "cell-active" : null,
        ].filter(Boolean).join(" ");
        return (
          <button
            key={w.id}
            className={cellClassName}
            style={buttonStyle}
            aria-label={w.label ?? w.id}
            data-confirm-dangerous={isDangerous ? "true" : undefined}
            aria-pressed={mirrors ? isActive : undefined}
            onPointerDown={() => onPress(w.id)}
            onKeyDown={onActivate(() => onPress(w.id))}
          >
            {isDangerous ? (
              <span className="cell-danger-badge" aria-hidden="true">
                <Icon icon={{ source: "lucide", name: "alert-triangle" }} />
              </span>
            ) : null}
            {w.icon ? <Icon icon={w.icon} className="icon" /> : null}
            {/* The id is a last resort, so a widget with neither label nor icon isn't blank. */}
            {w.label ? (
              <span className="label">{w.label}</span>
            ) : !w.icon ? (
              <span className="label">{w.id}</span>
            ) : null}
            {hint ? <span className="key-hint">{hint}</span> : null}
          </button>
        );
      })}
    </div>
  );
}
