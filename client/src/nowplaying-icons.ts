/** Desktop-file basename → Simple Icons slug (which must exist; a test checks).
 * Unmapped players, Rhythmbox included (no Simple Icons logo), get a disc. */
export const DESKTOP_ICONS: Record<string, { source: "simple-icons"; name: string }> = {
  vlc: { source: "simple-icons", name: "vlcmediaplayer" },
  spotify: { source: "simple-icons", name: "spotify" },
  firefox: { source: "simple-icons", name: "firefox" },
  mpv: { source: "simple-icons", name: "mpv" },
  audacity: { source: "simple-icons", name: "audacity" },
};
