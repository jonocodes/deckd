import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ButtonGrid } from "./ButtonGrid";
import type { Widget, WidgetFace } from "./protocol";
import { applyFace, facesForDeck, facesFromMessage } from "./widget-state";

const paint: Widget = {
  id: "paintbrush",
  kind: "button",
  label: "Paintbrush",
  icon: { source: "lucide", name: "paintbrush" },
  color: "#333333",
  action: { key: "p" },
  control: "Paintbrush Tool*",
  variants: [
    { control: "Pencil Tool*", label: "Pencil", icon: { source: "lucide", name: "pencil" }, action: { key: "n" } },
    { control: "Airbrush Tool*", label: "Airbrush", action: { key: "a" } },
  ],
};
const undo: Widget = { id: "undo", kind: "button", label: "Undo", action: { key: "primary+z" } };

const grid = (widgets: Widget[], widgetFaces?: Record<string, WidgetFace>, showKeyHints = false) =>
  render(
    <ButtonGrid
      widgets={widgets}
      onPress={vi.fn()}
      onJog={vi.fn()}
      onJogEnd={vi.fn()}
      scrollScale={1}
      scrollInvert={false}
      widgetFaces={widgetFaces}
      showKeyHints={showKeyHints}
    />,
  );

describe("applyFace", () => {
  it("keeps the widget for face 0 or no state", () => {
    expect(applyFace(paint, undefined)).toBe(paint);
    expect(applyFace(paint, { id: "paintbrush", face: 0, active: true })).toBe(paint);
  });

  it("swaps in a variant's whole face; omitted fields go blank, not inherited", () => {
    const pencil = applyFace(paint, { id: "paintbrush", face: 1, active: false });
    expect(pencil.label).toBe("Pencil");
    expect(pencil.icon).toEqual({ source: "lucide", name: "pencil" });
    expect(pencil.color).toBeNull();
    expect(pencil.action).toEqual({ key: "n" });
    expect(applyFace(paint, { id: "paintbrush", face: 2, active: false }).icon).toBeNull();
  });

  it("ignores a face index the widget doesn't have", () => {
    expect(applyFace(paint, { id: "paintbrush", face: 9, active: true })).toBe(paint);
  });
});

describe("facesForDeck", () => {
  const faces = facesFromMessage({ type: "widget_state", deck: "gimp", widgets: [{ id: "paintbrush", face: 1, active: true }] });

  it("applies a snapshot only to the deck it was sent for", () => {
    expect(facesForDeck(faces, "gimp").paintbrush.face).toBe(1);
    expect(facesForDeck(faces, "firefox")).toEqual({});
    expect(facesForDeck(null, "gimp")).toEqual({});
  });
});

describe("ButtonGrid with app-mirrored state", () => {
  afterEach(cleanup);

  it("shows the face the app has on screen and lights the active tool", () => {
    grid([paint, undo], { paintbrush: { id: "paintbrush", face: 1, active: true } }, true);
    const button = screen.getByRole("button", { name: "Pencil" });
    expect(button.className).toContain("cell-active");
    expect(button.getAttribute("aria-pressed")).toBe("true");
    // The key hint follows the face, so it names Pencil's key.
    expect(button.textContent).toContain("N");
  });

  it("an inactive control button is announced as not pressed", () => {
    grid([paint], { paintbrush: { id: "paintbrush", face: 0, active: false } });
    const button = screen.getByRole("button", { name: "Paintbrush" });
    expect(button.className).not.toContain("cell-active");
    expect(button.getAttribute("aria-pressed")).toBe("false");
  });

  it("plain buttons carry no pressed state at all", () => {
    grid([undo]);
    expect(screen.getByRole("button", { name: "Undo" }).hasAttribute("aria-pressed")).toBe(false);
  });

  it("with no state yet, a control button renders as declared", () => {
    grid([paint]);
    expect(screen.getByRole("button", { name: "Paintbrush" }).getAttribute("aria-pressed")).toBe("false");
  });
});
