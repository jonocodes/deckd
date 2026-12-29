import { type CSSProperties, useEffect, useRef, useState } from "react";
import { ChevronLeft, Monitor } from "lucide-react";
import type { MediaReading } from "./media-store";
import { ArtSlot } from "./NowPlayingArt";
import { commandEnabled, isViewOnly } from "./nowplaying-gating";
import { NowPlayingScrubber } from "./NowPlayingScrubber";
import { NowPlayingSpeed } from "./NowPlayingSpeed";
import {
  NowPlayingTransport,
  type NowPlayingCommand,
  type NowPlayingValueCommand,
} from "./NowPlayingTransport";
import { NowPlayingVolume } from "./NowPlayingVolume";

/** Full-screen player for one MPRIS row (issue #227, epic #225).
 *
 * Opened by tapping a row's art / text in ``NowPlayingCell``, or shown
 * straight away when there is only one player; it replaces the list inside
 * the now-playing chrome view (the bottom chrome stays). The
 * vertical order mirrors ``docs/mockups/nowplaying-expanded.html``:
 *
 *   header      [‹ Players] · app name (a bring-to-front button, #233)
 *   [banner]    view-only notice
 *   art         big cover (same ``ArtSlot`` / art proxy as the row)
 *   meta        title / artist / album · track
 *   scrubber    position + times, or LIVE (``NowPlayingScrubber``, #228)
 *   transport   prev / −10 / play-pause / +10 / next
 *   [volume]    player's own volume (#229; not for browsers)
 *   speed       0.75× … 2× chips, only with a real rate range (#230)
 *
 * This component is only the shell: the bracketed slots are filled by the
 * later slices of #225, each as its own sub-component dropped in on the line
 * that names its issue. Expanded-only controls (±10 s, scrubber, volume,
 * speed, album / track, bring to front) live here, never in the list rows.
 * Gate them on observable data, not ``Can*`` flags — see
 * ``docs/research/mpris-capabilities.md`` — **and** on ``isViewOnly`` from
 * ``nowplaying-gating.ts``: ``CanControl = false`` (#232) disables every
 * control here, not just the transport. */
type Props = {
  id: string;
  reading: MediaReading;
  onCommand: (id: string, command: NowPlayingCommand) => void;
  /** Value-bearing ``media_command``s: the scrubber's absolute ``seek``
   * (seconds, #228), the speed chips' ``rate`` (#230) and the volume
   * slider's ``volume`` (0..100, #229). Omitted (stories, older tests) =
   * a no-op. */
  onValueCommand?: (id: string, command: NowPlayingValueCommand, value: number) => void;
  /** ``‹ Players``: back to the list. Omitted when this is the only player
   * (there is no list to go back to), which hides the button. */
  onBack?: () => void;
};

export function NowPlayingExpanded({ id, reading, onCommand, onValueCommand, onBack }: Props) {
  const sectionRef = useRef<HTMLElement>(null);
  // Opening the player is a view change: put focus on its primary control
  // (play-pause), as App does for the chrome views, so a keyboard / switch
  // user isn't left on the now-unmounted row. Play-pause can be disabled
  // (view-only player, #232), so fall back to ‹ Players, which never is. A
  // lone view-only player has neither: focus stays where App put it.
  useEffect(() => {
    const section = sectionRef.current;
    const target =
      section?.querySelector<HTMLElement>("[data-autofocus]:not([disabled])") ??
      section?.querySelector<HTMLElement>(".nowplaying-back");
    target?.focus({ preventScroll: true });
  }, []);
  return (
    <section
      ref={sectionRef}
      className="nowplaying-expanded"
      aria-label={reading.app_name ? `${reading.app_name} player` : "Player"}
      data-row-id={id}
    >
      <div className="nowplaying-xbar">
        {onBack ? (
          <button type="button" className="nowplaying-back" aria-label="Back to players" onClick={onBack}>
            <ChevronLeft aria-hidden />
            <span>Players</span>
          </button>
        ) : null}
        <ExpandedAppName id={id} reading={reading} onCommand={onCommand} />
      </div>
      {isViewOnly(reading) ? (
        <p className="nowplaying-banner" role="note">
          This player is view-only: it doesn't accept remote control.
        </p>
      ) : null}
      <div className="nowplaying-xlayout">
        <div className="nowplaying-xart-column">
          <ExpandedArt id={id} reading={reading} />
        </div>
        <div className="nowplaying-xcontrols">
          <ExpandedMeta reading={reading} />
          {/* #228: scrubber + elapsed / remaining; LIVE when there's no mpris:length. */}
          <NowPlayingScrubber
            reading={reading}
            onSeek={(seconds) => onValueCommand?.(id, "seek", seconds)}
          />
          <NowPlayingTransport
            id={id}
            reading={reading}
            onCommand={onCommand}
            withSeek
            className="nowplaying-xtransport"
          />
          {/* #229: per-player volume. Hidden when the daemon sends none: the
              player reports no Volume, or it is a browser (firefox.* / chromium.*). */}
          <NowPlayingVolume
            id={id}
            reading={reading}
            onVolume={(row, value) => onValueCommand?.(row, "volume", value)}
          />
          {/* Speed chips (#230): only when MinimumRate < MaximumRate. */}
          <NowPlayingSpeed
            id={id}
            reading={reading}
            onRate={(row, rate) => onValueCommand?.(row, "rate", rate)}
          />
        </div>
      </div>
    </section>
  );
}

