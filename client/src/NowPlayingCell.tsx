import { useMemo, useState } from "react";
import { Disc, Pause, Play, RotateCcw, RotateCw, SkipBack, SkipForward } from "lucide-react";
import { Icon } from "./Icon";
import type { MediaReading } from "./media-store";
import type { NowPlayingEmptyState, Widget } from "./protocol";
import { DESKTOP_ICONS } from "./nowplaying-icons";
import { NowPlayingProgress } from "./NowPlayingProgress";

/** The value-less transport verbs a row can send. ``seek-back`` /
 * ``seek-forward`` jump ∓``SEEK_STEP_SECONDS`` via MPRIS ``Seek``. */
export type NowPlayingCommand = "play-pause" | "next" | "previous" | "seek-back" | "seek-forward";

/** Display-only mirror of the daemon's ``deckd.mpris.SEEK_STEP_SECONDS``:
 * the daemon owns the actual offset, this only labels the buttons. */
export const SEEK_STEP_SECONDS = 10;

type Props = {
  widget: Widget;
  /** Live ``media_state`` cache, keyed by id. The now-playing view filters
   * to ids starting with ``mpris.`` — every other id belongs to a different
   * widget (e.g. the VLC media card) and is not shown here. */
  states: Record<string, MediaReading>;
  onCommand: (id: string, command: NowPlayingCommand) => void;
};

type Row = {
  id: string;
  reading: MediaReading;
};


/** The art slot for a single row. When the daemon reported an
 * ``art_token`` we render a real ``<img>`` pointing at the daemon's
 * ``/mpris/<row-suffix>/art?token=<art_token>`` proxy (issue #57);
 * the token is the cache-buster so the browser only refetches on
 * track change. A network / 404 error falls back through the
 * ``desktop_entry`` brand icon to the Lucide ``Disc`` glyph so the
 * row never reads as broken. */
function ArtSlot({ id, reading }: { id: string; reading: MediaReading }) {
  const [failedToken, setFailedToken] = useState<string | null>(null);
  const rowSuffix = id.startsWith("mpris.") ? id.slice("mpris.".length) : id;
  if (reading.art_token && failedToken !== reading.art_token) {
    return (
      <img
        className="nowplaying-art-img"
        alt=""
        src={`/mpris/${encodeURIComponent(rowSuffix)}/art?token=${encodeURIComponent(reading.art_token)}`}
        onError={() => setFailedToken(reading.art_token ?? null)}
      />
    );
  }
  const entry = reading.desktop_entry ? DESKTOP_ICONS[reading.desktop_entry] : null;
  if (entry) return <Icon icon={entry} className="nowplaying-art-icon" />;
  return <Disc className="nowplaying-art-icon" />;
}

export function NowPlayingCell({ widget, states, onCommand }: Props) {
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
    <ul className="nowplaying-list" role="list">
      {rows.map(({ id, reading }) => (
        <li
          key={id}
          data-row-id={id}
          className="nowplaying-row"
          role="listitem"
        >
          {reading.app_name ? (
            <div className="nowplaying-app">{reading.app_name}</div>
          ) : null}
          <div className="nowplaying-art" aria-hidden>
            <ArtSlot id={id} reading={reading} />
          </div>
          <div className="nowplaying-text">
            <div className="nowplaying-title">{reading.title ?? "—"}</div>
            <div className="nowplaying-subtitle">{reading.artist ?? "—"}</div>
          </div>
          <div className="nowplaying-transport">
            <button
              type="button"
              className="nowplaying-skip"
              aria-label="Previous"
              disabled={reading.can_go_previous === false}
              onClick={() => onCommand(id, "previous")}
            >
              <SkipBack fill="currentColor" />
            </button>
            <button
              type="button"
              className="nowplaying-skip nowplaying-seek"
              aria-label={`Back ${SEEK_STEP_SECONDS} seconds`}
              disabled={reading.can_seek === false}
              onClick={() => onCommand(id, "seek-back")}
            >
              <RotateCcw aria-hidden />
              <span className="nowplaying-seek-label" aria-hidden>
                {SEEK_STEP_SECONDS}
              </span>
            </button>
            <button
              type="button"
              className="nowplaying-play"
              data-autofocus
              aria-label={reading.playing ? "Pause" : "Play"}
              aria-pressed={Boolean(reading.playing)}
              onClick={() => onCommand(id, "play-pause")}
            >
              {reading.playing ? <Pause fill="currentColor" /> : <Play fill="currentColor" />}
            </button>
            <button
              type="button"
              className="nowplaying-skip nowplaying-seek"
              aria-label={`Forward ${SEEK_STEP_SECONDS} seconds`}
              disabled={reading.can_seek === false}
              onClick={() => onCommand(id, "seek-forward")}
            >
              <RotateCw aria-hidden />
              <span className="nowplaying-seek-label" aria-hidden>
                {SEEK_STEP_SECONDS}
              </span>
            </button>
            <button
              type="button"
              className="nowplaying-skip"
              aria-label="Next"
              disabled={reading.can_go_next === false}
              onClick={() => onCommand(id, "next")}
            >
              <SkipForward fill="currentColor" />
            </button>
          </div>
          <NowPlayingProgress reading={reading} />
        </li>
      ))}
    </ul>
  );
}
