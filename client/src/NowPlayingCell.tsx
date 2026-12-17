import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChevronRight } from "lucide-react";
import type { MediaReading } from "./media-store";
import type { NowPlayingEmptyState, Widget } from "./protocol";
import { ArtSlot } from "./NowPlayingArt";
import { NowPlayingExpanded } from "./NowPlayingExpanded";
import { isViewOnly } from "./nowplaying-gating";
import { NowPlayingProgress } from "./NowPlayingProgress";
import {
  NowPlayingTransport,
  type NowPlayingCommand,
  type NowPlayingValueCommand,
} from "./NowPlayingTransport";

export {
  SEEK_STEP_SECONDS,
  type NowPlayingCommand,
  type NowPlayingValueCommand,
} from "./NowPlayingTransport";

type Props = {
  widget: Widget;
  /** Live ``media_state`` cache, keyed by id. The now-playing view filters
   * to ids starting with ``mpris.`` — every other id belongs to a different
   * widget (e.g. the VLC media card) and is not shown here. */
  states: Record<string, MediaReading>;
  onCommand: (id: string, command: NowPlayingCommand) => void;
  /** Value-bearing commands from the expanded player — the scrubber's
   * absolute ``seek`` (#228), the speed chips' ``rate`` (#230) and the
   * volume slider's ``volume`` (#229): ``media_command`` with a ``value``,
   * the same wire surface as the VLC widget. Optional so fixtures can omit
   * it. */
  onValueCommand?: (id: string, command: NowPlayingValueCommand, value: number) => void;
};

type Row = {
  id: string;
  reading: MediaReading;
};

/** ``history.state`` key holding the open expanded player's row id. */
const HISTORY_KEY = "nowPlayingPlayer";

function historyPlayer(): string | null {
  const state: unknown = window.history.state;
  if (state === null || typeof state !== "object") return null;
  const id = (state as Record<string, unknown>)[HISTORY_KEY];
  return typeof id === "string" ? id : null;
}

/** Which player fills the now-playing view, if any (issues #227).
 *
 * - **One player**: it is shown full-screen straight away, with no
 *   ``‹ Players`` (there is no list worth going back to).
 * - **Several**: the list, until a row is tapped. The tapped row's player is
 *   backed by a same-URL history entry so the browser / Android back gesture
 *   closes it before it leaves the now-playing view — the same "back goes up
 *   one level" the chrome views get from their own URL paths.
 *
 * The history entry:
 * - ``open`` sets the id; an effect pushes ``{nowPlayingPlayer: id}`` without
 *   changing the URL.
 * - ``close`` (``‹ Players``) pops that entry, so the back gesture never
 *   lands on a dead "player" entry afterwards.
 * - ``popstate`` while the view is up re-reads the entry: back closes the
 *   player, forward reopens it if that player still exists.
 * - A player that vanishes while open closes it (the daemon's
 *   ``available: false`` frame drops its row from the media store); if one
 *   player is left, that one is shown full-screen.
 *
 * Players coming and going under a full-screen player keep it on screen:
 * - The lone player gaining company is adopted as an opened player (its
 *   entry is pushed and ``‹ Players`` appears) rather than swapped for the
 *   list under the user's finger.
 * - An opened player left on its own drops its entry and its ``‹ Players``.
 *
 * Re-entering the view shows the list (or the lone player): the chrome
 * button pushes a fresh entry with no player, and landing on an old player
 * entry (back from settings, a reload) clears it on mount. Clearing it also
 * keeps a stale entry from sitting under a newly opened player, where the
 * next back would reopen the wrong one. */
