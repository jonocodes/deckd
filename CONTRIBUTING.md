# Contributing to deckd

Thanks for helping. Start with [docs/ONBOARDING.md](docs/ONBOARDING.md): it has the repository map, read order and the verification ladder (`just test-all`). Issues live in [GitHub Issues](https://github.com/jonocodes/deckd/issues). The ones labelled `ready-for-agent` or `ready-for-human` are good places to start.

## AI-assisted contributions

AI-assisted PRs are welcome. If an AI model wrote or substantially shaped your change, name the model and its version in the PR description (e.g. `Claude Opus 5.5`, `GPT-5.2-Codex`). A `Co-Authored-By:` commit trailer that names the model also counts.

We ask so that reviewers know what to look at more closely, and so we can learn which models produce changes that hold up. It doesn't affect whether your PR gets accepted.

Using AI doesn't change what we expect from a PR. You're responsible for the change: understand it well enough to answer review questions about it, and run the checks yourself.

## Comments and docs

The code is the description of what deckd does. Comments and docs carry only what the code can't.

- **Comments say why**: an external quirk (a player, OS, browser or D-Bus behaving oddly), an invariant, a race, or a workaround that would look like a bug if removed. Keep them to a line or two. Issue numbers and history go in the commit message. `scripts/check_comments.py`, run by `pytest`, keeps a per-file count of issue references in comments that can only go down.
- **Docs cover what the code can't**: why, architecture, install and configuration, user-facing behaviour, decisions ([ADRs](docs/adr/README.md)) and domain language ([CONTEXT.md](CONTEXT.md)). For flags, endpoints, message shapes and implementation, point at the code (`deckd --help`, `just --list`, `daemon/deckd/protocol.py`).
- **One doc owns each topic**, and the others link to it. When a doc has to name a code fact (a metric, an endpoint, a recipe, an env var), `tests/test_docs_drift.py` checks that it still exists.

## Dependencies

Python dependencies are pinned in `uv.lock`, and every install path (`just setup`, CI, the release builds) goes through `scripts/sync_python.sh`, which syncs with `--locked`. To add or bump one, edit `pyproject.toml`, run `uv lock`, and commit both. A stale lock fails setup and CI instead of quietly resolving newer versions. Client dependencies are pinned in `client/package-lock.json`.

## What a good PR includes

- A link to the issue it closes or addresses.
- What you verified and how: which tests you ran, and whether you tried it on a real desktop or media app or only against fakes and fixtures. Saying what you *didn't* verify is just as useful.
- Screenshots for UI changes.
- Updates to the README or docs when user-facing behaviour changes.
