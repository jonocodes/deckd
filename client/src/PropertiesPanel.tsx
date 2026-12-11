import { useCallback, useEffect, useState } from "react";
import { Search, Trash2 } from "lucide-react";
import type { Widget, Icon as IconRef } from "./protocol";
import { ActionEditor } from "./ActionEditor";
import type { ActionFields } from "./ActionEditor";
import { Icon as IconGlyph } from "./Icon";
import { IconPicker } from "./IconPicker";

interface DeckFields {
  display_name?: string | null;
  theme?: string | null;
  icon?: IconRef | null;
  jogstrip?: boolean;
  overflow?: "clip" | "shrink-to-fit";
  /** The deck's match patterns, all editable (ADR-0015). */
  match?: string[];
}

type Props = {
  widget: Widget | null;
  deckFields: DeckFields;
  onWidgetChange: (widget: Widget) => void;
  onDeckFieldChange: (field: string, value: unknown) => void;
  onDeleteWidget?: () => void;
  /** The saved deck's id (its file name); absent for an unsaved new deck. */
  deckId?: string | null;
  /** Renames the deck's file; resolves to an error message or ``null``. */
  onRename?: (newId: string) => Promise<string | null>;
};

function updateField<K extends keyof Widget>(
  widget: Widget,
  field: K,
  value: Widget[K],
): Widget {
  const next = { ...widget, [field]: value };
  if (value === null || value === undefined || value === "") {
    delete next[field];
  }
  return next;
}

function iconFromWidget(widget: Widget): IconRef | null | undefined {
  return widget.icon;
}

function iconFromDeck(lf: DeckFields): IconRef | null | undefined {
  return lf.icon;
}