function useShownPlayer(ids: readonly string[]) {
  const [openId, setOpenId] = useState<string | null>(null);
  const solo = ids.length === 1 ? ids[0] : null;

  // Adoption, done while rendering (not in an effect) so the list never
  // paints for a frame between the lone player and the adopted one.
  const [prevSolo, setPrevSolo] = useState(solo);
  if (solo !== prevSolo) {
    setPrevSolo(solo);
    if (openId === null && prevSolo !== null && ids.includes(prevSolo)) setOpenId(prevSolo);
  }

  useEffect(() => {
    if (historyPlayer() !== null) window.history.replaceState(null, "");
    const onPopState = () => setOpenId(historyPlayer());
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  // One place pushes the entry, for a tap and an adoption alike. ``popstate``
  // sets ``openId`` from the entry it landed on, so it never pushes again.
  useEffect(() => {
    if (openId !== null && historyPlayer() !== openId) {
      window.history.pushState({ [HISTORY_KEY]: openId }, "");
    }
  }, [openId]);

  const open = useCallback((id: string) => setOpenId(id), []);

  const close = useCallback(() => {
    setOpenId(null);
    if (historyPlayer() !== null) window.history.back();
  }, []);

  // A vanished player, or one left on its own, gives up its entry: popping
  // it (always the top one while ``openId`` is set — pushed above or re-read
  // by ``popstate``) clears ``openId`` via the popstate listener, so the same
  // id reappearing later doesn't spring the player back open, and a lone
  // player's back gesture leaves the view instead of doing nothing.
  const present = openId !== null && ids.includes(openId);
  useEffect(() => {
    if (openId === null || historyPlayer() !== openId) return;
    if (!present || openId === solo) window.history.back();
  }, [openId, present, solo]);

  const shownId = present ? openId : solo;
  return { shownId, canGoBack: shownId !== null && ids.length > 1, open, close };
}

export function NowPlayingCell({ widget, states, onCommand, onValueCommand }: Props) {
  const emptyState: NowPlayingEmptyState = widget.empty_state ?? "show";

  // Filter the parent store down to MPRIS rows. The store is keyed by
  // widget id, so a row whose id starts with ``mpris.`` belongs to
  // this widget; the VLC media widget's ids don't, so they're not
  // shown here. Rows are emitted in the daemon's ``row_ids`` order
  // (session bus ``ListNames`` reply — matching GNOME Shell, issue
  // #58). The store rebuilds its cache with object spread so insertion
  // order is preserved across updates.
  const rows = useMemo<Row[]>(() => {
    const result: Row[] = [];
    for (const [id, reading] of Object.entries(states)) {
      if (!id.startsWith("mpris.")) continue;
      result.push({ id, reading });
    }
    return result;
  }, [states]);
  const ids = useMemo(() => rows.map((r) => r.id), [rows]);
  const { shownId, canGoBack, open, close } = useShownPlayer(ids);

  // Coming back from the expanded player: return focus to the row that
  // opened it, so keyboard / switch users keep their place in the list.
  const listRef = useRef<HTMLUListElement>(null);
  const returnFocusTo = useRef<string | null>(null);
  useEffect(() => {
    if (shownId !== null) {
      returnFocusTo.current = shownId;
      return;
    }
    const id = returnFocusTo.current;
    returnFocusTo.current = null;
    if (id === null) return;
    const li = Array.from(listRef.current?.querySelectorAll<HTMLElement>("li[data-row-id]") ?? []).find(
      (el) => el.dataset.rowId === id,
    );
    li?.querySelector<HTMLElement>(".nowplaying-open")?.focus({ preventScroll: true });
  }, [shownId]);

  const shownRow = shownId !== null ? rows.find((r) => r.id === shownId) : undefined;
  if (shownRow) {
    return (
      <NowPlayingExpanded
        // A different player is a fresh view (focus, scrubber drag); the
        // same one gaining or losing ``‹ Players`` is not.
        key={shownRow.id}
        id={shownRow.id}
        reading={shownRow.reading}
        onCommand={onCommand}
        onValueCommand={onValueCommand}
        onBack={canGoBack ? close : undefined}
      />
    );
  }

  if (rows.length === 0) {
    if (emptyState === "hide") return null;
    return (
      <ul className="nowplaying-list" role="list">
        <li className="nowplaying-row nowplaying-row-empty" role="listitem">
          Nothing playing
        </li>
      </ul>
    );
  }

  return (
    <ul ref={listRef} className="nowplaying-list" role="list">
      {rows.map(({ id, reading }) => {
        const viewOnly = isViewOnly(reading);
        return (
          <li
            key={id}
            data-row-id={id}
            className="nowplaying-row"
            role="listitem"
          >
            {/* Tap target for the expanded player (#227): the app header, art
                and text. The transport sits outside it, so row buttons act in
                place and never open the player. A view-only row (#232) still
                opens: the expanded player shows what's playing. */}
            <button
              type="button"
              className="nowplaying-open"
              aria-label={`Open ${reading.app_name ?? "player"}: ${reading.title ?? "unknown track"}${viewOnly ? " (view only)" : ""}`}
              onClick={() => open(id)}
            >
              {reading.app_name || viewOnly ? (
                <span className="nowplaying-app">
                  {reading.app_name ? <span className="nowplaying-app-name">{reading.app_name}</span> : null}
                  {/* CanControl = false (#232): every control is disabled. */}
                  {viewOnly ? <span className="nowplaying-viewonly">view only</span> : null}
                  <ChevronRight className="nowplaying-app-chevron" aria-hidden />
                </span>
              ) : null}
              <span className="nowplaying-art" aria-hidden>
                <ArtSlot id={id} reading={reading} />
              </span>
              <span className="nowplaying-text">
                <span className="nowplaying-title">{reading.title ?? "—"}</span>
                <span className="nowplaying-subtitle">{reading.artist ?? "—"}</span>
              </span>
            </button>
            <NowPlayingTransport id={id} reading={reading} onCommand={onCommand} />
            <NowPlayingProgress reading={reading} />
          </li>
        );
      })}
    </ul>
  );
}
