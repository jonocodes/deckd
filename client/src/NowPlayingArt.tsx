import { useState } from "react";
import { Disc } from "lucide-react";
import { Icon } from "./Icon";
import type { MediaReading } from "./media-store";
import { DESKTOP_ICONS } from "./nowplaying-icons";
import { ROUTES, routePath } from "./protocol";

/** The art slot for one MPRIS row, shared by the list row and the expanded
 * player (issue #227). When the daemon reported an ``art_token`` we render a
 * real ``<img>`` pointing at the daemon's
 * ``/mpris/<row-suffix>/art?token=<art_token>`` proxy (issue #57); the token
 * is the cache-buster so the browser only refetches on track change. A
 * network / 404 error falls back through the ``desktop_entry`` brand icon to
 * the Lucide ``Disc`` glyph so the slot never reads as broken. The caller's
 * container sets the size; the image fills it. */
type ArtProps = {
  id: string;
  reading: MediaReading;
  onAspectRatio?: (ratio: number) => void;
};

export function ArtSlot({ id, reading, onAspectRatio }: ArtProps) {
  const [failedToken, setFailedToken] = useState<string | null>(null);
  const rowSuffix = id.startsWith("mpris.") ? id.slice("mpris.".length) : id;
  if (reading.art_token && failedToken !== reading.art_token) {
    return (
      <img
        className="nowplaying-art-img"
        alt=""
        src={`${routePath(ROUTES.MPRIS_ART, { row_id: rowSuffix })}?token=${encodeURIComponent(reading.art_token)}`}
        onLoad={({ currentTarget: image }) => {
          if (image.naturalHeight > 0) {
            onAspectRatio?.(image.naturalWidth / image.naturalHeight);
          }
        }}
        onError={() => {
          setFailedToken(reading.art_token ?? null);
          onAspectRatio?.(1);
        }}
      />
    );
  }
  const entry = reading.desktop_entry ? DESKTOP_ICONS[reading.desktop_entry] : null;
  if (entry) return <Icon icon={entry} className="nowplaying-art-icon" />;
  return <Disc className="nowplaying-art-icon" />;
}
