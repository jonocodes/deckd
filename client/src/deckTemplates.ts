/** Starter widget sets for the new-deck form. Keep them to keys most apps of
 *  the kind share; per-site extras (Netflix's Skip Intro) belong in the deck. */
import type { Widget } from "./protocol";

export interface DeckTemplate {
  id: string;
  name: string;
  widgets: Widget[];
}

function keyButton(id: string, label: string, icon: string, key: string): Widget {
  return { id, kind: "button", label, icon: { source: "lucide", name: icon }, action: { key } };
}

export const DECK_TEMPLATES: DeckTemplate[] = [
  {
    // "Back"/"Forward", not "-10s": the skip length is each player's choice.
    id: "video-player",
    name: "Video player",
    widgets: [
      keyButton("play-pause", "Play/Pause", "play", "space"),
      keyButton("back", "Back", "rewind", "left"),
      keyButton("forward", "Forward", "fast-forward", "right"),
      keyButton("mute", "Mute", "volume-x", "m"),
      keyButton("fullscreen", "Fullscreen", "maximize", "f"),
      keyButton("subtitles", "Subtitles", "captions", "c"),
    ],
  },
];