export function PropertiesPanel({
  widget,
  deckFields,
  onWidgetChange,
  onDeckFieldChange,
  onDeleteWidget,
  deckId,
  onRename,
}: Props) {
  if (!widget) {
    return (
      <div className="prop-panel">
        <h3 className="editor-pane-title">Deck</h3>
        <label className="prop-field">
          <span className="prop-field-label">Display name</span>
          <input
            className="prop-field-input"
            type="text"
            value={deckFields.display_name ?? ""}
            onChange={(e) => onDeckFieldChange("display_name", e.target.value || null)}
            placeholder="(derived from match)"
          />
        </label>
        {deckId && onRename && deckId !== "default" && (
          <RenameField deckId={deckId} onRename={onRename} />
        )}
        {deckFields.match && (
          <MatchField
            match={deckFields.match}
            onChange={(match) => onDeckFieldChange("match", match)}
          />
        )}
        <label className="prop-field">
          <span className="prop-field-label">Theme</span>
          <input
            className="prop-field-input"
            type="text"
            value={deckFields.theme ?? ""}
            onChange={(e) => onDeckFieldChange("theme", e.target.value || null)}
            placeholder="e.g. #ff7139 or hsl(...)"
          />
        </label>
        <IconField
          icon={iconFromDeck(deckFields)}
          onChange={(icon) => onDeckFieldChange("icon", icon)}
        />
        <label className="prop-field prop-field-check">
          <input
            type="checkbox"
            checked={deckFields.jogstrip !== false}
            onChange={(e) => onDeckFieldChange("jogstrip", e.target.checked)}
          />
          <span className="prop-field-label">Jogstrip</span>
        </label>
        <label className="prop-field">
          <span className="prop-field-label">Overflow</span>
          <select
            className="prop-field-input"
            value={deckFields.overflow ?? "shrink-to-fit"}
            onChange={(e) => onDeckFieldChange("overflow", e.target.value)}
          >
            <option value="shrink-to-fit">Shrink to fit</option>
            <option value="clip">Clip</option>
          </select>
        </label>
      </div>
    );
  }

  const isUnsupported = widget.kind === "media" || widget.kind === "nowplaying";

  if (isUnsupported) {
    return (
      <div className="prop-panel">
        <h3 className="editor-pane-title">
          {widget.kind === "media" ? "Media" : "Media Browser"}
        </h3>
        <label className="prop-field">
          <span className="prop-field-label">ID</span>
          <input className="prop-field-input" type="text" value={widget.id} readOnly />
        </label>
        <label className="prop-field">
          <span className="prop-field-label">Kind</span>
          <input className="prop-field-input" type="text" value={widget.kind} readOnly />
        </label>
        <p className="prop-field-note">Reorder / delete only</p>
      </div>
    );
  }

  return (
    <div className="prop-panel">
      <h3 className="editor-pane-title">
        {widget.kind.charAt(0).toUpperCase() + widget.kind.slice(1)}
      </h3>

      <label className="prop-field">
        <span className="prop-field-label">ID</span>
        <input
          className="prop-field-input"
          type="text"
          value={widget.id}
          onChange={(e) => {
            const v = e.target.value;
            if (v) onWidgetChange(updateField(widget, "id", v));
          }}
          placeholder={widget.id}
        />
      </label>

      <label className="prop-field">
        <span className="prop-field-label">Kind</span>
        <input className="prop-field-input" type="text" value={widget.kind} readOnly />
      </label>

      {widget.kind !== "blank" && (
        <>
          <label className="prop-field">
            <span className="prop-field-label">Label</span>
            <input
              className="prop-field-input"
              type="text"
              value={widget.label ?? ""}
              onChange={(e) => onWidgetChange(updateField(widget, "label", e.target.value || null))}
              placeholder="(optional)"
            />
          </label>

          <IconField
            icon={iconFromWidget(widget)}
            onChange={(icon) => onWidgetChange(updateField(widget, "icon", icon))}
          />

          {/* ADR-0006: `color` is button-only — other kinds let their kind
              identity win and ignore it. We still surface the field on any
              kind that already carries one, or a hand-authored `color:` on a
              meter would be stuck: invisible to the panel, unclearable, yet
              still painted by the editor canvas. */}
          {(widget.kind === "button" || widget.color != null) && (
            <ColorField
              color={widget.color}
              onChange={(color) => onWidgetChange(updateField(widget, "color", color))}
            />
          )}
        </>
      )}

      {(widget.kind === "button" || widget.kind === "blank" || widget.kind === "meter" || widget.kind === "stats") && (
        <label className="prop-field">
          <span className="prop-field-label">Size</span>
          <div className="prop-field-size-row">
            <label className="prop-field-size-item">
              <input
                className="prop-field-input prop-field-input-num"
                type="number"
                min={1}
                max={4}
                value={sizeW(widget)}
                onChange={(e) => onWidgetChange(updateSize(widget, Math.max(1, Number(e.target.value) || 1), sizeH(widget)))}
              />
              <span className="prop-field-size-label">w</span>
            </label>
            <span className="prop-field-size-sep">x</span>
            <label className="prop-field-size-item">
              <input
                className="prop-field-input prop-field-input-num"
                type="number"
                min={1}
                max={4}
                value={sizeH(widget)}
                onChange={(e) => onWidgetChange(updateSize(widget, sizeW(widget), Math.max(1, Number(e.target.value) || 1)))}
              />
              <span className="prop-field-size-label">h</span>
            </label>
          </div>
        </label>
      )}

      {(widget.kind === "button" || widget.kind === "meter" || widget.kind === "stats") && (
        <ActionEditor
          action={widget.action as ActionFields | null | undefined}
          onChange={(action) => onWidgetChange(updateField(widget, "action", action))}
        />
      )}

      {widget.kind === "meter" && (
        <div className="prop-section">
          <div className="prop-section-header">
            <span className="prop-section-title">Meter</span>
          </div>
          <label className="prop-field">
            <span className="prop-field-label">Source</span>
            <input
              className="prop-field-input"
              type="text"
              value={widget.source ?? ""}
              onChange={(e) => onWidgetChange(updateField(widget, "source", e.target.value || null))}
              placeholder="e.g. cpu_percent"
            />
          </label>
          <label className="prop-field">
            <span className="prop-field-label">Min</span>
            <input
              className="prop-field-input"
              type="number"
              value={widget.min ?? ""}
              onChange={(e) => {
                const v = e.target.value;
                onWidgetChange(updateField(widget, "min", v === "" ? null : Number(v)));
              }}
              placeholder="0"
            />
          </label>
          <label className="prop-field">
            <span className="prop-field-label">Max</span>
            <input
              className="prop-field-input"
              type="number"
              value={widget.max ?? ""}
              onChange={(e) => {
                const v = e.target.value;
                onWidgetChange(updateField(widget, "max", v === "" ? null : Number(v)));
              }}
              placeholder="100"
            />
          </label>
        </div>
      )}

      {widget.kind === "stats" && (
        <MetricsEditor
          metrics={widget.metrics ?? []}
          onChange={(metrics) => onWidgetChange(updateField(widget, "metrics", metrics))}
        />
      )}

      {onDeleteWidget && widget.kind !== "blank" && (
        <div className="prop-section">
          <button
            type="button"
            className="prop-field-btn prop-field-btn-delete"
            onClick={onDeleteWidget}
          >
            <Trash2 size={14} />
            <span>Delete widget</span>
          </button>
        </div>
      )}
    </div>
  );
}

