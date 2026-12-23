# Archive

Retired docs that no longer describe the live system but are worth keeping for their history. Each is preserved as an annotated git tag on the commit just before it was removed, rather than left in the tree to drift.

| Tag | Was | What it is |
|---|---|---|
| `archive/docs-inception` | `docs/INCEPTION.md` | The pre-implementation design: vision, scope, and the original decisions before any code. |
| `archive/docs-spikes` | `docs/SPIKES.md` | The de-risking spike tracker (uinput scroll, focus detection, …) and the early implementation plan. |
| `archive/docs-spike-kde-wayland-focus` | `docs/spike-kde-wayland-focus.md` | The KDE Plasma Wayland focus investigation: why every Wayland-protocol and `org.kde.KWin` path was ruled out, and why the KWin script pushes into the daemon. |
| `archive/docs-research-stream-deck-builtin-actions` | `docs/research/stream-deck-builtin-actions.md` | A catalogue of the Elgato Stream Deck's built-in actions, compared with deckd's. |

Read one with `git show <tag>:<path>`, for example:

```sh
git show archive/docs-inception:docs/INCEPTION.md
git tag -l 'archive/*' -n1        # list every archived doc
```

The tags live in git, not on disk: fetch them (`git fetch --tags`) if your clone doesn't have them.
