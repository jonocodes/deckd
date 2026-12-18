# Buttons follow the app's own toggles, read from the accessibility bus

A deck button can now mirror one of the focused-deck app's on-screen toggles.
It lights up while that toggle is checked. It can also switch to another
**face** (label, icon, colour and action) when the app puts a different tool
in the same slot. GIMP's toolbox is the motivating case. Each slot is a
toggle button, the active tool's slot is checked, and you can change a slot to
another tool from the same group (hold the toolbox button, or press the
tool's key). The deck now shows the slot's real tool and lights the one in
use. This builds the per-widget state ADR-0005 anticipated, for a different
first consumer than MPRIS.

```yaml
- id: paintbrush
  kind: button
  label: Paintbrush
  action: {key: p}
  control: "Paintbrush Tool*"          # glob over the app's toggle labels
  variants:                            # other faces for the same slot
    - {control: "Pencil Tool*", label: Pencil, action: {key: n}}
```

## Where the state comes from: the accessibility bus, not a plug-in

The user ruled out per-app plug-ins or helper software. GIMP 3's plug-in API
can't report the active tool anyway: no PDB procedure returns it, and
`gimp-context-get-paint-method` reports "paintbrush" for every non-paint
tool. The state *is* published over AT-SPI, the D-Bus accessibility
interface that screen readers use and that GNOME and KDE run by default.
Verified against GIMP 3.2.8 (Flatpak):

- each toolbox slot is a toggle button whose parent panel's description
  names the tool on its face ("Pencil Tool: Hard edge painting…");
- the active tool's toggle has the `checked` state;
- GIMP emits `Object:StateChanged:checked` when the active tool moves and
  `Object:PropertyChange:accessible-description` when a slot's face
  changes.

deckd reads it with `dbus-fast`, which is already a dependency, so it needs no
`pyatspi`/GObject. One `Collection.GetMatches` call (role = toggle button)
plus a few property reads takes about 20 ms. The daemon registers for those two
events and re-reads on each one, debounced 50 ms, with a 2 s poll as a
backstop. Two non-obvious details: the match rule's unused criteria must be
`MATCH_ALL`, because `0`/INVALID matches nothing, and events must be
registered in their D-Bus form (`Object:StateChanged:checked`), because the
lower-case form is silently ignored. The AT-SPI cache interface
(`Cache.GetItems`) is not enough: GTK only adds the toolbox to it once
something has visited it.

## Generic mechanism, app-specific globs

Nothing in the daemon knows about GIMP. A toggle's label is its accessible
name, else its description, else its parent's description. `control` is a
case-insensitive, anchored glob over those labels. The deck's own `match`
tokens identify which accessibility app to read (`org.gimp.GIMP` matches a
`gimp` deck by its last dotted segment, and `gimp-3.2` matches without the
version). `scripts/probe_app_state.py` lists an app's toggle labels for deck
authors. Any app whose toolbar or mode buttons are real toggle buttons can be
mirrored the same way.

## Face resolution and presses

The faces are tried in order: the widget's own, then each variant. A face
whose control matches a checked toggle wins and is lit. Otherwise the first
face that matches any toggle is shown, unlit. If none match, the widget shows
its own face, unlit, which is also what you get with no state at all. The
daemon stays authoritative for presses. A press runs the action of the face
the daemon last read, so tapping the paint slot while GIMP shows Pencil
selects Pencil. The client only changes how the button looks.

A variant is a whole face: it carries its own `action`, and label, icon or
colour it leaves out render blank rather than inherited. `control` and
`variants` are button-only and can't be combined with a `macro`.

## Wire shape

`widget_state {deck, widgets: [{id, face, active}]}` is a full snapshot for
one deck. It is sent right after every `deck` push for a deck with control
buttons, and on every change. The deck id lets a client drop a late frame
for a deck it has already left. ADR-0005 sketched a per-widget delta. A
per-deck snapshot is simpler for both ends, and a deck has a few dozen
buttons at most.

## Scope and limits

- **Linux only.** macOS GTK apps (GIMP included) don't expose their widgets
  to the macOS accessibility API, so the same deck is static there.
- The watcher runs only while a deck with control buttons is on screen. It
  covers each session's deck plus the focus-driven deck, and it closes its
  accessibility-bus connection otherwise.
- Tools with no default shortcut (GIMP's Foreground Select, Perspective
  Clone) can't be variants, because a face needs an action. A slot showing
  one falls back to the button's own face, unlit. Pressing the toolbox
  button itself over AT-SPI (`Action.DoAction`) would remove that limit, and
  is left for later.
- Hiding GIMP's docks (Tab) may stop the toolbox reporting changes. This is
  untested.
