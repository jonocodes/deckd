import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, Plus, Save, X } from "lucide-react";
import type { FocusedAppInfo, ServerDeck, Widget, Icon } from "./protocol";
import { EDITOR_VIEW_ID, ROUTES, routePath } from "./protocol";
import type { OverflowMode } from "./reflow";
import { EditorCanvas } from "./EditorCanvas";
import { EditorPalette } from "./EditorPalette";
import type { PaletteKind } from "./EditorPalette";
import { PropertiesPanel } from "./PropertiesPanel";
import { getAuthHeaders } from "./http-auth";
import { siteOptions } from "./siteTitle";
import { DECK_TEMPLATES } from "./deckTemplates";
import { fetchKeyNames, resolveBaseUrl, tryAction } from "./daemonApi";
import type { KeyNames } from "./daemonApi";
import type { SiteOption } from "./siteTitle";

type StartFrom = "empty" | `template:${string}` | `copy:${string}`;

/** The daemon's uniqueness validator backstops hand-edited duplicates at save time. */
function mintWidgetId(kind: PaletteKind, existing: Widget[]): string {
  const ids = new Set(existing.map((w) => w.id));
  let n = 1;
  while (ids.has(`${kind}-${n}`)) n += 1;
  return `${kind}-${n}`;
}

type DeckEntry = {
  id: string;
  match: string[];
  display_name?: string | null;
  theme?: string | null;
  icon?: Icon | null;
  jogstrip?: boolean;
  widgets: Widget[];
  overflow?: string | null;
};

type DeckListResponse = {
  ok: boolean;
  decks: DeckEntry[];
};

interface EditorProps {
  deck: ServerDeck | null;
  send: (msg: { type: "select_view"; view: string } | { type: "clear_view" }) => void;
  onExit: () => void;
  /** Replaces the GET /decks fetch (demo mode). */
  mockDecks?: DeckEntry[];
}

type CreationFormKind = "detect" | "browser" | "manual";

interface CreationFormState {
  kind: CreationFormKind;
  match: string;
  displayName: string;
  siteOptions?: SiteOption[];
  label: string;
}

const NEW_DECK_SENTINEL = "__new__";

function cleanMatch(match: string[]): string[] {
  return match.map((m) => m.trim()).filter(Boolean);
}

function displayNameFromMatch(match: string): string {
  if (match.startsWith("title:")) {
    const pattern = match.slice("title:".length);
    return pattern.replace(/^\*|\*$/g, "").trim() || match;
  }
  return match;
}

function buildCreationForm(
  focusedApp: FocusedAppInfo | null | undefined,
): CreationFormState | null {
  if (!focusedApp) return null;
  const identity = focusedApp.wm_class || focusedApp.app_id;
  if (!identity) return null;

  if (focusedApp.is_browser) {
    const browserName = identity;
    const browserDisplay = displayNameFromMatch(browserName);
    return {
      kind: "browser",
      match: browserName,
      displayName: browserDisplay,
      label: `No deck for ${browserDisplay} yet — create one?`,
      siteOptions: siteOptions(focusedApp.title ?? ""),
    };
  }

  return {
    kind: "detect",
    match: identity,
    displayName: identity,
    label: `No deck for ${identity} yet — create one?`,
  };
}

