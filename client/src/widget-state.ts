/* App-state mirroring (ADR-0015), client side. Looks only: the daemon runs the
 * action of the face it last saw, whatever the client shows. */
import type { ServerWidgetState, Widget, WidgetFace } from "./protocol";

export type WidgetFaces = { deck: string; byId: Record<string, WidgetFace> };

export function facesFromMessage(m: ServerWidgetState): WidgetFaces {
  const byId: Record<string, WidgetFace> = {};
  for (const w of m.widgets) byId[w.id] = w;
  return { deck: m.deck, byId };
}

/** A late frame for the deck we just left must not restyle the new one. */
export function facesForDeck(faces: WidgetFaces | null, deckId: string | null | undefined): Record<string, WidgetFace> {
  if (!faces || !deckId || faces.deck !== deckId) return {};
  return faces.byId;
}

/** A variant is a whole face: fields it leaves out render blank rather than
 * falling back to the default face's. */
export function applyFace(widget: Widget, face: WidgetFace | undefined): Widget {
  if (!face || face.face === 0) return widget;
  const variant = widget.variants?.[face.face - 1];
  if (!variant) return widget;
  return {
    ...widget,
    label: variant.label ?? null,
    icon: variant.icon ?? null,
    color: variant.color ?? null,
    action: variant.action,
  };
}

export function hasControl(widget: Widget): boolean {
  return !!widget.control || !!widget.variants?.length;
}