function sizeW(widget: Widget): number {
  if (widget.size == null || widget.size === "full") return 1;
  return widget.size[0];
}
function sizeH(widget: Widget): number {
  if (widget.size == null || widget.size === "full") return 1;
  return widget.size[1];
}
function updateSize(widget: Widget, w: number, h: number): Widget {
  return { ...widget, size: [w, h] };
}

function IconField({
  icon,
  onChange,
}: {
  icon: IconRef | null | undefined;
  onChange: (icon: IconRef | null) => void;
}) {
  const [pickerOpen, setPickerOpen] = useState(false);
  const handleClear = useCallback(() => onChange(null), [onChange]);

  return (
    <div className="prop-section">
      <div className="prop-section-header">
        <span className="prop-section-title">Icon</span>
        {icon && (
          <button
            type="button"
            className="prop-field-btn prop-field-btn-remove"
            aria-label="remove icon"
            onClick={handleClear}
          >
            <Trash2 size={14} />
          </button>
        )}
      </div>
      {icon ? (
        <div className="prop-field-icon-preview">
          <IconGlyph icon={icon} className="prop-field-icon-glyph" />
          <span className="prop-field-icon-name">
            {icon.source}/{icon.name}
          </span>
          <button
            type="button"
            className="prop-field-btn icon-picker-trigger"
            aria-label="change icon"
            onClick={() => setPickerOpen(true)}
          >
            <Search size={14} />
          </button>
        </div>
      ) : (
        <button
          type="button"
          className="prop-field-btn prop-field-btn-add icon-picker-trigger"
          onClick={() => setPickerOpen(true)}
        >
          <Search size={14} />
          <span>Browse icons…</span>
        </button>
      )}
      <IconPicker
        value={icon ?? null}
        onChange={onChange}
        open={pickerOpen}
        onClose={() => setPickerOpen(false)}
      />
    </div>
  );
}

/** Preset palette for the colour picker (#115). A small, opinionated set
 * designed for the deckd surface — the editor's accent, the project
 * identity colour, and a few warm/cool accents. Picking one is a single
 * tap; the text input remains the authoritative value. */
const COLOR_PRESETS = [
  "#1e3a8a",
  "#3fb950",
  "#ff7139",
  "#ff0000",
  "#58a6ff",
  "#a371f7",
  "#ffffff",
  "#000000",
] as const;

/** What the swatch shows when nothing is set. ``<input type="color">`` has no
 * "empty" state, so an unset widget has to display *something*; black is the
 * browser's own default and reads as "nothing chosen" next to an empty text
 * field. */
const UNSET_SWATCH = "#000000";

