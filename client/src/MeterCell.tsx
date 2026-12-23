import { useMemo } from "react";
import type { CSSProperties } from "react";
import type { Widget } from "./protocol";
import { Icon } from "./Icon";
import type { MeterReading } from "./meter-store";

type Props = {
  widget: Widget;
  reading: MeterReading | null;
  style?: CSSProperties;
  labelScale?: number;
};

export function MeterCell({ widget, reading, style, labelScale = 1 }: Props) {
  const min = widget.min ?? 0;
  const max = widget.max ?? 100;
  // The daemon validates the range, but a malformed fixture mustn't NaN the fill.
  const range = max > min ? max - min : 1;
  const rawFraction = reading ? (reading.value - min) / range : 0;
  const fraction = Math.max(0, Math.min(1, rawFraction));

  const color = useMemo(() => interpolateMeterColor(fraction), [fraction]);

  const valueLabel = reading
    ? formatValue(reading.value)
    : "—";
  const unitLabel = reading?.unit ?? "";
  const stale = !reading || reading.stale;

  const numericStyle: CSSProperties = {
    color: stale ? "rgba(230, 233, 239, 0.6)" : "#e6e9ef",
  };

  return (
    <div
      className={`cell cell-meter${stale ? " cell-meter-stale" : ""}`}
      style={style}
    >
      {widget.icon ? (
        <Icon icon={widget.icon} className="icon" />
      ) : null}
      <div className="meter-readout">
        <span className="meter-value" style={numericStyle}>
          {valueLabel}
        </span>
        {unitLabel ? <span className="meter-unit">{unitLabel}</span> : null}
      </div>
      <div
        className="meter-bar"
        role="meter"
        aria-valuemin={min}
        aria-valuemax={max}
        aria-valuenow={reading ? reading.value : undefined}
        aria-label={widget.label ?? widget.id}
      >
        <div
          className="meter-bar-fill"
          style={{
            width: `${fraction * 100}%`,
            background: color,
          }}
        />
      </div>
      {widget.label ? (
        <span className="meter-label label" style={{ fontSize: `calc(11px * ${labelScale})` }}>
          {widget.label}
        </span>
      ) : null}
    </div>
  );
}

function formatValue(v: number): string {
  if (!Number.isFinite(v)) return "—";
  if (Math.abs(v) >= 10) return Math.round(v).toString();
  return v.toFixed(1);
}

/** Interpolated in HSL so the ends stay blue / red rather than washing out to grey or brown. */
function interpolateMeterColor(t: number): string {
  const clamped = Math.max(0, Math.min(1, t));
  // [hue, saturation, lightness]
  const stops: [number, number, number][] = [
    [210, 80, 55], // blue
    [140, 70, 50], // green
    [15, 85, 55], // red-orange
  ];
  if (clamped <= 0.5) {
    return mix(stops[0], stops[1], clamped / 0.5);
  }
  return mix(stops[1], stops[2], (clamped - 0.5) / 0.5);
}

function mix(
  a: [number, number, number],
  b: [number, number, number],
  t: number,
): string {
  const hue = a[0] + (b[0] - a[0]) * t;
  const sat = a[1] + (b[1] - a[1]) * t;
  const light = a[2] + (b[2] - a[2]) * t;
  return `hsl(${hue}, ${sat}%, ${light}%)`;
}
