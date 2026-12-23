import type { CSSProperties } from "react";
import type { Widget } from "./protocol";
import type { MeterReading } from "./meter-store";

type Props = {
  widget: Widget;
  readings: Record<string, MeterReading>;
  style?: CSSProperties;
  labelScale?: number;
};

export function StatsCell({ widget, readings, style, labelScale = 1 }: Props) {
  const metrics = widget.metrics ?? [];

  return (
    <div className="cell cell-stats" style={style}>
      {widget.label ? (
        <span
          className="stats-title label"
          style={{ fontSize: `calc(11px * ${labelScale})` }}
        >
          {widget.label}
        </span>
      ) : null}
      <div className="stats-rows">
        {metrics.map((m) => {
          const reading = readings[m.source] ?? null;
          const stale = !reading || reading.stale;
          const value = reading ? formatValue(reading.value) : "—";
          const unit = reading?.unit ?? "";
          return (
            <div className="stats-row" key={m.source}>
              <span className="stats-row-label">
                {m.label ?? deriveLabel(m.source)}
              </span>
              <span
                className="stats-row-value"
                style={{ color: stale ? "rgba(230, 233, 239, 0.6)" : "#e6e9ef" }}
              >
                {value}
                {unit ? <span className="stats-row-unit">{unit}</span> : null}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

/** Mirrors MeterCell's format so the same value reads the same in both. */
function formatValue(v: number): string {
  if (!Number.isFinite(v)) return "—";
  if (Math.abs(v) >= 10) return Math.round(v).toString();
  return v.toFixed(1);
}

/** ``cpu_percent`` → ``CPU``. */
function deriveLabel(source: string): string {
  const head = source.split("_")[0] || source;
  return head.toUpperCase();
}
