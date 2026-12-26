# Keys and text follow the desktop's keyboard layout

Supersedes [ADR-0001](0001-keymap-physical-keys.md).

A key string's letter or symbol now names the key that *types* it in the
desktop's current layout, and `text:` and manual-control typing produce the
characters asked for. Until now both went through a hard-coded US table of
key positions, and the desktop's layout then reinterpreted those positions.

## Why ADR-0001 was wrong

ADR-0001 held that "applications bind shortcuts to physical key positions".
Most don't. GTK, Qt and the browsers match a shortcut by the character the
key produces, falling back to the US position only when the layout has no
Latin letters. Sending US positions therefore pressed the wrong shortcut on
any other Latin layout:

| Deck says | German (QWERTZ) got | French (AZERTY) got |
|---|---|---|
| `primary+z` (undo) | Ctrl+Y (redo) | Ctrl+W (close tab) |
| `primary+a` (select all) | Ctrl+A | Ctrl+Q (quit) |

Typing was worse: `@` came out as `"` on a German desktop, accented
characters were dropped, and macOS spawned one `osascript` per character.

## How it resolves

- **Linux.** The daemon asks the desktop which layout is active (GNOME's
  most-recently-used input source, KDE's `kxkbrc` and its current index,
  `setxkbmap`, then `localectl`; `--keyboard-layout` overrides all of them)
  and compiles it with libxkbcommon, the library the compositor itself uses.
  It inverts that keymap by asking what each key types with no modifier,
  Shift, AltGr and Shift+AltGr held. Dead keys type nothing on their own, so
  they drop out. The layout is re-read every couple of seconds, so switching
  layouts needs no restart.
- **macOS.** Text is posted as Unicode strings through Quartz, so the Mac's
  layout never sees a keycode and any printable character types. Combos keep
  using System Events' `keystroke`, which already resolves characters
  through the current layout.
- **Digits and named keys stay positional.** Every layout keeps digits on the
  number row (AZERTY behind Shift), and toolkits match `Ctrl+1` there, so
  `ctrl+1` presses that key without the Shift. `f4`, `enter`, the arrows and
  the other named keys have no layout to follow.
- **A character the layout lacks** (`z` on Cyrillic) uses its US position in a
  combo, the toolkits' own fallback. In `text:` it triggers the existing paste
  fallback.

## Considered options

- **Wayland virtual-keyboard or the RemoteDesktop portal**, which let the
  client upload its own keymap or send keysyms. Rejected for now: GNOME has
  no virtual-keyboard protocol, and the portal asks the user for consent and
  would replace the whole uinput input path.
- **A per-deck `keymap: physical | character` switch**, as ADR-0001
  proposed. Not built: no deck needs physical positions yet. Games are the
  likely first case, and the switch can be added then.
- **A Python xkbcommon binding.** Rejected: it needs a compiler and headers to
  install. ctypes against the `libxkbcommon.so.0` every Linux desktop already
  ships needs neither, and plain US skips the library entirely.

## Consequences

- If libxkbcommon is missing or can't compile the layout, typing falls back
  to US and logs why. `/diag` reports the detected layout, where it came
  from, and the keymap in use under `input.keyboard_layout`.
- X11 multi-group setups are read as their first group: `setxkbmap -query`
  doesn't say which group is active.
- The uinput device now declares every key a layout can use, including the
  ISO `<>` key and AltGr, and still not the power or sleep keys.
