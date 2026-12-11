# A deck's id is its file name, not its first match pattern

A deck's id is now the stem of the file it lives in: `apple-tv.yaml` is deck
`apple-tv`. Until now the id was `match[0]`, the first app or site pattern,
so most shipped decks had ids like `title:*- YouTube*` or
`com.gexperts.Tilix`. The id is what the save API, `POST /deck/<id>`,
`deckctl`, the platform overlay and the wire's `app` field address a deck
by; its patterns are now just a list of what the deck shows for.

## Why

Tying identity to `match[0]` made one string do two jobs:

- **You couldn't rename a deck or change its first pattern.** The save API
  refused a `match[0]` change (`409`), because it would have changed the
  id, and with it the deck's address. A deck first made from one page's
  tab title kept that title as its id for good.
- **Reordering patterns silently changed the deck's identity**, with no
  error.
- **Two decks couldn't share a first pattern**, e.g. two Firefox decks for
  different devices (#38).

A file name is already unique in a directory, already what people see and
type (`apple-tv.yaml`), and already what the platform overlay matches on in
practice (`decks.macos/firefox.yaml` overrides `decks/firefox.yaml`).

## Considered options

- **An explicit `id:` key in the YAML.** Rejected: a second name that can
  disagree with the file name, and one more thing to fill in. An `id:` key
  in a file is ignored, as before.
- **Keep `match[0]`, add a rename endpoint that rewrites it.** Rejected:
  still couples identity to matching, so reordering patterns and shared
  first patterns stay broken.

## Consequences

- **Renaming a deck renames its file** (`POST /decks/<id>/rename`). New
  decks get their file name from `display_name`, falling back to
  `match[0]`, so a site deck called "Apple TV" becomes `apple-tv.yaml`.
- **Every pattern is editable**, including the first, and a deck may have
  none (it then only shows when pinned).
- **Old ids keep working where people typed them.** The `?deck=` pin,
  `POST /deck/<name>` and `deckctl` resolve a name by id, then by
  `display_name` or any match pattern, so `title:*- YouTube*`, `YouTube`
  and `youtube` all still reach the YouTube deck.
- **What doesn't carry over:** anything that stored the old id verbatim
  and compares it exactly, e.g. a script reading `app` from `/status` or a
  `deck_id` in `/actions/recent` history.
- `deck.yaml` and `deck.yml` in one directory now collide; the second is
  skipped with a warning.
