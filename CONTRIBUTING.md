# Contributing to deckd

Thanks for helping. Start with [docs/ONBOARDING.md](docs/ONBOARDING.md): it has the repository map, read order and the verification ladder (`just test-all`). Issues live in [GitHub Issues](https://github.com/jonocodes/deckd/issues). The ones labelled `ready-for-agent` or `ready-for-human` are good places to start.

## AI-assisted contributions

AI-assisted PRs are welcome. If an AI model wrote or substantially shaped your change, name the model and its version in the PR description (e.g. `Claude Opus 5.5`, `GPT-5.2-Codex`). A `Co-Authored-By:` commit trailer that names the model also counts.

We ask so that reviewers know what to look at more closely, and so we can learn which models produce changes that hold up. It doesn't affect whether your PR gets accepted.

Using AI doesn't change what we expect from a PR. You're responsible for the change: understand it well enough to answer review questions about it, and run the checks yourself.

## What a good PR includes

- A link to the issue it closes or addresses.
- What you verified and how: which tests you ran, and whether you tried it on a real desktop or media app or only against fakes and fixtures. Saying what you *didn't* verify is just as useful.
- Screenshots for UI changes.
- Updates to the README or docs when behaviour, flags or endpoints change.