/** Render ``value`` as the 7-char lowercase hex literal ``<input type="color">``
 * requires, or "" when it can't be one losslessly.
 *
 * Representable: ``#RGB`` shorthand (expanded, ``#fff`` -> ``#ffffff``), plus
 * case and surrounding whitespace. Not representable: non-hex CSS
 * (``hsl(...)``, ``rebeccapurple``) and ``#RRGGBBAA``, whose alpha the swatch
 * has no channel for. Callers must not feed "" to the swatch — the DOM
 * coerces an unparseable value to black, so the picker would claim a
 * ``rebeccapurple`` widget is black. See {@link ColorField}. */
function toSwatchHex(value: string | null | undefined): string {
  if (!value) return "";
  const hex = /^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.exec(value.trim())?.[1];
  if (!hex) return "";
  const full =
    hex.length === 3
      ? hex
          .split("")
          .map((c) => c + c)
          .join("")
      : hex;
  return `#${full.toLowerCase()}`;
}

function ColorField({
  color,
  onChange,
}: {
  color: string | null | undefined;
  onChange: (color: string | null) => void;
}) {
  const handleColorChange = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      onChange(e.target.value || null);
    },
    [onChange],
  );

  const swatchHex = toSwatchHex(color);
  // A set colour the picker can't hold. Showing the native swatch here would
  // both misreport the colour (coerced to black) and put an accidental click
  // one confirm away from overwriting the authored CSS string, so we show the
  // real colour read-only and leave editing to the text input — the escape
  // hatch the schema's any-CSS-string contract needs (#115).
  const unrepresentable = !!color && swatchHex === "";

  return (
    <div className="prop-field">
      <span className="prop-field-label">Color</span>
      <div className="prop-field-color-row">
        {unrepresentable ? (
          <span
            className="prop-field-color-preview"
            role="img"
            aria-label={`current color ${color}`}
            title={`${color} — edit as text; the picker holds hex only`}
            style={{ background: color }}
          />
        ) : (
          <input
            className="prop-field-color-swatch"
            type="color"
            aria-label="color swatch"
            value={swatchHex || UNSET_SWATCH}
            onChange={handleColorChange}
          />
        )}
        <input
          className="prop-field-input prop-field-color-text"
          type="text"
          aria-label="color value"
          value={color ?? ""}
          onChange={handleColorChange}
          placeholder="e.g. #1e3a8a or rebeccapurple"
        />
      </div>
      <div className="prop-field-color-presets">
        {COLOR_PRESETS.map((preset) => (
          <button
            key={preset}
            type="button"
            className="prop-field-color-preset"
            style={{ background: preset }}
            aria-label={`use preset ${preset}`}
            title={preset}
            onClick={() => onChange(preset)}
          />
        ))}
      </div>
    </div>
  );
}

function MetricsEditor({
  metrics,
  onChange,
}: {
  metrics: { source: string; label?: string | null }[];
  onChange: (metrics: { source: string; label?: string | null }[]) => void;
}) {
  const handleMetricChange = useCallback(
    (index: number, field: "source" | "label", value: string) => {
      const next = [...metrics];
      next[index] = { ...next[index], [field]: value || null };
      onChange(next);
    },
    [metrics, onChange],
  );

  const handleAdd = useCallback(() => {
    onChange([...metrics, { source: "", label: null }]);
  }, [metrics, onChange]);

  const handleRemove = useCallback(
    (index: number) => {
      onChange(metrics.filter((_, i) => i !== index));
    },
    [metrics, onChange],
  );

  return (
    <div className="prop-section">
      <div className="prop-section-header">
        <span className="prop-section-title">Metrics</span>
        <button
          type="button"
          className="prop-field-btn prop-field-btn-add"
          onClick={handleAdd}
        >
          Add
        </button>
      </div>
      {metrics.map((m, i) => (
        <div key={i} className="prop-field-metric-row">
          <div className="prop-field-metric-fields">
            <input
              className="prop-field-input"
              type="text"
              value={m.source}
              onChange={(e) => handleMetricChange(i, "source", e.target.value)}
              placeholder="source"
            />
            <input
              className="prop-field-input"
              type="text"
              value={m.label ?? ""}
              onChange={(e) => handleMetricChange(i, "label", e.target.value)}
              placeholder="label"
            />
          </div>
          <button
            type="button"
            className="prop-field-btn prop-field-btn-remove"
            aria-label={`remove metric ${m.source || i}`}
            onClick={() => handleRemove(i)}
          >
            <Trash2 size={12} />
          </button>
        </div>
      ))}
      {metrics.length === 0 && (
        <p className="prop-field-note">No metrics yet.</p>
      )}
    </div>
  );
}

