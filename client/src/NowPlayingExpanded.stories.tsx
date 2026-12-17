import type { Story } from "@ladle/react";
import { NowPlayingExpanded } from "./NowPlayingExpanded";
import type { MediaReading } from "./media-store";

export default { title: "NowPlayingExpanded" };

const noop = () => {};

/** Phone-sized frame: the expanded player fills the now-playing surface. */
const frame = { display: "flex", flexDirection: "column" as const, width: 375, height: 600 };

const VLC: MediaReading = {
  id: "mpris.vlc",
  available: true,
  stale: false,
  playing: true,
  title: "One More Time",
  artist: "Daft Punk",
  album: "Discovery",
  track_number: 1,
  app_name: "VLC media player",
  desktop_entry: "vlc",
  position: 83,
  duration: 320,
  rate: 1,
  // VLC's real rate range, so every speed chip shows (#230).
  minimum_rate: 0.032,
  maximum_rate: 32,
  volume: 70,
  can_go_next: true,
  can_go_previous: true,
  can_seek: true,
  can_control: true,
  can_play: true,
  can_pause: true,
  can_raise: true,
};

/** Playing, every transport button live, with the ``Album · Track N`` line
 * (#231) and speed chips at 1× (#230). The art falls back to the VLC brand
 * icon (no ``art_token``). The header's app name is a bring-to-front
 * button (``can_raise``, #233). */
export const Playing: Story = () => (
  <div style={frame}>
    <NowPlayingExpanded id="mpris.vlc" reading={VLC} onCommand={noop} onBack={noop} />
  </div>
);

/** The only player: the now-playing view opens straight onto it, with no
 * ``‹ Players`` (there is no list to go back to). The app name stays pinned
 * right, where it sits beside ``‹ Players`` when there are several. */
export const LonePlayer: Story = () => (
  <div style={frame}>
    <NowPlayingExpanded id="mpris.vlc" reading={VLC} onCommand={noop} />
  </div>
);

/** A track with a length whose player reports ``CanSeek`` false: the
 * scrubber still shows the position but is disabled, as are the ±10 s
 * skips. */
export const SeekDisabled: Story = () => (
  <div style={frame}>
    <NowPlayingExpanded
      id="mpris.audacity"
      reading={{
        ...VLC,
        id: "mpris.audacity",
        playing: false,
        title: "Interview, take 3",
        artist: "Audacity",
        app_name: "Audacity",
        desktop_entry: "audacity",
        position: 12,
        duration: 600,
        can_seek: false,
        can_go_next: false,
        can_go_previous: false,
      }}
      onCommand={noop}
      onBack={noop}
    />
  </div>
);

/** A live stream: no length, so a LIVE marker instead of the scrubber and
 * no ±10 s skips (#244): the transport is prev / play-pause / next, with
 * previous / next disabled.
 * Nothing can raise the player (no window, no ``CanRaise``), so the app
 * name stays plain text. Rhythmbox muted: the volume slider shows 0. */
export const LiveStream: Story = () => (
  <div style={frame}>
    <NowPlayingExpanded
      id="mpris.rhythmbox"
      reading={{
        ...VLC,
        id: "mpris.rhythmbox",
        playing: false,
        title: "KEXP 90.3 — Live",
        artist: "Internet radio",
        album: null,
        track_number: null,
        app_name: "Rhythmbox",
        desktop_entry: "rhythmbox",
        // Fixed rate: no speed chips (#230).
        minimum_rate: 1,
        maximum_rate: 1,
        can_seek: false,
        position: null,
        duration: null,
        volume: 0,
        can_go_next: false,
        can_go_previous: false,
        can_raise: false,
      }}
      onCommand={noop}
      onBack={noop}
    />
  </div>
);

/** A YouTube live stream in Firefox (#244). Firefox reports ``CanSeek``
 * true even here, but there is no ``mpris:length``, so the view shows LIVE
 * and hides the ±10 s skips — ``CanSeek`` can't tell a live stream apart.
 * A browser row: no volume slider (#229), no speed chips (#230). */
export const YouTubeLive: Story = () => (
  <div style={frame}>
    <NowPlayingExpanded
      id="mpris.firefox.instance_1_23"
      reading={{
        ...VLC,
        id: "mpris.firefox.instance_1_23",
        title: "lofi hip hop radio 📚 beats to relax/study to",
        artist: "Lofi Girl",
        album: null,
        track_number: null,
        app_name: "Firefox",
        desktop_entry: "firefox",
        position: null,
        duration: null,
        minimum_rate: null,
        maximum_rate: null,
        volume: null,
        can_seek: true,
      }}
      onCommand={noop}
      onBack={noop}
    />
  </div>
);

/** A long YouTube title wraps to two lines; no ``Identity`` means no app
 * name in the header, so the bring-to-front button reads "Show on
 * desktop". A browser row has no volume slider: the daemon sends no
 * ``volume`` for ``firefox.*`` / ``chromium.*`` players (#229). */
export const LongTitleNoAppName: Story = () => (
  <div style={frame}>
    <NowPlayingExpanded
      id="mpris.firefox"
      reading={{
        ...VLC,
        id: "mpris.firefox",
        title: "The Final Fantasy House | Down the Rabbit Hole — an unusually long video title that keeps going",
        artist: "Fredrik Knudsen",
        album: null,
        track_number: null,
        app_name: null,
        desktop_entry: "firefox",
        // Firefox publishes no rate range: no speed chips (#230).
        minimum_rate: null,
        maximum_rate: null,
        volume: null,
      }}
      onCommand={noop}
      onBack={noop}
    />
  </div>
);

/** ``CanControl = false`` (issue #232): a banner under the header, and every
 * control disabled. ``‹ Players`` stays live. */
export const ViewOnly: Story = () => (
  <div style={frame}>
    <NowPlayingExpanded
      id="mpris.kiosk"
      reading={{
        ...VLC,
        id: "mpris.kiosk",
        title: "Lobby loop",
        artist: "Signage",
        app_name: "Kiosk player",
        desktop_entry: null,
        can_control: false,
        can_play: false,
        can_pause: false,
      }}
      onCommand={noop}
      onBack={noop}
    />
  </div>
);

/** mpv at 1.5× (#230): the current rate's chip is highlighted. */
export const SpeedMpv: Story = () => (
  <div style={frame}>
    <NowPlayingExpanded
      id="mpris.mpv"
      reading={{
        ...VLC,
        id: "mpris.mpv",
        title: "Signals, lecture 4",
        artist: "mpv",
        app_name: "mpv",
        desktop_entry: "mpv",
        position: 640,
        duration: 3010,
        rate: 1.5,
        minimum_rate: 0.01,
        maximum_rate: 100,
        can_go_next: false,
        can_go_previous: false,
      }}
      onCommand={noop}
      onBack={noop}
    />
  </div>
);

/** A player whose range stops at 1.25×: only the chips inside it show
 * (#230). */
export const SpeedNarrowRange: Story = () => (
  <div style={frame}>
    <NowPlayingExpanded
      id="mpris.vlc"
      reading={{ ...VLC, minimum_rate: 0.5, maximum_rate: 1.25 }}
      onCommand={noop}
      onBack={noop}
    />
  </div>
);
