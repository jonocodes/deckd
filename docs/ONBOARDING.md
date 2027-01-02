# Onboarding

The navigation map for contributors and coding agents working in the deckd repository: what's where, what to read first, which artifact is authoritative for what, the dev loop, worktrees, and the verification ladder. Installing and using deckd is in the [guide](GUIDE.md); the full doc index is the [README](../README.md#documentation).

## Repository map

```
.
├── AGENTS.md         operating rules for coding agents (points here)
├── CONTEXT.md        domain glossary: read before naming anything
├── README.md         pitch, status, quickstart, and the doc index
├── Justfile          every common command (`just --list`)
├── pyproject.toml    Python package, extras, and the deckd / deckd-dev / deckctl entry points
├── flake.nix, nix/   Nix packages, NixOS + home-manager modules, flake checks
├── daemon/deckd/     the daemon: HTTP + WebSocket server, deck loader and schema, actions,
│                     platform backends (Linux, macOS), input sinks, media (MPRIS, VLC),
│                     diagnostics, auth, and the packaged-app launchers
├── client/           React + TypeScript client (Vite); e2e/ holds the Playwright specs
├── decks/            the shipped decks; decks.macos/ is the macOS overlay
├── packaging/        GNOME Shell extension, KWin script, udev rule, systemd + launchd
│                     units, macOS app and signing, Linux AppImage and tarball
├── scripts/          dev and diagnostic tools: smoke tests, protocol codegen, focus and
│                     uinput checks, the Pages build, worktree tooling
├── site/             GitHub Pages homepage and live demo
├── tests/            pytest suite, including the drift guards (protocol, docs, CI ladder,
│                     platform parity)
├── assets/           logo and mark sources
├── docs/             see the README's index
└── LICENSE           GPL-3.0-or-later
```

## Read order

For an agent or developer new to the codebase:

1. **README.md** — what deckd is, what works, what doesn't.
2. **CONTEXT.md** — the domain language. Every concept in code, tests, and docs is defined here.
3. **docs/ARCHITECTURE.md** — the diagram, key flows, and boundaries.
4. **docs/adr/README.md** — the decision index, with amend/supersede relationships.
5. **daemon/deckd/protocol.py** — the wire protocol, both directions: the executable contract between client and daemon.
6. **daemon/deckd/decks.py** — the deck YAML schema, and how decks match focused apps.
7. **client/src/protocol.ts** — what client code imports: the generated wire types plus the schema-layer types (`Widget`, `Icon`) that mirror `decks.py`.
8. **Justfile** (`just --list`) — how everything is run.
9. The ADRs and [GUIDE.md](GUIDE.md) sections for the area you're working in.

## Authoritative artifacts

For each concern exactly one artifact is authoritative; everything else derives from it or points at it.

