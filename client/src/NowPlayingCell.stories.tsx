import type { Story } from "@ladle/react";
import { NowPlayingCell } from "./NowPlayingCell";
import type { MediaReading } from "./media-store";
import type { Widget } from "./protocol";

export default { title: "NowPlayingCell" };

const noop = () => {};

const WIDGET: Widget = {
  id: "browser",
  kind: "nowplaying",
};

/** A playing-VLC / paused-Spotify / stopped-mystery trio. The first two
 * carry a track length, so they draw the progress line (the playing one
 * advances); the mystery row has none, like a live stream. The
 * ``desktop_entry`` mapping (vlc → Simple Icons vlcmediaplayer) and
 * the unknown entry's disc-icon fallback both show in this view. The
 * ``app_name`` header (from the MPRIS root ``Identity``) shows on the
 * first two rows; the mystery row leaves it null to exercise the
 * omitted-header path. */
const MIXED: Record<string, MediaReading> = {
  "mpris.vlc": {
    id: "mpris.vlc",
    available: true,
    stale: false,
    playing: true,
    title: "One More Time",
    artist: "Daft Punk",
    app_name: "VLC media player",
    desktop_entry: "vlc",
    position: 83,
    duration: 320,
    rate: 1,
    can_go_next: true,
    can_go_previous: true,
    can_seek: true,
    can_control: true,
    can_play: true,
    can_pause: true,
  },
  "mpris.spotify": {
    id: "mpris.spotify",
    available: true,
    stale: false,
    playing: false,
    title: "Intro",
    artist: "The xx",
    app_name: "Spotify",
    desktop_entry: "spotify",
    position: 41,
    duration: 128,
    rate: 1,
    can_go_next: true,
    can_go_previous: false,
    can_seek: true,
    can_control: true,
    can_play: true,
    can_pause: true,
  },
  "mpris.mystery": {
    id: "mpris.mystery",
    available: true,
    stale: false,
    playing: false,
    title: "Unknown player",
    artist: "No DesktopEntry reported",
    desktop_entry: null,
    can_go_next: false,
    can_go_previous: false,
    can_seek: false,
  },
};

export const Default: Story = () => (
  <div style={{ display: "grid", width: 480, height: 360 }}>
    <NowPlayingCell
      widget={WIDGET}
      states={MIXED}
      onCommand={noop}
    />
  </div>
);

export const Empty: Story = () => (
  <div style={{ display: "grid", width: 480, height: 360 }}>
    <NowPlayingCell widget={WIDGET} states={{}} onCommand={noop} />
  </div>
);

export const EmptyHidden: Story = () => (
  <div style={{ display: "grid", width: 480, height: 360 }}>
    <NowPlayingCell
      widget={{ ...WIDGET, empty_state: "hide" }}
      states={{}}
      onCommand={noop}
    />
  </div>
);

/** A trio with one row carrying real cover art. The art slot for that
 * row renders an ``<img>`` pointing at the daemon's
 * ``/mpris/<row-suffix>/art?token=<art_token>`` proxy (issue #57);
 * the other two rows fall through the disc / brand-icon path so the
 * story exercises both branches in one view. */
export const WithArt: Story = () => (
  <div style={{ display: "grid", width: 480, height: 360 }}>
    <NowPlayingCell
      widget={WIDGET}
      states={{
        ...MIXED,
        "mpris.vlc": {
          ...MIXED["mpris.vlc"],
          art_token: "b36191608f4768c5",
        },
      }}
      onCommand={noop}
    />
  </div>
);

/** ``CanControl = false`` (issue #232): the kiosk row is view-only — a
 * "view only" tag after its app name and every transport button disabled —
 * next to an ordinary row. A second row reports ``CanPause = false`` while
 * playing, so only its play-pause is disabled. */
export const ViewOnly: Story = () => (
  <div style={{ display: "grid", width: 480, height: 360 }}>
    <NowPlayingCell
      widget={WIDGET}
      states={{
        "mpris.kiosk": {
          ...MIXED["mpris.vlc"],
          id: "mpris.kiosk",
          title: "Lobby loop",
          artist: "Signage",
          app_name: "Kiosk player",
          desktop_entry: null,
          can_control: false,
          can_play: false,
          can_pause: false,
        },
        "mpris.radio": {
          ...MIXED["mpris.vlc"],
          id: "mpris.radio",
          title: "Morning show",
          artist: "Community radio",
          app_name: "Radio",
          desktop_entry: null,
          can_pause: false,
        },
        "mpris.spotify": MIXED["mpris.spotify"],
      }}
      onCommand={noop}
    />
  </div>
);