/** Follows the loaded art while keeping the previous ratio across track
 * changes; only an image error or the art disappearing resets it to square.
 * Keeps list-row art fixed. */
function ExpandedArt({ id, reading }: { id: string; reading: MediaReading }) {
  const [ratio, setRatio] = useState(1);
  const [seenToken, setSeenToken] = useState(reading.art_token);
  if (seenToken !== reading.art_token) {
    setSeenToken(reading.art_token);
    if (!reading.art_token) setRatio(1);
  }
  return (
    <div
      className="nowplaying-xart"
      data-wide={ratio > 1 ? "" : undefined}
      style={{ "--art-ratio": ratio } as CSSProperties}
      aria-hidden
    >
      <ArtSlot id={id} reading={reading} onAspectRatio={(value) => setRatio(Math.min(16 / 9, Math.max(1, value)))} />
    </div>
  );
}

/** Header app name (MPRIS ``Identity``).
 *
 * While the daemon says it can bring the player forward (``can_raise``: the
 * player's window is open, or it reports MPRIS ``CanRaise`` — #233) the name
 * is a "show on desktop" button that sends ``raise``. Otherwise it is plain
 * text, or nothing when the player publishes no name: a button that can't
 * do anything is hidden rather than left disabled. On a view-only player
 * (``CanControl`` false, #232) the button is shown but disabled, like every
 * other expanded-player control. */
function ExpandedAppName({
  id,
  reading,
  onCommand,
}: {
  id: string;
  reading: MediaReading;
  onCommand: (id: string, command: NowPlayingCommand) => void;
}) {
  if (reading.can_raise === true) {
    const enabled = commandEnabled(reading, "raise");
    return (
      <button
        type="button"
        className="nowplaying-raise"
        aria-label={`Show ${reading.app_name ?? "the player"} on the desktop`}
        title="Show on desktop"
        disabled={!enabled}
        onClick={() => {
          if (enabled) onCommand(id, "raise");
        }}
      >
        <Monitor aria-hidden />
        <span>{reading.app_name ?? "Show on desktop"}</span>
      </button>
    );
  }
  if (!reading.app_name) return null;
  return <span className="nowplaying-xapp">{reading.app_name}</span>;
}

function ExpandedMeta({ reading }: { reading: MediaReading }) {
  return (
    <div className="nowplaying-xmeta">
      <div className="nowplaying-xtitle">{reading.title ?? "—"}</div>
      <div className="nowplaying-xsubtitle">{reading.artist ?? "—"}</div>
      <ExpandedAlbumLine reading={reading} />
    </div>
  );
}

/** ``Album · Track 3`` (issue #231), dropping whichever part the player
 * didn't publish, and the whole line when it published neither. The daemon
 * already maps an empty album and a 0 / unparsable track number to null. */
function ExpandedAlbumLine({ reading }: { reading: MediaReading }) {
  const parts = [reading.album, reading.track_number ? `Track ${reading.track_number}` : null].filter(Boolean);
  if (parts.length === 0) return null;
  return <div className="nowplaying-xalbum">{parts.join(" · ")}</div>;
}
