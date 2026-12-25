# Archive

Retired docs and abandoned pull requests worth keeping for their history. Each is preserved as an annotated git tag rather than left in the tree, or on a branch, to drift.

## Docs

Each tag points at the commit just before the doc was removed.

| Tag | Was | What it is |
|---|---|---|
| `archive/docs-inception` | `docs/INCEPTION.md` | The pre-implementation design: vision, scope, and the original decisions before any code. |
| `archive/docs-spikes` | `docs/SPIKES.md` | The de-risking spike tracker (uinput scroll, focus detection, …) and the early implementation plan. |
| `archive/docs-spike-kde-wayland-focus` | `docs/spike-kde-wayland-focus.md` | The KDE Plasma Wayland focus investigation: why every Wayland-protocol and `org.kde.KWin` path was ruled out, and why the KWin script pushes into the daemon. |
| `archive/docs-research-stream-deck-builtin-actions` | `docs/research/stream-deck-builtin-actions.md` | A catalogue of the Elgato Stream Deck's built-in actions, compared with deckd's. |

## Closed pull requests

Unmerged PRs whose branches were too far behind main to rebase. Each tag points at the PR's last commit.

| Tag | PR | What it is |
|---|---|---|
| `archive/pr-163-client-freshness` | [#163](https://github.com/jonocodes/deckd/pull/163) | Stale-PWA guard: a client fingerprint in `/health`, an uncached app shell, and auto-reload when the fingerprint changes. |
| `archive/pr-183-paseo-agent-tiles` | [#183](https://github.com/jonocodes/deckd/pull/183) | Proof of concept for [#180](https://github.com/jonocodes/deckd/issues/180): running Paseo agents shown as view-only tiles on a Paseo deck. |

Read one with `git show <tag>:<path>`, for example:

```sh
git show archive/docs-inception:docs/INCEPTION.md
git tag -l 'archive/*' -n1        # list every archived doc and PR
git log archive/pr-183-paseo-agent-tiles   # an archived PR's commits
```

The tags live in git, not on disk: fetch them (`git fetch --tags`) if your clone doesn't have them.