export function Editor({ deck: activeDeck, send, onExit, mockDecks }: EditorProps) {
  const activeId = activeDeck && activeDeck.app !== EDITOR_VIEW_ID ? activeDeck.app : null;
  // In demo mode the active deck (e.g. "Firefox (demo)") may not be a mock
  // entry; don't leave the canvas on "No deck selected".
  const initialSelectedId = mockDecks
    ? (mockDecks.some((entry) => entry.id === activeId)
      ? activeId
      : (mockDecks.find((entry) => entry.id !== EDITOR_VIEW_ID)?.id ?? mockDecks[0]?.id ?? null))
    : activeId;
  const [decks, setDecks] = useState<DeckEntry[]>(mockDecks ?? []);
  const [selectedId, setSelectedId] = useState<string | null>(initialSelectedId ?? null);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [saveStatus, setSaveStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [saveError, setSaveError] = useState<string>("");

  const [editWidgets, setEditWidgets] = useState<Widget[]>([]);
  const [editOverflow, setEditOverflow] = useState<OverflowMode>("shrink-to-fit");
  const initialisedRef = useRef(false);
  const pickerSkipRef = useRef(false);
  const dirtyRef = useRef(false);

  const [editDisplayName, setEditDisplayName] = useState<string>("");
  const [editTheme, setEditTheme] = useState<string>("");
  const [editIcon, setEditIcon] = useState<Icon | null>(null);
  const [editJogstrip, setEditJogstrip] = useState<boolean>(true);
  // ``null`` = unedited, so save sends the deck's full pattern list.
  const [editMatch, setEditMatch] = useState<string[] | null>(null);

  // null selects the deck-level fields.
  const [selectedIndex, setSelectedIndex] = useState<number | null>(null);

  const [draft, setDraft] = useState<{ match: string[]; displayName: string }>({ match: [], displayName: "" });

  // Opening on the "default" deck (no real match) offers to create one. A lazy
  // initializer, so it's set before the widget-initialization effect fires.
  const [creationForm, setCreationForm] = useState<CreationFormState | null>(() => {
    if (!activeDeck) return null;
    if (activeDeck.app !== "default") return null;
    return buildCreationForm(activeDeck.focused_app ?? null);
  });
  const [creationMatchInput, setCreationMatchInput] = useState(() => creationForm?.match ?? "");
  const [creationDisplayNameInput, setCreationDisplayNameInput] = useState(() => creationForm?.displayName ?? "");
  const [creationStartFrom, setCreationStartFrom] = useState<StartFrom>("empty");

  const isNewDeck = selectedId === NEW_DECK_SENTINEL;

  useEffect(() => {
    if (initialisedRef.current) return;
    if (creationForm) return;
    if (!activeDeck || !activeDeck.widgets) return;
    if (activeDeck.app === EDITOR_VIEW_ID) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setEditWidgets(deepCloneWidgets(activeDeck.widgets));
    setEditOverflow((activeDeck.overflow as OverflowMode) ?? "shrink-to-fit");
    setEditDisplayName(activeDeck.display_name ?? "");
    setEditTheme(activeDeck.theme ?? "");
    setEditIcon(activeDeck.icon ?? null);
    setEditJogstrip(activeDeck.jogstrip_enabled ?? true);
    setEditMatch(null);
    initialisedRef.current = true;
    pickerSkipRef.current = true;
  }, [activeDeck, creationForm]);

  // Skips its first fire when the effect above already loaded the active deck.
  useEffect(() => {
    if (creationForm) return;
    if (!selectedId || isNewDeck) return;
    if (pickerSkipRef.current) {
      pickerSkipRef.current = false;
      return;
    }
    const picked = decks.find((entry) => entry.id === selectedId);
    if (!picked) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setEditWidgets(deepCloneWidgets(picked.widgets));
    setEditOverflow((picked.overflow as OverflowMode) ?? "shrink-to-fit");
    setEditDisplayName(picked.display_name ?? "");
    setEditTheme((picked as { theme?: string | null }).theme ?? "");
    setEditIcon((picked as { icon?: Icon | null }).icon ?? null);
    setEditJogstrip((picked as { jogstrip?: boolean }).jogstrip ?? true);
    setEditMatch(null);
    setSelectedIndex(null);
    setSaveStatus("idle");
    setSaveError("");
    dirtyRef.current = false;
  }, [selectedId, decks, isNewDeck, creationForm]);

  useEffect(() => {
    if (mockDecks) return;
    const base = resolveBaseUrl();
    let cancelled = false;
    fetch(`${base}${ROUTES.DECKS}`, { headers: getAuthHeaders() })
      .then((r) => r.json())
      .then((data: DeckListResponse) => {
        if (!cancelled && data.ok && Array.isArray(data.decks)) {
          setDecks(data.decks);
          if (!selectedId && data.decks.length > 0) {
            const firstReal = data.decks.find((entry) => entry.id !== EDITOR_VIEW_ID) ?? data.decks[0];
            setSelectedId(firstReal.id);
          }
        }
      })
      .catch((err) => {
        if (!cancelled) console.error("failed to fetch decks", err);
      });
    return () => { cancelled = true; };
    // selectedId excluded: auto-select only on the first fetch.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mockDecks]);

  // Key names for the action editor's completions and typo flags.
  // Skipped in demo mode (mock decks): there is no daemon to ask.
  const [keyNames, setKeyNames] = useState<KeyNames | null>(null);
  useEffect(() => {
    if (mockDecks) return;
    let cancelled = false;
    void fetchKeyNames().then((names) => { if (!cancelled) setKeyNames(names); });
    return () => { cancelled = true; };
  }, [mockDecks]);

  const selectedDeck = decks.find((entry) => entry.id === selectedId) ?? null;
  const startFromOptions = useMemo(() => [
    { value: "empty" as StartFrom, label: "Empty" },
    ...DECK_TEMPLATES.map((t) => ({ value: `template:${t.id}` as StartFrom, label: t.name })),
    ...decks
      .filter((d) => d.id !== EDITOR_VIEW_ID)
      .map((d) => ({ value: `copy:${d.id}` as StartFrom, label: `Copy of ${d.display_name?.trim() || d.id}` })),
  ], [decks]);
  const deckMatch = useMemo(
    () => isNewDeck
      ? draft.match
      : editMatch ?? selectedDeck?.match ?? (selectedId ? [selectedId] : []),
    [isNewDeck, draft.match, editMatch, selectedDeck, selectedId],
  );

  const handlePick = useCallback((id: string) => {
    setSelectedId(id);
    setPickerOpen(false);
    setSaveStatus("idle");
    setCreationForm(null);
  }, []);

  const handleSave = useCallback(async () => {
    if (isNewDeck) {
      if (!draft.match.length) return;
      setSaveStatus("saving");
      try {
        const base = resolveBaseUrl();
        const res = await fetch(`${base}${ROUTES.DECKS}`, {
          method: "POST",
          headers: { "Content-Type": "application/json", ...getAuthHeaders() },
          body: JSON.stringify({
            match: cleanMatch(draft.match),
            display_name: draft.displayName || undefined,
            theme: editTheme || undefined,
            icon: editIcon ?? undefined,
            jogstrip: editJogstrip,
            widgets: editWidgets.map(stripReadOnly),
            overflow: editOverflow,
          }),
        });
        if (res.ok) {
          const data = (await res.json()) as { ok: boolean; deck?: DeckEntry };
          if (data.ok && data.deck) {
            dirtyRef.current = false;
            setSaveStatus("saved");
            setDecks((prev) => {
              const { id, match, display_name, theme, icon, jogstrip, widgets, overflow } = data.deck!;
              const entry: DeckEntry = { id, match, display_name, theme, icon, jogstrip, widgets, overflow };
              return [...prev, entry];
            });
            setSelectedId(data.deck.id);
            setDraft({ match: [], displayName: "" });
            setTimeout(() => setSaveStatus("idle"), 2000);
          } else {
            setSaveStatus("error");
          }
        } else {
          const body = await res.json().catch(() => ({})) as { error?: string; details?: { loc: (string | number)[]; msg: string }[] };
          const msg = body.details?.length
            ? body.details.map((d) => `${d.loc.join(".")}: ${d.msg}`).join("; ")
            : body.error || `Status ${res.status}`;
          setSaveError(msg);
          setSaveStatus("error");
        }
      } catch (e) {
        setSaveError(String(e));
        setSaveStatus("error");
      }
      return;
    }

    if (!selectedId) return;
    setSaveStatus("saving");
    setSaveError("");
    try {
      const base = resolveBaseUrl();
      const body: Record<string, unknown> = {
        match: cleanMatch(deckMatch),
        widgets: editWidgets.map(stripReadOnly),
        overflow: editOverflow,
      };
      if (editDisplayName) body.display_name = editDisplayName;
      else body.display_name = null;
      if (editTheme) body.theme = editTheme;
      else body.theme = null;
      if (editIcon) body.icon = editIcon;
      else body.icon = null;
      body.jogstrip = editJogstrip;
      const res = await fetch(
        `${base}${routePath(ROUTES.DECK, { deck_id: selectedId })}`,
        {
          method: "PUT",
          headers: { "Content-Type": "application/json", ...getAuthHeaders() },
          body: JSON.stringify(body),
        },
      );
      if (res.ok) {
        dirtyRef.current = false;
        setSaveStatus("saved");
        setTimeout(() => setSaveStatus("idle"), 2000);
      } else {
        const errBody = await res.json().catch(() => ({})) as { error?: string; details?: { loc: (string | number)[]; msg: string }[] };
        const msg = errBody.details?.length
          ? errBody.details.map((d) => `${d.loc.join(".")}: ${d.msg}`).join("; ")
          : errBody.error || `Status ${res.status}`;
        setSaveError(msg);
        setSaveStatus("error");
      }
    } catch (e) {
      setSaveError(String(e));
      setSaveStatus("error");
    }
  }, [isNewDeck, selectedId, draft, editWidgets, editOverflow, editDisplayName, editTheme, editIcon, editJogstrip, deckMatch]);

  // Rename the deck's file (ADR-0016). Unsaved edits stay in the editor:
  // the selection effect is told to skip re-initialising from the list.
  const handleRename = useCallback(async (newId: string): Promise<string | null> => {
    if (!selectedId || isNewDeck) return "Save the deck first";
    try {
      const res = await fetch(`${resolveBaseUrl()}${routePath(ROUTES.DECK_RENAME, { deck_id: selectedId })}`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...getAuthHeaders() },
        body: JSON.stringify({ id: newId }),
      });
      const body = (await res.json().catch(() => ({}))) as { ok?: boolean; error?: string };
      if (!res.ok || !body.ok) return body.error || `Status ${res.status}`;
    } catch (e) {
      return String(e);
    }
    const oldId = selectedId;
    pickerSkipRef.current = true;
    setDecks((prev) => prev.map((d) => (d.id === oldId ? { ...d, id: newId } : d)));
    setSelectedId(newId);
    return null;
  }, [selectedId, isNewDeck]);

  const handleExit = useCallback(() => {
    if (isNewDeck) {
      if (!window.confirm("Abandon this new deck? Nothing is saved yet.")) {
        return;
      }
      send({ type: "clear_view" });
      onExit();
      return;
    }
    if (dirtyRef.current && !window.confirm("You have unsaved changes. Leave anyway?")) {
      return;
    }
    send({ type: "clear_view" });
    onExit();
  }, [send, onExit, isNewDeck]);

  const handleNewDeckClick = useCallback(() => {
    setPickerOpen(false);
    setCreationForm({
      kind: "manual",
      match: "",
      displayName: "",
      label: "New deck",
    });
    setCreationMatchInput("");
    setCreationDisplayNameInput("");
    setCreationStartFrom("empty");
  }, []);

  // Resets deck-level fields so the panel doesn't show the previously loaded deck's.
  const handleCreateConfirm = useCallback(() => {
    const match = creationMatchInput.trim();
    if (!match) return;
    const displayName = creationDisplayNameInput.trim() || match;
    setDraft({ match: [match], displayName });
    setSelectedId(NEW_DECK_SENTINEL);
    // Cloned so editing the new deck can't mutate the source deck or template.
    const copyOf = creationStartFrom.startsWith("copy:")
      ? decks.find((d) => d.id === creationStartFrom.slice("copy:".length))
      : undefined;
    const template = creationStartFrom.startsWith("template:")
      ? DECK_TEMPLATES.find((t) => t.id === creationStartFrom.slice("template:".length))
      : undefined;
    setEditWidgets(deepCloneWidgets(copyOf?.widgets ?? template?.widgets ?? []));
    setEditOverflow((copyOf?.overflow as OverflowMode) ?? "shrink-to-fit");
    setEditDisplayName(displayName);
    setEditTheme(copyOf?.theme ?? "");
    setEditIcon(copyOf?.icon ? structuredClone(copyOf.icon) : null);
    setEditJogstrip(copyOf?.jogstrip ?? true);
    setSelectedIndex(null);
    setCreationForm(null);
    setSaveStatus("idle");
    initialisedRef.current = true;
  }, [creationMatchInput, creationDisplayNameInput, creationStartFrom, decks]);

  const handleCreationCancel = useCallback(() => {
    setCreationForm(null);
  }, []);

  const handleReorder = useCallback((from: number, to: number) => {
    setEditWidgets((prev) => {
      const next = [...prev];
      const [moved] = next.splice(from, 1);
      next.splice(to, 0, moved);
      return next;
    });
    dirtyRef.current = true;
    setSaveStatus("idle");
  }, []);

  const handleOverflowChange = useCallback((mode: OverflowMode) => {
    dirtyRef.current = true;
    setEditOverflow(mode);
    setSaveStatus("idle");
  }, []);

  const handleDeckFieldChange = useCallback((field: string, value: unknown) => {
    dirtyRef.current = true;
    setSaveStatus("idle");
    switch (field) {
      case "display_name":
        setEditDisplayName(String(value ?? ""));
        break;
      case "theme":
        setEditTheme(String(value ?? ""));
        break;
      case "icon":
        setEditIcon(value as Icon | null);
        break;
      case "jogstrip":
        setEditJogstrip(Boolean(value));
        break;
      case "overflow":
        setEditOverflow(value as OverflowMode);
        break;
      case "match":
        if (isNewDeck) setDraft((d) => ({ ...d, match: value as string[] }));
        else setEditMatch(value as string[]);
        break;
    }
  }, [isNewDeck]);

  const handleSelectWidget = useCallback((index: number | null) => {
    setSelectedIndex(index);
  }, []);

  const handleWidgetChange = useCallback((index: number, widget: Widget) => {
    dirtyRef.current = true;
    setEditWidgets((prev) => {
      const next = [...prev];
      next[index] = widget;
      return next;
    });
    setSaveStatus("idle");
  }, []);

  const handleDeleteWidget = useCallback((index: number) => {
    dirtyRef.current = true;
    setEditWidgets((prev) => prev.filter((_, i) => i !== index));
    setSelectedIndex(null);
    setSaveStatus("idle");
  }, []);

  // New widgets are bare; the daemon's validators backstop saving a meter
  // without a ``source`` or stats without ``metrics``.
  const handleAddWidget = useCallback((kind: PaletteKind) => {
    dirtyRef.current = true;
    setSaveStatus("idle");
    setEditWidgets([...editWidgets, { id: mintWidgetId(kind, editWidgets), kind }]);
    setSelectedIndex(editWidgets.length);
  }, [editWidgets]);

  const widgetCount = editWidgets.length;

  const pickerLabel = useMemo(() => {
    if (isNewDeck) {
      return draft.displayName || draft.match[0] || "New deck";
    }
    if (selectedDeck) {
      return selectedDeck.display_name?.trim() || selectedDeck.id;
    }
    return "Select deck";
  }, [isNewDeck, selectedDeck, draft]);

  const canvasMeta = useMemo(() => {
    if (isNewDeck) {
      return {
        app: draft.displayName || draft.match[0] || "New deck",
        match: `match: ${draft.match.join(", ") || "(none)"}`,
      };
    }
    if (selectedDeck) {
      return {
        app: selectedDeck.display_name?.trim() || selectedDeck.id,
        match: `match: ${deckMatch.join(", ")}`,
      };
    }
    return null;
  }, [isNewDeck, selectedDeck, draft, deckMatch]);

  const canSave = isNewDeck ? draft.match.length > 0 : !!selectedId;

  return (
    <div className="editor" role="region" aria-label="deck editor">
      <header className="editor-header">
        <div className="editor-header-left">
          <button
            className="editor-exit-btn"
            aria-label="close editor"
            onClick={handleExit}
          >
            <X size={18} />
          </button>
          <h2 className="editor-title">
            {isNewDeck ? "New deck" : "Edit deck"}
          </h2>
        </div>
        <div className="editor-header-right">
          <div className="editor-picker">
            <button
              className="editor-picker-trigger"
              aria-label="select deck to edit"
              aria-haspopup="listbox"
              aria-expanded={pickerOpen}
              onClick={() => setPickerOpen((v) => !v)}
            >
              <span className="editor-picker-label">{pickerLabel}</span>
              <ChevronDown size={14} />
            </button>
            {pickerOpen && (
              <ul className="editor-picker-list" role="listbox">
                {decks.map((entry) => (
                  <li
                    key={entry.id}
                    role="option"
                    aria-selected={entry.id === selectedId}
                    className={`editor-picker-option${entry.id === selectedId ? " editor-picker-option-active" : ""}${entry.id === EDITOR_VIEW_ID ? " editor-picker-option-view" : ""}`}
                    onClick={() => handlePick(entry.id)}
                  >
                    <span>{entry.display_name?.trim() || entry.id}</span>
                    {entry.id === EDITOR_VIEW_ID ? (
                      <span className="editor-picker-tag">chrome view</span>
                    ) : null}
                    {entry.id === selectedId ? <Check size={14} /> : null}
                  </li>
                ))}
                <li className="editor-picker-separator" role="separator" />
                <li
                  role="option"
                  className="editor-picker-option editor-picker-option-new"
                  onClick={handleNewDeckClick}
                >
                  <Plus size={14} />
                  <span>New deck</span>
                </li>
              </ul>
            )}
          </div>
        </div>
        <div className="editor-save-group">
          <button
            className="editor-save-btn"
            aria-label="save deck"
            disabled={saveStatus === "saving" || !canSave}
            onClick={handleSave}
          >
            <Save size={16} />
            <span>
              {saveStatus === "saving"
                ? "Saving…"
                : saveStatus === "saved"
                  ? "Saved"
                  : saveStatus === "error"
                    ? "Error"
                    : "Save"}
            </span>
          </button>
          {saveError && (
            <p className="editor-save-error">{saveError}</p>
          )}
        </div>
      </header>
      <div className="editor-panes">
        <aside className="editor-pane editor-palette" role="complementary" aria-label="widget palette">
          <h3 className="editor-pane-title">Palette</h3>
          <EditorPalette
            onAdd={handleAddWidget}
            disabled={!!creationForm || (!selectedDeck && !isNewDeck)}
          />
        </aside>
        <section className="editor-pane editor-canvas" aria-label="live grid canvas">
          {creationForm ? (
            <CreationFormView
              form={creationForm}
              matchInput={creationMatchInput}
              displayNameInput={creationDisplayNameInput}
              onMatchChange={setCreationMatchInput}
              onDisplayNameChange={setCreationDisplayNameInput}
              startFrom={creationStartFrom}
              startFromOptions={startFromOptions}
              onStartFromChange={setCreationStartFrom}
              onConfirm={handleCreateConfirm}
              onCancel={handleCreationCancel}
            />
          ) : selectedDeck || isNewDeck ? (
            <>
              {canvasMeta && (
                <div className="editor-canvas-meta">
                  <span className="editor-canvas-app">{canvasMeta.app}</span>
                  <span className="editor-canvas-match">{canvasMeta.match}</span>
                  <span className="editor-canvas-widget-count">
                    {widgetCount} widget{widgetCount !== 1 ? "s" : ""}
                  </span>
                </div>
              )}
              <EditorCanvas
                widgets={editWidgets}
                overflow={editOverflow}
                selectedIndex={selectedIndex}
                onReorder={handleReorder}
                onWidgetChange={handleWidgetChange}
                onOverflowChange={handleOverflowChange}
                onSelectWidget={handleSelectWidget}
              />
            </>
          ) : (
            <p className="editor-pane-placeholder">No deck selected</p>
          )}
        </section>
        <aside className="editor-pane editor-properties" role="complementary" aria-label="properties panel">
          <PropertiesPanel
            widget={selectedIndex != null ? editWidgets[selectedIndex] ?? null : null}
            deckFields={{
              display_name: editDisplayName || null,
              theme: editTheme || null,
              icon: editIcon,
              jogstrip: editJogstrip,
              overflow: editOverflow,
              // Hidden while creating: the deck behind the form isn't the one being made.
              match: creationForm ? undefined : deckMatch,
            }}
            onWidgetChange={(w) => {
              if (selectedIndex != null) handleWidgetChange(selectedIndex, w);
            }}
            onDeckFieldChange={handleDeckFieldChange}
            deckId={!isNewDeck && !creationForm ? selectedId : null}
            onRename={handleRename}
            keyNames={keyNames}
            onTry={mockDecks ? undefined : tryAction}
            onDeleteWidget={
              selectedIndex != null
                ? () => handleDeleteWidget(selectedIndex)
                : undefined
            }
          />
        </aside>
      </div>
    </div>
  );
}

function CreationFormView({
  form,
  matchInput,
  displayNameInput,
  onMatchChange,
  onDisplayNameChange,
  startFrom,
  startFromOptions,
  onStartFromChange,
  onConfirm,
  onCancel,
}: {
  form: CreationFormState;
  matchInput: string;
  displayNameInput: string;
  onMatchChange: (v: string) => void;
  onDisplayNameChange: (v: string) => void;
  startFrom: StartFrom;
  startFromOptions: { value: StartFrom; label: string }[];
  onStartFromChange: (v: StartFrom) => void;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const canConfirm = matchInput.trim().length > 0;

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Enter" && canConfirm) {
      e.preventDefault();
      onConfirm();
    }
    if (e.key === "Escape") {
      onCancel();
    }
  };

  return (
    <div className="editor-creation-form" onKeyDown={handleKeyDown}>
      <p className="editor-creation-prompt">{form.label}</p>
      <label className="editor-creation-field">
        <span className="editor-creation-field-label">Match token</span>
        <input
          className="editor-creation-input"
          type="text"
          value={matchInput}
          onChange={(e) => onMatchChange(e.target.value)}
          placeholder="e.g. firefox or title:*YouTube*"
          autoFocus
        />
      </label>
      <label className="editor-creation-field">
        <span className="editor-creation-field-label">Display name</span>
        <input
          className="editor-creation-input"
          type="text"
          value={displayNameInput}
          onChange={(e) => onDisplayNameChange(e.target.value)}
          placeholder="(optional, derived from match)"
        />
      </label>
      {form.kind === "browser" && !!form.siteOptions?.length && (
        <div className="editor-creation-alt">
          <span className="editor-creation-alt-label">or a deck for this site</span>
          {form.siteOptions.map((option) => (
            <button
              key={option.match}
              type="button"
              className="editor-creation-alt-btn"
              onClick={() => {
                onMatchChange(option.match);
                onDisplayNameChange(option.displayName);
              }}
            >
              Deck for {option.displayName}
              <code className="editor-creation-alt-code">{option.match}</code>
            </button>
          ))}
        </div>
      )}
      <label className="editor-creation-field">
        <span className="editor-creation-field-label">Start from</span>
        <select
          className="editor-creation-input"
          value={startFrom}
          onChange={(e) => onStartFromChange(e.target.value as StartFrom)}
        >
          {startFromOptions.map((o) => (
            <option key={o.value} value={o.value}>{o.label}</option>
          ))}
        </select>
      </label>
      <div className="editor-creation-actions">
        <button
          className="editor-creation-btn editor-creation-btn-primary"
          onClick={onConfirm}
          disabled={!canConfirm}
        >
          Create deck
        </button>
        <button
          className="editor-creation-btn editor-creation-btn-cancel"
          onClick={onCancel}
        >
          Cancel
        </button>
      </div>
    </div>
  );
}

/** GET-only diagnostics fields; the daemon's Widget model forbids extras. */
function stripReadOnly(widget: Widget): Record<string, unknown> {
  const { has_action: _has_action, kind_specific: _kind_specific, ...rest } = widget as Widget & { has_action?: boolean; kind_specific?: Record<string, unknown> };
  return rest as Record<string, unknown>;
}

function deepCloneWidgets(widgets: Widget[]): Widget[] {
  try {
    return structuredClone(widgets);
  } catch {
    return widgets.map((w) => ({ ...w }));
  }
}