| Concern | Authoritative source | Notes |
|---|---|---|
| Domain vocabulary | `CONTEXT.md` | All code, tests, and docs use these terms |
| Architecture decisions | `docs/adr/` | Numbered ADRs, indexed in `docs/adr/README.md` |
| Wire protocol (both directions) | `daemon/deckd/protocol.py` (`ServerMessage`, `ClientMessage`) | `scripts/codegen_protocol_ts.py` generates `client/src/protocol.generated.ts`; never hand-edit it — change the Python and run `just gen-protocol`. Drift guard: `tests/test_protocol_ts_drift.py` / `just check-protocol` |
| Client-side schema types | `client/src/protocol.ts` | Re-exports the generated wire types and adds `Widget`, `Icon`, … mirroring `decks.py` |
| Deck schema | `daemon/deckd/decks.py` (`Deck`, `Widget`, `Action`) | Valid YAML is whatever passes these models |
| Action dispatch | `daemon/deckd/actions.py` | What happens when a button is pressed |
| Platform backend interface | `daemon/deckd/platform.py` (`PlatformBackend`) | Backends in `platform_gnome.py`, `platform_kde.py`, `platform_x11.py`, `platform_macos.py`; input sinks in `input.py` / `input_macos.py` |
| Platform capabilities | the capability methods each backend overrides (`CAPABILITY_METHODS` in `daemon/deckd/platform.py`) | `PlatformBackend.capabilities()` derives the flags from them; `docs/PLATFORM-PARITY.md` mirrors it; `tests/test_platform_parity.py` keeps them in step |
| CLI flags | `daemon/deckd/__main__.py`, `daemon/deckd/cli.py` | `deckd --help`, `deckctl --help` |
| HTTP and WebSocket paths | `daemon/deckd/routes.py` | Handlers are registered in `daemon/deckd/server.py`; generated into `client/src/protocol.generated.ts` as `ROUTES` alongside the wire types, which the client and the Vite dev proxy read |
| Build/test commands | `Justfile` | `just --list` |
| Verification ladder | `Justfile` (`test-all`) | The `python`, `client` and `e2e` jobs in `.github/workflows/ci.yml` split it between them; drift guard `tests/test_ci_ladder_parity.py` |
| Code facts named in docs | the code | `tests/test_docs_drift.py` fails when a doc names a metric, endpoint, recipe, or env var the code lacks |
| Triage labels | `docs/agents/triage-labels.md` | Five-label vocabulary + the `human-verification-required` state |

Prose documentation links to code for schema, flag, endpoint, and behavioural detail rather than copying it. When in doubt, the code wins.

## Dev loop

```sh
just setup          # venv + Python and JS deps (picks setup-linux / setup-macos)
just dev            # daemon (restarts on Python edits) + Vite client over Tailscale HTTPS
just dev-lan        # the same with a plain-HTTP LAN client
```

`just dev-daemon` runs the daemon alone under `deckd-dev`, a supervisor that restarts it whenever `daemon/**/*.py` changes; deck YAML hot-reloads either way. `just dev-client-lan` runs Vite alone: open `http://<hostname>:5173` on a phone, and Vite proxies the daemon's routes to the dev daemon on `:8865`, leaving an installed deckd on `:8765` alone. `just run-daemon` is a one-shot daemon serving the built client. For an installable client over HTTPS, see [PWA over HTTPS from the dev server](#pwa-over-https-from-the-dev-server).

**Why a venv, not a Nix shell?** The daemon is normal Python — an editable install of the deps pinned in `uv.lock` is the contract, and the edit/run loop shouldn't need a sandbox. The flake is the clean-machine install story ([GUIDE.md](GUIDE.md#nix-flake-nixos-and-home-manager)): it builds the same source and wires up the udev rule, `input` group, and user service declaratively.

### Design tooling (no daemon required)

The client can be viewed and design-iterated without a running daemon:

- **Demo mode** — append `?demo=<name>` to the client URL (`firefox`, `default`, or `showcase`) to render a fixture deck without opening a WebSocket. This also works in production builds, including GitHub Pages. The mock daemon updates meter readings as time passes. The `showcase` fixture exercises every icon path (Lucide glyphs, Simple Icons brand logos, per-button colour, a no-icon button, and the unknown-icon placeholder). To pin a real daemon deck, use `?deck=<name>` (see [Pinning and overriding decks](GUIDE.md#pinning-and-overriding-decks)).
- **Playground** — append `?playground` instead to run the client against an in-browser mock daemon (`client/src/playground/`): several virtual apps tick on one clock, and an app-switcher strip stands in for OS focus, which a browser doesn't have. Presses, media transport and app switches go through the real client UI.
- **Responsive gallery** — `cd client && npm run dev`, then open `/gallery.html`. Renders the real client in phone / large-phone / 7" / 10"-tablet iframes at once, with deck, orientation, and **key hints** selectors — for checking how a deck reads across screen sizes (the key-hints toggle drives each frame's `?showKeyHints=1`). Dev-only entry, not in the production build.
- **Screenshot page** — `cd client && npm run dev`, then open `/screenshots.html`. Renders curated demo views inside phone-framed iframes, one per configured shot — the source of truth for `just screenshots`. Curate the list by editing the `SHOTS` array in `client/src/Screenshots.tsx`.
- **Layout explainer** — `cd client && npm run dev`, then open `/help`. The user-facing help page (also mounted standalone as `/help.html`, and from Settings via the **How layout and sizing work** link). It imports the real `client/src/reflow.ts`, so its diagrams cannot disagree with the app; a design mockup with chrome modelling and every settled-fork toggle lives at `docs/mockups/reflow-adr0011.html`.
- **Ladle** (component workbench) — `cd client && npm run ladle`. Components in isolation, plus `Surface → Device sizes` stories that render the grid in fixed phone/tablet frames. Stories live in `src/*.stories.tsx`.

### Hosted demo (GitHub Pages)

Every push to `main` builds the homepage, the client and Ladle and publishes them to GitHub Pages, so the previews above can be browsed with no daemon and no local checkout. `scripts/build_pages.sh` assembles the site, and `just pages` builds and serves the same thing locally on :5290.

- **Homepage** — [jonocodes.github.io/deckd/](https://jonocodes.github.io/deckd/). Source in `site/`; its phones embed the client's showcase demo decks (`?demo=home`, `gmail`, `meet`, `media`, …). `media-player` seeds a single player, so it opens straight into the full-screen player shown next to the `media` list.
- **Live demo** — [jonocodes.github.io/deckd/demo/](https://jonocodes.github.io/deckd/demo/). Pick an app on a pretend desktop and the client (below) switches to its deck. Source in `site/demo/`.
- **Demo client** — `demo/client/` is the real client running on pretend data. It's there only for the homepage and the demo page to embed (`demo/client/?demo=gmail`, …), so nothing links to it; a visit without `?demo=` (or `?playground`) forwards to the demo page (`VITE_DEMO_PAGE`, set by `scripts/build_pages.sh`). A daemon-served client never redirects. Deep links to a view (`demo/client/trackpad?demo=firefox`) work because the site's `404.html` is the client.
- **Responsive gallery** — [jonocodes.github.io/deckd/demo/client/gallery.html](https://jonocodes.github.io/deckd/demo/client/gallery.html).
- **Layout help** — [jonocodes.github.io/deckd/demo/client/help.html](https://jonocodes.github.io/deckd/demo/client/help.html). The standalone build of the in-app explainer (below); no daemon, no icons.
- **Ladle stories** — [jonocodes.github.io/deckd/ladle/](https://jonocodes.github.io/deckd/ladle/).

The workflow is `.github/workflows/deploy-pages.yml`; the client and Ladle are built with sub-path bases so they resolve under `/deckd/`. `PAGES_HOST=0.0.0.0 just pages` serves the local copy to another device.

### PWA over HTTPS from the dev server

For an installable client that still hot-reloads, `just dev-client-tailscale` serves Vite over HTTPS on your tailnet. It:

1. Uses `tailscale cert` to provision (or reuse) a Let's-Encrypt cert for your tailnet hostname.
2. Runs Vite's dev server on `:5173` with HTTPS backed by that cert.
3. Configures Vite to proxy the daemon's routes (`/ws`, `/health`, …) to the local dev daemon on `:8865`, so the whole app is same-origin — no extra `VITE_DECKD_WS` config, HMR still works, PWA install still eligible.

```sh
# One-time: enable HTTPS certs for your tailnet
# https://login.tailscale.com/admin/dns  →  "Enable HTTPS"

# Terminal 1 — daemon on localhost (the recipe expects it at 127.0.0.1:8865):
just dev-daemon

# Terminal 2 — Vite HTTPS backed by tailscale cert:
just dev-client-tailscale
```

On first run the recipe writes `<host>.crt` / `<host>.key` under `client/.tls/` (gitignored). Then it prints the URL. Open `https://<hostname>.<tailnet>.ts.net:5173/` on the phone — Chrome's install banner should appear, tap "Add to Home Screen", and deckd installs fullscreen.

Cert files last ~3 months (Let's Encrypt); delete `client/.tls/*` and rerun the recipe to renew.

**What Tailscale is (and isn't) doing.** This flow uses Tailscale for three lightweight things, and nothing else:

1. **DNS.** `<host>.<tailnet>.ts.net` resolves to the desktop's tailnet IP.
2. **Routing.** The phone (on the tailnet) can reach that IP.
3. **The cert.** `tailscale cert` mints a Let's Encrypt cert for the hostname and drops the `.crt` / `.key` files where Vite reads them.

Tailscale is **not** running an application proxy — `tailscale serve status` will show nothing when this is set up, and that's correct. Vite binds `0.0.0.0:5173` directly with HTTPS, terminates TLS with the cert itself, and proxies `/ws` internally to the daemon at `127.0.0.1:8865`. The phone's connection lands on Vite; the daemon only ever sees localhost traffic.

That's why the URL you see in devtools is `wss://<host>.<tailnet>.ts.net:5173/ws` (Vite's port), not `:8865` (daemon's port).

**Troubleshooting — page loads but `wss://…:5173/ws` won't connect and no password prompt appears.** This is almost always the daemon being down, not a cert problem: the page loads over HTTPS (so the cert is fine, and `wss://` reuses it), but Vite's `/ws` proxy has no upstream to forward to, so the socket is dropped mid-handshake. Because the password exchange never completes, the password screen never renders — the client just loops on reconnect. Check `curl -s http://127.0.0.1:8865/health`; if it fails, (re)start the daemon. Note the password lives in per-origin `localStorage`, so entering it once at `localhost:5173` does **not** carry over to the `<host>.ts.net:5173` origin — enter it again there. If the daemon itself won't start, it fails fast with `cannot bind 127.0.0.1:8865 — another process is already listening there` (usually a stale `deckd`); clear it with `pkill -f bin/deckd` and relaunch.

For the installed daemon, without a dev server, see [PWA install over HTTPS](GUIDE.md#pwa-install-over-https-tailscale) in the guide.

## Worktrees (`git worktree`)

Each `git worktree add` is a fully independent checkout. Paths inside the
daemon, tests, and scripts are anchored to the file's own location
(`Path(__file__).resolve().parents[N]`), so decks, fixtures, and the built
client all resolve correctly with no symlinks or rewrites — **no code change
is required for worktree support.**

What a fresh worktree *does* lack is everything git deliberately doesn't carry
across: the gitignored scaffolding (`.envrc`, `.flox/`, `.venv/`,
`client/node_modules/`, `client/.tls/`) and a port assignment that doesn't
collide with its siblings. One command fixes all of it:

```sh
cd /path/to/the/new/worktree
just worktree-adopt
```

"Adopt", not "create", because the checkout usually already exists — an agent
harness or a plain `git worktree add` made it, and this claims it afterwards.
It's idempotent, so it's also the repair command: it assigns a port offset
(written to a gitignored `./.env`), writes an `.envrc` that reuses the primary
checkout's toolchain, copies shareable gitignored files such as `client/.tls`,
and runs `just setup` (`--no-install` skips that).

Then:

```sh
just worktree-doctor   # why isn't this worktree working? every failure prints its fix
just worktree-list     # all worktrees, their ports, and whether they're ready
just worktree-create B # git worktree add ../deckd-B on a new branch, then adopt it
```

### Ports

The one genuinely shared resource is the host's port space. Every checkout
gets an offset applied to all four bases at once, so its ports stay mentally
grouped:

| offset | `DECKD_PORT` | `VITE_PORT` | `DECKD_E2E_PORT` | `DECKD_SMOKE_PORT` | who |
| --- | --- | --- | --- | --- | --- |
| 0 | 8865 | 5173 | 8975 | 18765 | the primary checkout, *if the defaults are free* |
| 1 | 8866 | 5174 | 8976 | 18766 | first adopted checkout |
| 2 | 8867 | 5175 | 8977 | 18767 | second, and so on |

**`:8765` is reserved for an installed deckd** — the NixOS/home-manager
service, the macOS app, the Linux tarball. Dev daemons start at `:8865`
(prod + 100) so a machine running deckd for real can develop on it too
without either side moving.

The primary prefers offset 0 and normally needs no `.env` at all. It does
**not** own offset 0 though: if something already holds one of its ports,
`worktree-adopt` moves the primary to a free offset like any other checkout,
and says so. Delete its `.env` and re-adopt to move back once the port frees
up.

An offset is only free when *all four* of its ports are, so a stray process on
one port pushes the whole group along rather than producing a half-working
checkout.

`.env` is loaded by every recipe, so `just dev`, `just status`, `just kill`,
`just smoke`, and `just test-all` all target the current checkout — including
the e2e and smoke ports, so two checkouts can run `just test-all` at once. An
explicit variable still wins for a one-off: `DECKD_PORT=9000 just dev`.

### Running dev alongside an installed deckd

A machine can run an installed deckd service (systemd/launchd/home-manager)
and any number of dev instances at once. What's isolated, and what isn't:

**Isolated, no action needed.** Decks — the service reads
`~/.config/deckd/decks`, dev checkouts read their own `./decks`, so an
editor save in a dev instance can't touch the service's. Client state — each
port is a distinct browser origin, so every instance gets its own PWA storage
and service worker. The password file (`~/.config/deckd/password`) *is*
shared, which is a convenience rather than a conflict: one password opens
every instance.

**Handled by the offsets.** Ports, including the primary checkout, per above.

**Not isolated, and can't be.** These act on shared session state, so every
running daemon competes:

- **Input injection.** Each daemon opens its own uinput device (all named
  `deckd`) and injects into whatever window currently has focus. Press a
  button on the service's client and on a dev client and the target app
  receives both.
- **MPRIS transport and `dbus:` actions.** Same story — they drive the
  session's real players and services.
- **KDE focus (`org.deckd.Focus`).** On KDE the *daemon* owns the bus name,
  and it requests it with `NameFlag.REPLACE_EXISTING` — so the last daemon to
  start silently takes focus pushes away from every other one, including the
  installed service. GNOME is unaffected: there the Shell extension owns the
  name and daemons only call it, so any number coexist.

In practice: run as many daemons as you like, but only drive *one* client at a
time, and on KDE expect focus-dependent behaviour to follow the most recently
started daemon.

### Toolchain: shared env, per-worktree venv

A worktree has no `.flox/` of its own, and direnv's stdlib `use flox` requires
a local one — so the generated `.envrc` calls `flox activate -d <primary>`
directly. flox leaves `$PWD` alone, so the toolchain resolves from the primary
while this worktree's own `.venv` is the one that gets used. That split is
deliberate and load-bearing:

- **Toolchain is shared** (python, node) — nothing to rebuild per worktree.
- **The venv is not.** An editable install bakes an absolute path into the
  venv, so a shared venv would silently point `deckd` at whichever worktree
  installed last.

The manifest's `[profile]` hook is what exports `$PWD/.venv/bin`, but flox
only sources it for an **interactive** shell — direnv's non-interactive env
dump never carries it. So the generated `.envrc` adds `.venv/bin` to `PATH`
(and exports `VIRTUAL_ENV`) itself. Without that, `just dev-daemon` and the
`deckctl` recipes fail with `deckd-dev: command not found` in an activated
worktree, even though `.venv/bin/deckd-dev` exists. If you hand-edit `.envrc`,
keep that block.

Caveats that remain:

- **`just install-service` should only be run from your main checkout.** It
  writes the literal `$(pwd)` into the systemd unit / launchd plist; from a
  feature worktree it pins the service to a checkout that will be removed.
- **Live MPRIS / focus smoke tests** (`just smoke-mpris`, `just smoke-focus`)
  hit the real session bus, so two worktrees can't run them at once.

## Verification ladder

Run these in order. Each step must pass before the next.

| Step | Command | What it verifies |
|---|---|---|
| 1. Python typecheck | `pyright daemon` | Type correctness of the daemon |
| 2. Python tests | `pytest` (or `just test`) | Full unit + integration test suite, including the protocol drift guard |
| 3. Focus-wire contracts | `node scripts/test_focus_wire_shape.mjs && node scripts/test_kwin_focus_bridge.mjs` | GNOME + KWin producers agree on the window-JSON shape and the daemon parser reconciles it (pure, no compositor) |
| 4. TypeScript compile | `cd client && npx tsc --noEmit` | Type correctness of the client |
| 5. Client unit tests | `cd client && npm run test:unit` | Vitest unit tests |
| 6. Client E2E tests | `cd client && npm run test:e2e` | Playwright browser tests (boots daemon) |
| 7. Smoke test | `just smoke` | End-to-end: boots daemon, connects WS, fires all action primitives against a stable fixture (`scripts/smoke_fixtures/`) |
| 8. Client lint | `cd client && npm run lint` | ESLint |

Steps 1, 3, and 4 are cheap gates. Always run at least steps 1–4 before considering changes complete.

One-command reproduction of CI locally: `just test-all` runs the whole ladder in order, with the same per-step headers CI emits so failures identify the subsystem and how to re-run. CI runs the same steps, with the same numbers, split across three parallel jobs in `.github/workflows/ci.yml` (`python`, `client`, `e2e`) and installs with `npm ci` for a lockfile-exact tree; the Nix, 3.12 and `layout-e2e` jobs, and the PR-only, path-filtered macOS job in `.github/workflows/ci-macos.yml`, are CI-only (run `just nix-check` for the Nix one; `just layout-e2e` runs the layout one on a Linux box with sudo). `tests/test_ci_ladder_parity.py` fails the build if the two ladders drift.

Nix packaging has its own ladder entry: `just nix-check` (or `nix flake check -L`) builds `packages.deckd` and the watcher bundles, evaluates the NixOS and home-manager modules against dummy configs (`nix/tests/modules.nix`), unit-tests the activation scripts in a sandbox (`nix/tests/scripts.nix`), and boots the packaged daemon on loopback to check `/health`, the bundled client, and the bundled decks (`nix/tests/smoke.nix`).

**Python version policy.** The declared floor is 3.11 (`requires-python`): the main ladder runs on 3.11 and local dev venvs use it. The Nix package ships 3.12 because nixos-unstable's 3.11 package set can no longer build the dependency closure, so CI carries a separate 3.12 job (pytest + smoke) to cover the interpreter Nix users actually run. Don't add a third version without a reason recorded here.

Host-safe modes: `just smoke` boots the daemon against `scripts/smoke_fixtures/` — no real desktop, no real input devices, no media player required. The `scripts/no-evdev/` shim (used by `client/e2e`) replaces the uinput sink with a logging-only one when the host can't open `/dev/uinput`. The macOS CI job runs the platform-parity + macOS-backend tests only, which read PyObjC capability flags and never require a live desktop or input device.

Some behaviour sits **above** this ladder — it can only be confirmed by a human on real hardware / a live session (e.g. actual `uinput` injection, focus-watching on a real desktop). When a change is merged but this is its only remaining gate, label the issue `human-verification-required` and keep it open until a human signs off. See [docs/agents/triage-labels.md](agents/triage-labels.md#verification-state-repo-extension).

The full picture — what each layer covers, what it fakes, and the planned
desktop-integration tier that would automate parts of the human step — is in
[docs/TESTING.md](TESTING.md).
