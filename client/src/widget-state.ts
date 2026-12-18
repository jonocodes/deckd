/* App-state mirroring (ADR-0015), client side.
 *
 * The daemon reads an app's own toggles (GIMP's toolbox) and pushes a
 * ``widget_state`` snapshot per deck: for each ``control`` button, which face
 * is on screen and whether it is lit. This module turns that snapshot into
 * what a button renders. The daemon stays authoritative for presses — it runs
 * the action of the face it last saw — so the client only changes looks.
 */
import type { ServerWidgetState, Widget, WidgetFace } from "./protocol";

/** Faces for the deck currently on screen, keyed by widget id. */
export type WidgetFaces = { deck: string; byId: Record<string, WidgetFace> };

export function facesFromMessage(m: ServerWidgetState): WidgetFaces {
  const byId: Record<string, WidgetFace> = {};
  for (const w of m.widgets) byId[w.id] = w;
  return { deck: m.deck, byId };
}

/** The faces that apply to ``deckId``: a snapshot for another deck (a late
 * frame from the deck we just left) applies to nothing. */
export function facesForDeck(faces: WidgetFaces | null, deckId: string | null | undefined): Record<string, WidgetFace> {
  if (!faces || !deckId || faces.deck !== deckId) return {};
  return faces.byId;
}

/** ``widget`` as it should look with ``face`` on screen. Face 0 (or no
 * state) is the widget itself; face ``n`` swaps in ``variants[n-1]``'s label,
 * icon, colour and action. A variant is a whole face, so fields it leaves out
 * render blank rather than falling back to the default face's. */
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

/** True when the button mirrors an app control (so it has an on/off state
 * worth announcing as ``aria-pressed``). */
export function hasControl(widget: Widget): boolean {
  return !!widget.control || !!widget.variants?.length;
}