/** The deck's match patterns: which apps and sites show this deck. All of
 * them are editable: the deck's id is its file name, not its first pattern
 * (ADR-0015). Blank rows are dropped on save. */
function MatchField({
  match,
  onChange,
}: {
  match: string[];
  onChange: (match: string[]) => void;
}) {
  return (
    <div className="prop-section">
      <div className="prop-section-header">
        <span className="prop-section-title">Shows for</span>
        <button
          type="button"
          className="prop-field-btn prop-field-btn-add"
          aria-label="add pattern"
          onClick={() => onChange([...match, ""])}
        >
          Add
        </button>
      </div>
      {match.map((token, i) => (
        <div key={i} className="prop-field-match-row">
          <input
            className="prop-field-input"
            type="text"
            value={token}
            aria-label={`pattern ${i + 1}`}
            placeholder="e.g. title:*Apple TV*"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            onChange={(e) => onChange(match.map((t, j) => (j === i ? e.target.value : t)))}
          />
          <button
            type="button"
            className="prop-field-btn prop-field-btn-remove"
            aria-label={`remove pattern ${i + 1}`}
            onClick={() => onChange(match.filter((_, j) => j !== i))}
          >
            <Trash2 size={12} />
          </button>
        </div>
      ))}
      <p className="prop-field-note">
        {match.length === 0
          ? "No patterns: this deck only shows when picked by hand. "
          : ""}
        An app name (<code>firefox</code>) or a website&apos;s tab title
        (<code>title:*YouTube*</code>, where <code>*</code> matches anything).
      </p>
    </div>
  );
}

/** Same rule as the daemon's ``slugify_deck_id``: a deck's file name. */
function slugifyDeckId(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^a-z0-9._-]+/g, "-")
    .replace(/-{2,}/g, "-")
    .replace(/^-+|-+$/g, "");
}

/** The deck's id, which is its file name (ADR-0015), with a Rename button. */
function RenameField({
  deckId,
  onRename,
}: {
  deckId: string;
  onRename: (newId: string) => Promise<string | null>;
}) {
  const [value, setValue] = useState(deckId);
  const [status, setStatus] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  // eslint-disable-next-line react-hooks/set-state-in-effect
  useEffect(() => setValue(deckId), [deckId]);
  const clean = slugifyDeckId(value);
  const valid = value !== "" && clean === value;
  const canRename = valid && value !== deckId && !busy;
  const handleRename = async () => {
    setBusy(true);
    setStatus(null);
    const error = await onRename(value);
    setBusy(false);
    setStatus(error ? { ok: false, text: error } : { ok: true, text: "Renamed" });
  };
  return (
    <div className="prop-field">
      <span className="prop-field-label">File name</span>
      <div className="prop-field-match-row">
        <input
          className="prop-field-input"
          type="text"
          value={value}
          aria-label="deck file name"
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          onChange={(e) => {
            setValue(e.target.value);
            setStatus(null);
          }}
        />
        <span className="prop-field-size-label">.yaml</span>
        <button
          type="button"
          className="prop-field-btn"
          disabled={!canRename}
          onClick={handleRename}
        >
          Rename
        </button>
      </div>
      {!valid && (
        <p className="prop-field-note prop-field-warn">
          Not a valid file name{clean ? `; try "${clean}"` : ""}.
        </p>
      )}
      {status && (
        <p className={`prop-field-note ${status.ok ? "prop-field-ok" : "prop-field-warn"}`}>{status.text}</p>
      )}
    </div>
  );
}
