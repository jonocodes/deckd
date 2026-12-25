# deckd — common commands

# `just worktree-adopt` writes each worktree's ports into a gitignored ./.env.
# An explicit env var still wins: `DECKD_PORT=9000 just dev`.
set dotenv-load := true

[doc("List recipes")]
default:
    @just --list

# aarch64 has no evdev-binary wheel, so python-evdev is source-built; that needs a
# C compiler (flox provides gcc). If it fails, uinput injection no-ops.
[doc("Linux dev setup: venv with the uinput and dbus extras, plus client deps")]
setup-linux:
    #!/usr/bin/env bash
    set -euo pipefail
    # See setup-macos: skip venv creation when flox (or any activation)
    # already owns one, or the empty ./.venv shadows it everywhere.
    if [ -z "${VIRTUAL_ENV:-}" ]; then
        uv venv --python 3.11 --allow-existing
    fi
    if [ "$(uname -m)" = x86_64 ]; then
        uv pip install -e ".[dev,uinput,dbus]"
    else
        echo "note: $(uname -m) has no evdev-binary wheel; source-building python-evdev." >&2
        uv pip install -e ".[dev,dbus]"
        PYTHON="${VIRTUAL_ENV:-.venv}/bin/python" bash scripts/install_evdev_source.sh \
            || echo "warn: evdev source build failed; uinput key injection will no-op." >&2
    fi
    cd client && npm install

# No [dbus] extra: macOS has no session bus.
[doc("macOS dev setup: venv with the macos extra, plus client deps")]
setup-macos:
    #!/usr/bin/env bash
    set -euo pipefail
    # Under flox the env already exists ($FLOX_ENV_CACHE/python) and
    # `uv pip install` targets it. Creating ./.venv anyway leaves an empty
    # venv that shadows the real one: it lands first on test-all's PATH,
    # pyright picks it over --pythonpath, and playwright boots
    # .venv/bin/deckd. So only create one when nothing is active.
    if [ -z "${VIRTUAL_ENV:-}" ]; then
        uv venv --python 3.11 --allow-existing
    fi
    uv pip install -e ".[dev,macos]"
    cd client && npm install

# flox users don't need this: `flox activate` owns the venv.
[doc("Dev setup for this OS (setup-linux or setup-macos)")]
setup:
    @if [ "$(uname)" = Darwin ]; then \
        just setup-macos; \
    else \
        just setup-linux; \
    fi

[doc("Run the daemon on DECKD_PORT, serving the built client")]
run-daemon:
    VLC_HTTP_PASSWORD=dummy deckd --port {{DECKD_PORT}} --decks-dir decks --client-dist client/dist --verbose

# The password still gates every non-localhost connection.
[doc("Run the daemon on all interfaces, without a built client")]
run-daemon-lan:
    VLC_HTTP_PASSWORD=dummy deckd --bind 0.0.0.0 --port {{DECKD_PORT}} --decks-dir decks --verbose

# Default ports, and the knobs that let worktrees coexist. `just worktree-adopt`
# writes all four into a per-checkout ./.env (loaded above); set them by hand
# for a one-off. DECKD_E2E_PORT and DECKD_SMOKE_PORT move the two throwaway
# test daemons, so two worktrees can run `just test-all` at the same time.
DECKD_PORT := env_var_or_default("DECKD_PORT", "8865")
VITE_PORT := env_var_or_default("VITE_PORT", "5173")
DECKD_E2E_PORT := env_var_or_default("DECKD_E2E_PORT", "8975")
DECKD_SMOKE_PORT := env_var_or_default("DECKD_SMOKE_PORT", "18765")

# Honours DECKD_PORT / VITE_PORT, so it leaves other worktrees' processes alone.
[doc("Stop this worktree's daemon and Vite dev server")]
kill:
    #!/usr/bin/env bash
    set -uo pipefail
    for port in {{DECKD_PORT}} {{VITE_PORT}}; do
        pids=$(lsof -ti "tcp:$port" 2>/dev/null || true)
        if [ -z "$pids" ]; then
            echo ":$port already free"
            continue
        fi
        echo "killing :$port -> $pids"
        kill $pids 2>/dev/null || true
        sleep 0.3
        pids=$(lsof -ti "tcp:$port" 2>/dev/null || true)
        if [ -n "$pids" ]; then
            echo "  still alive, SIGKILL -> $pids"
            kill -9 $pids 2>/dev/null || true
        fi
    done

# Ctrl+C, or either process exiting, stops both.
[doc("Daemon (LAN, restart on edit) + Vite over Tailscale HTTPS")]
dev:
    #!/usr/bin/env bash
    set -uo pipefail
    echo "deckd on :{{DECKD_PORT}}, vite on :{{VITE_PORT}}"
    # kill 0 targets this script's process group, so Ctrl+C tears down both
    # `just` children AND their grandchildren (deckd, node/vite) — no orphans
    # left holding :{{DECKD_PORT}} / :{{VITE_PORT}}.
    trap 'kill 0' EXIT
    just dev-daemon-lan &
    just dev-client-tailscale &
    # Fall through (and via the trap, stop the sibling) the moment either exits.
    wait -n

# TODO: consider replacing this with overmind/hivemind
[doc("Daemon (LAN, restart on edit) + Vite over plain HTTP")]
dev-lan:
    #!/usr/bin/env bash
    set -uo pipefail
    echo "deckd on :{{DECKD_PORT}}, vite on :{{VITE_PORT}}"
    trap 'kill 0' EXIT
    just dev-daemon-lan &
    just dev-client-lan &
    wait -n

# Deck YAML hot-reloads without this; it only matters when editing Python.
[doc("Run the daemon under a supervisor that restarts it when Python changes")]
dev-daemon:
    VLC_HTTP_PASSWORD=dummy deckd-dev --port {{DECKD_PORT}} --verbose

# deckd-dev forwards unknown args (--bind, --port, --verbose) to deckd.
[doc("dev-daemon, bound to all interfaces")]
dev-daemon-lan:
    VLC_HTTP_PASSWORD=dummy deckd-dev --bind 0.0.0.0 --port {{DECKD_PORT}} --verbose

# With VITE_PORT overridden, --strictPort is dropped so Vite can fall through to a free port.
[doc("Vite dev server on the LAN, proxying to the dev daemon")]
dev-client-lan:
    #!/usr/bin/env bash
    set -euo pipefail
    port_flag="--port {{VITE_PORT}} --strictPort"
    if [ "{{VITE_PORT}}" != "5173" ]; then
        echo "vite on :{{VITE_PORT}} (DECKD_UPSTREAM=http://127.0.0.1:{{DECKD_PORT}})"
        port_flag="--port {{VITE_PORT}}"
    else
        echo "vite on :{{VITE_PORT}}"
    fi
    cd client && DECKD_UPSTREAM="http://127.0.0.1:{{DECKD_PORT}}" npm run dev -- --host 0.0.0.0 $port_flag

# Chrome only offers PWA install in a secure context. The cert is cached in
# client/.tls (gitignored). --strictPort is dropped when VITE_PORT is overridden.
[doc("Vite dev server over HTTPS with a Tailscale cert (PWA install)")]
dev-client-tailscale:
    #!/usr/bin/env bash
    set -euo pipefail
    ts() { local cmd="tailscale"; for c in tailscale /Applications/Tailscale.app/Contents/MacOS/Tailscale; do if command -v "$c" &>/dev/null; then cmd="$c"; break; fi; done; if ! command -v "$cmd" &>/dev/null; then echo "tailscale CLI not found. Install Tailscale or symlink it:" >&2; echo "  sudo ln -s /Applications/Tailscale.app/Contents/MacOS/Tailscale /usr/local/bin/tailscale" >&2; exit 1; fi; echo "$cmd"; }
    ts="$(ts)"
    host="$("$ts" status --self --json | jq -r .Self.DNSName | sed 's:\.$::')"
    tls="client/.tls"
    mkdir -p "$tls"
    if [ ! -f "$tls/$host.crt" ] || [ ! -f "$tls/$host.key" ]; then
      echo "Provisioning tailscale cert for $host in $tls/ (requires sudo)..."
      (cd "$tls" && sudo "$ts" cert "$host" && sudo chown "$USER" "$host.crt" "$host.key")
    fi
    echo "-> https://$host:{{VITE_PORT}}/"
    port_flag="--port {{VITE_PORT}} --strictPort"
    if [ "{{VITE_PORT}}" != "5173" ]; then
        port_flag="--port {{VITE_PORT}}"
    fi
    cd client && DECKD_TLS_DIR="./.tls" DECKD_TLS_HOST="$host" DECKD_UPSTREAM="http://127.0.0.1:{{DECKD_PORT}}" npm run dev -- --host 0.0.0.0 $port_flag

[doc("Build the client into client/dist/")]
build-client:
    cd client && npm run build

[doc("Assemble the GitHub Pages site into _site/deckd/, as CI deploys it")]
build-pages:
    scripts/build_pages.sh _site/deckd

[doc("Run the Ladle component explorer")]
ladle:
    cd client && npm run ladle

# The shot list is in client/src/Screenshots.tsx.
[doc("Take phone-framed screenshots of the demo decks into docs/screenshots/")]
screenshots:
    cd client && node screenshots.mjs

# SKIP_LADLE=1 skips the slow Ladle build; PAGES_HOST=0.0.0.0 serves it to other devices.
[doc("Build and serve the GitHub Pages site on :5290")]
pages:
    #!/usr/bin/env bash
    set -euo pipefail
    scripts/build_pages.sh _site/deckd
    host="${PAGES_HOST:-127.0.0.1}"
    [ "$host" = 0.0.0.0 ] && shown="$(hostname)" || shown="$host"
    echo "Pages preview: http://$shown:5290/deckd/  (demo: /deckd/demo/)"
    node scripts/serve_pages.mjs _site 5290 "$host"

# Served over http because browsers won't let a file:// page frame localhost.
[doc("Preview the homepage mockups (docs/mockups/homepage)")]
mockups:
    #!/usr/bin/env bash
    set -uo pipefail
    trap 'kill 0' EXIT
    (cd client && npx vite dev --port 5288 --strictPort --host 127.0.0.1) &
    uv run --no-sync python -m http.server 5289 --bind 127.0.0.1 --directory . >/dev/null 2>&1 &
    echo "homepage mockups: http://127.0.0.1:5289/docs/mockups/homepage/b-desk.html (also a-notebook.html, c-press.html)"
    wait -n

# Uses the e2e Chromium, so client/node_modules must be installed. The .icns
# step needs macOS (iconutil) and is skipped elsewhere.
[doc("Regenerate all app icons from client/public/icon.svg")]
icons:
    #!/usr/bin/env bash
    set -euo pipefail
    cd client && node render-icons.mjs
    cd ..
    if command -v iconutil >/dev/null 2>&1; then
        iconutil -c icns build/deckd.iconset -o packaging/macos/deckd.icns
        echo "Wrote packaging/macos/deckd.icns"
    else
        echo "iconutil not found (not macOS); skipped .icns, PNGs are up to date."
    fi

# tests/test_ci_ladder_parity.py keeps this and ci.yml in lockstep. CI's macOS,
# Nix and 3.12 jobs have no local twin (`just nix-check` covers Nix).
[doc("Full verification ladder: the same steps, in the same order, as CI's ubuntu test job")]
test-all:
    #!/usr/bin/env bash
    set -euo pipefail
    # Only prepend ./.venv when it's the real env — under flox it either
    # doesn't exist or (historically) is an empty shell that shadows the
    # active interpreter and breaks every step below.
    if [ -x .venv/bin/python ]; then
        export PATH="$PWD/.venv/bin:$PATH"
    fi
    # On failure, name the step that broke. STEP is reassigned before every step.
    STEP=""
    trap 'code=$?; if [ -n "${STEP:-}" ]; then echo "" >&2; echo "FAILED: $STEP (exit $code)" >&2; echo "Fix the failure above, then re-run: just test-all" >&2; fi; exit $code' ERR
    STEP="1/8  pyright daemon"; echo "== $STEP =="
    # --pythonpath resolves imports against whichever env is active
    # (flox cache or ./.venv); see [tool.pyright] in pyproject.toml.
    pyright --pythonpath "$(command -v python)" daemon
    STEP="2/8  pytest"; echo "== $STEP =="
    pytest
    # Keep the ladder a superset of `just test`, which runs these too.
    STEP="3/8  focus-wire contracts"; echo "== $STEP =="
    node scripts/test_focus_wire_shape.mjs
    node scripts/test_kwin_focus_bridge.mjs
    STEP="4/8  tsc --noEmit"; echo "== $STEP =="
    (cd client && npx tsc --noEmit)
    STEP="5/8  vitest unit"; echo "== $STEP =="
    (cd client && npm run test:unit)
    STEP="6/8  playwright e2e"; echo "== $STEP =="
    # Build the client before e2e — playwright serves client/dist, so
    # any TypeScript change in client/src must be bundled for the
    # browser to pick it up. The build lives in this step (not the vitest
    # one) so a bundling failure is attributed to e2e, matching CI.
    (cd client && npm run build)
    (cd client && npm run test:e2e)
    STEP="7/8  smoke"; echo "== $STEP =="
    just smoke
    STEP="8/8  eslint"; echo "== $STEP =="
    (cd client && npm run lint)

[doc("Python tests plus the focus-wire contracts")]
test:
    pytest
    node scripts/test_focus_wire_shape.mjs
    node scripts/test_kwin_focus_bridge.mjs

[doc("Fail if client/src/protocol.generated.ts is out of date")]
check-protocol:
    python scripts/codegen_protocol_ts.py --check --out client/src/protocol.generated.ts

[doc("Regenerate the TypeScript wire types from daemon/deckd/protocol.py")]
gen-protocol:
    python scripts/codegen_protocol_ts.py --out client/src/protocol.generated.ts

[doc("Run the GNOME + KDE focus JSON contracts")]
test-focus-wire:
    node scripts/test_focus_wire_shape.mjs
    node scripts/test_kwin_focus_bridge.mjs

[doc("Live-bus MPRIS smoke test (needs a desktop session bus; not in CI)")]
smoke-mpris:
    "${VIRTUAL_ENV:-.venv}/bin/python" scripts/smoke_mpris_live.py

# A real Linux browser in a container, so no Linux desktop is needed. Art
# files land in .mpris-capture/.
[doc("Play a URL in Firefox or Chromium and print the MPRIS metadata it exports (needs podman or docker)")]
capture-mpris url browser="firefox" seconds="60":
    #!/usr/bin/env bash
    set -euo pipefail
    engine=$(command -v podman || command -v docker) || { echo "needs podman or docker" >&2; exit 1; }
    "$engine" build -q -t deckd-mpris-capture scripts/mpris-capture >/dev/null
    mkdir -p .mpris-capture
    "$engine" run --rm --shm-size=1g -v "$PWD/.mpris-capture:/out" \
        deckd-mpris-capture "{{browser}}" "{{url}}" "{{seconds}}"

# Catches extension/compositor drift that daemon-side mocks can't. Skips when
# org.deckd.Focus isn't on the bus.
[doc("Live-bus GNOME focus smoke test (needs the focus extension; not in CI)")]
smoke-focus:
    "${VIRTUAL_ENV:-.venv}/bin/python" scripts/smoke_focus_live.py

# The e2e daemon's uinput sink is shadowed, so keystrokes are logged, not injected.
[doc("Client tests: Vitest, then Playwright e2e")]
test-client:
    cd client && npm run test:unit
    cd client && npm run test:e2e

# Uses a fixture deck (scripts/smoke_fixtures/) so deck edits can't break CI;
# --decks-dir points it elsewhere.
[doc("Boot the daemon in-process and fire every action primitive")]
smoke:
    DECKD_SMOKE_PORT={{DECKD_SMOKE_PORT}} python -u scripts/smoke.py

[doc("Check whether this shell can create a uinput device")]
check-uinput:
    python -u scripts/check_uinput.py

[doc("Install and enable the GNOME Shell focus extension")]
install-focus-extension:
    tmpdir="$(mktemp -d)"; gnome-extensions pack -f -o "$tmpdir" packaging/gnome-shell/deckd-focus@local; gnome-extensions install --force --print-uuid "$tmpdir/deckd-focus@local.shell-extension.zip"; rm -rf "$tmpdir"; if gnome-extensions list | grep -qx deckd-focus@local; then gnome-extensions enable deckd-focus@local; else echo "Installed deckd-focus@local. Log out/in, then run: gnome-extensions enable deckd-focus@local"; fi

# Re-run to reload the script, e.g. after editing main.js.
# Needs kpackagetool6, kwriteconfig6 and qdbus6.
[doc("Install and enable the KWin focus script (KDE Plasma Wayland)")]
install-focus-kwin:
    #!/usr/bin/env bash
    set -euo pipefail
    pkg="packaging/kwin-script/deckd-focus"
    script_id="deckd-focus"
    script_path="$HOME/.local/share/kwin/scripts/${script_id}/contents/code/main.js"
    # 1. Install (or upgrade) the KWin script package into the user dir.
    #    -u fails on a first run ("Plugin deckd-focus is not installed"),
    #    so install first and fall back to upgrade when it already exists.
    kpackagetool6 --type=KWin/Script -i "$pkg" 2>/dev/null \
        || kpackagetool6 --type=KWin/Script -u "$pkg"
    # 2. Persist enable across relogins (kwinrc [Plugins] deckd-focusEnabled=true).
    kwriteconfig6 --file kwinrc --group Plugins --key "${script_id}Enabled" true
    # 3. Apply kwinrc changes so a KWin restart picks the script up automatically.
    qdbus org.kde.KWin /KWin org.kde.KWin.reconfigure >/dev/null
    # 4. Hot-start: unload any in-process copy so we never get duplicate
    #    handlers, then loadScript fires the script's initial
    #    push(workspace.activeWindow) against the running daemon's
    #    org.deckd.Focus cache.
    qdbus org.kde.KWin /Scripting org.kde.kwin.Scripting.unloadScript "${script_id}" >/dev/null 2>&1 || true
    qdbus org.kde.KWin /Scripting org.kde.kwin.Scripting.loadScript "${script_path}" "${script_id}" >/dev/null
    echo "deckd-focus KWin script installed, enabled, and hot-started."
    echo "Run 'just watch-focus' to confirm focus events land."

# Run `just setup`, `just build-client` and install the focus watcher first.
[doc("Install deckd as a per-user login service (systemd or launchd)")]
install-service:
    #!/usr/bin/env bash
    set -euo pipefail
    project_dir="$(pwd)"
    if [ "$(uname)" = "Darwin" ]; then
        dest="$HOME/Library/LaunchAgents/com.deckd.daemon.plist"
        sed "s|@PROJECT_DIR@|${project_dir}|g" packaging/launchd/com.deckd.daemon.plist > "$dest"
        launchctl unload "$dest" 2>/dev/null || true
        launchctl load "$dest"
        echo "com.deckd.daemon LaunchAgent installed and loaded. Logs: tail -f ${project_dir}/deckd.log"
    else
        dest_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
        mkdir -p "$dest_dir"
        sed "s|@PROJECT_DIR@|${project_dir}|g" packaging/systemd/deckd.service > "$dest_dir/deckd.service"
        systemctl --user daemon-reload
        systemctl --user enable --now deckd.service
        echo "deckd.service installed and started. Logs: journalctl --user -u deckd -f"
        echo "Optional: 'sudo loginctl enable-linger $USER' keeps it running when you're logged out."
    fi

[doc("Print active app/window changes")]
watch-focus:
    python -u scripts/watch_focus.py

[doc("Print the active app/window once")]
watch-focus-once:
    python -u scripts/watch_focus.py --once

# status, diag, decks and metrics target DECKD_PORT (this checkout, :8865).
# deckctl's own default, :8765, is an installed deckd: `DECKD_PORT=8765 just status`.
[doc("deckctl status against this checkout's daemon")]
status:
    deckctl --port {{DECKD_PORT}} status

[doc("deckctl diag: what the daemon believes about its own state")]
diag:
    #!/usr/bin/env bash
    set -euo pipefail
    deckctl --port {{DECKD_PORT}} diag

[doc("deckctl decks: loaded decks and widget summaries")]
decks:
    #!/usr/bin/env bash
    set -euo pipefail
    deckctl --port {{DECKD_PORT}} decks

[doc("deckctl metrics: the Prometheus scrape")]
metrics:
    #!/usr/bin/env bash
    set -euo pipefail
    deckctl --port {{DECKD_PORT}} metrics

[doc("Print the version (CalVer from the git tag; ADR-0013)")]
version:
    @python -m setuptools_scm 2>/dev/null \
        || python -c 'import sys; sys.path.insert(0, "daemon"); import deckd; print(deckd.__version__)'

[doc("Tag up-to-date main as the next CalVer version and push it (asks first)")]
release:
    #!/usr/bin/env bash
    set -euo pipefail
    git fetch --quiet --tags origin main
    [ -z "$(git status --porcelain)" ] || { echo "working tree is not clean" >&2; exit 1; }
    [ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] \
        || { echo "HEAD is not origin/main; check out an up-to-date main first" >&2; exit 1; }
    tag="$(python scripts/next_version.py)"
    echo "Next release: $tag"
    echo "At commit:    $(git log -1 --format='%h %s')"
    read -r -p "Tag and push $tag? [y/N] " answer
    case "$answer" in y|Y) ;; *) echo "aborted"; exit 1 ;; esac
    git tag -a "$tag" -m "deckd $tag"
    git push origin "$tag"
    echo "Pushed $tag. Release runs: gh run list --branch $tag"

# Ad-hoc signed unless DECKD_CODESIGN_IDENTITY is set; never notarized.
[doc("Build dist/deckd.app (macOS only)")]
build-macos-app:
    #!/usr/bin/env bash
    set -euo pipefail
    if [ "$(uname)" != "Darwin" ]; then
        echo "build-macos-app needs macOS; a .app can't be built on $(uname)." >&2
        exit 1
    fi
    # `uv pip install` targets $VIRTUAL_ENV, else ./.venv, and that env's bin
    # dir isn't necessarily on PATH (e.g. a shell without direnv), so run
    # PyInstaller from there rather than trusting PATH.
    venv_bin="${VIRTUAL_ENV:-$PWD/.venv}/bin"
    if command -v pyinstaller >/dev/null 2>&1; then
        pyinstaller="$(command -v pyinstaller)"
    else
        if [ ! -x "$venv_bin/pyinstaller" ]; then
            echo "installing PyInstaller ([packaging] extra)..."
            uv pip install -e ".[packaging]"
        fi
        pyinstaller="$venv_bin/pyinstaller"
    fi
    if [ ! -f client/dist/index.html ]; then
        echo "client/dist missing; building client..."
        just build-client
    fi
    "$pyinstaller" --noconfirm --clean packaging/macos/deckd.spec
    # Re-sign with the stable certificate when DECKD_CODESIGN_IDENTITY is set,
    # so macOS permission grants survive upgrades; otherwise stay ad-hoc.
    packaging/macos/signing/sign-app.sh dist/deckd.app
    if [ -n "${DECKD_CODESIGN_IDENTITY:-}" ]; then
        echo "Built dist/deckd.app (self-signed, not notarized)."
    else
        echo "Built dist/deckd.app (ad-hoc signed, not notarized)."
    fi

# DECKD_VERSION names the artifact; otherwise pyproject's version does.
[doc("Wrap dist/deckd.app in a DMG")]
build-macos-dmg: build-macos-app
    #!/usr/bin/env bash
    set -euo pipefail
    version="${DECKD_VERSION:-$(just version)}"
    stage="$(mktemp -d)"
    trap 'rm -rf "$stage"' EXIT
    cp -R dist/deckd.app "$stage/"
    ln -s /Applications "$stage/Applications"
    hdiutil create -volname "deckd ${version}" -srcfolder "$stage" \
        -ov -format UDZO "dist/deckd-${version}.dmg"
    echo "Built dist/deckd-${version}.dmg"

# Destructive (replaces /Applications/deckd.app, resets deckd's System Events
# grant), hence --yes. Your terminal needs Accessibility + Screen Recording, and
# deckd its System Events grant. CI runs the same script on every release
# (release-macos.yml `test-app`).
# End-to-end test of a DMG on this Mac: install, click through the real menu, upgrade, screenshot.
test-macos-app dmg="" out="dist/test-app":
    #!/usr/bin/env bash
    set -euo pipefail
    dmg="{{ dmg }}"
    [ -n "$dmg" ] || dmg="$(ls -t dist/deckd-*.dmg | head -1)"
    packaging/macos/test/test-app.sh --yes "$dmg" "{{ out }}"

# Freeze the daemon + client into dist/deckd/ (a PyInstaller onedir tree) —
# the payload both Linux artifacts wrap. Installs the [uinput,dbus,packaging]
# extras on demand and builds the client first if it's missing. Shared by
# build-linux-appimage and build-linux-tarball; `just` runs it once per
# invocation even when both are asked for.
_linux-payload:
    #!/usr/bin/env bash
    set -euo pipefail
    if [ "$(uname)" != "Linux" ]; then
        echo "the Linux artifacts need Linux; they can't be built on $(uname)." >&2
        exit 1
    fi
    arch="$(uname -m)"
    if ! command -v pyinstaller >/dev/null 2>&1; then
        echo "installing packaging deps..."
        uv pip install -e ".[uinput,dbus,packaging]"
    fi
    if [ "$arch" != "x86_64" ]; then
        echo "note: $arch has no evdev-binary wheel; ensuring a source build." >&2
        PYTHON="$(command -v python)" bash scripts/install_evdev_source.sh \
            || echo "warn: evdev source build failed; key injection will no-op." >&2
    fi
    if [ ! -f client/dist/index.html ]; then
        echo "client/dist missing; building client..."
        just build-client
    fi
    pyinstaller --noconfirm --clean packaging/linux/deckd.spec

# Copy the system-integration assets into DEST: the udev rule, the GNOME/KWin
# focus watchers, the app icon, and the install helper itself. The one layout
# the helper reads, whether it comes from an AppImage, a tarball, or a checkout.
_stage-linux-integration dest:
    #!/usr/bin/env bash
    set -euo pipefail
    d="{{dest}}"
    [ -f client/public/icon-512.png ] \
        || { echo "missing client/public/icon-512.png; run: just icons" >&2; exit 1; }
    mkdir -p "$d/gnome-shell" "$d/kwin-script"
    cp packaging/udev/70-deckd-uinput.rules "$d/"
    cp -R packaging/gnome-shell/deckd-focus@local "$d/gnome-shell/"
    cp -R packaging/kwin-script/deckd-focus "$d/kwin-script/"
    cp packaging/linux/install-system-integration.sh "$d/"
    cp client/public/icon-512.png "$d/deckd.png"

[doc("Build the Linux AppImage (Linux only)")]
build-linux-appimage: _linux-payload
    #!/usr/bin/env bash
    set -euo pipefail
    arch="$(uname -m)"
    version="${DECKD_VERSION:-$(just version)}"
    work="$(mktemp -d)"
    trap 'rm -rf "$work"' EXIT
    appdir="$work/deckd.AppDir"
    mkdir -p "$appdir/usr/bin"
    cp -R dist/deckd/. "$appdir/usr/bin/"
    just _stage-linux-integration "$appdir/usr/share/deckd/integration"
    cp packaging/linux/appimage/AppRun "$appdir/AppRun"
    chmod +x "$appdir/AppRun"
    cp packaging/linux/appimage/deckd.desktop "$appdir/"
    # Icons: the committed PNGs are the single source of truth (regenerate with
    # `just icons`). appimagetool turns the root deckd.png into .DirIcon, and the
    # hicolor copies let desktop integration resolve the .desktop's Icon=deckd.
    cp client/public/icon-512.png "$appdir/deckd.png"
    for size in 192 512; do
        mkdir -p "$appdir/usr/share/icons/hicolor/${size}x${size}/apps"
        cp "client/public/icon-${size}.png" \
            "$appdir/usr/share/icons/hicolor/${size}x${size}/apps/deckd.png"
    done

    tooling="${XDG_CACHE_HOME:-$HOME/.cache}/deckd/appimagetool-${arch}.AppImage"
    if [ ! -x "$tooling" ]; then
        echo "fetching appimagetool (${arch})..."
        mkdir -p "$(dirname "$tooling")"
        curl -fsSL -o "$tooling" \
            "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-${arch}.AppImage"
        chmod +x "$tooling"
    fi
    # `latest` skips prereleases, so -rc builds are never offered as updates.
    repo="${DECKD_UPDATE_REPO:-${GITHUB_REPOSITORY:-jonocodes/deckd}}"
    updinfo="gh-releases-zsync|${repo%%/*}|${repo#*/}|latest|deckd-*-${arch}.AppImage.zsync"
    export ARCH="$arch"
    # appimagetool writes the .zsync into its working directory, not beside the output.
    out="deckd-${version}-${arch}.AppImage"
    (cd dist && APPIMAGE_EXTRACT_AND_RUN=1 "$tooling" -u "$updinfo" "$appdir" "$out")
    test -f "dist/$out.zsync" || { echo "appimagetool produced no dist/$out.zsync" >&2; exit 1; }
    cp packaging/linux/install-system-integration.sh dist/deckd-install-system-integration.sh
    echo "Built dist/$out (+ .zsync, dist/deckd-install-system-integration.sh)"

[doc("Build the Linux tarball (Linux only)")]
build-linux-tarball: _linux-payload
    #!/usr/bin/env bash
    set -euo pipefail
    arch="$(uname -m)"
    version="${DECKD_VERSION:-$(just version)}"
    name="deckd-${version}-${arch}"
    work="$(mktemp -d)"
    trap 'rm -rf "$work"' EXIT
    root="$work/$name"
    mkdir -p "$root/bin"
    cp -R dist/deckd/. "$root/bin/"
    just _stage-linux-integration "$root/share/deckd/integration"
    cp packaging/linux/install-system-integration.sh "$root/"
    cp packaging/linux/tarball/README.txt "$root/"
    tar -C "$work" -czf "dist/${name}.tar.gz" "$name"
    echo "Built dist/${name}.tar.gz"

[doc("Build the AppImage and tarball from one freeze")]
build-linux: build-linux-appimage build-linux-tarball

# glibc 2.28, so they run on Debian 10+ / Ubuntu 20.04+ / RHEL 8+. Needs podman or docker.
[doc("Release build: both Linux artifacts in a manylinux_2_28 container")]
build-linux-portable:
    #!/usr/bin/env bash
    set -euo pipefail
    [ -f client/dist/index.html ] || just build-client
    engine="$(command -v podman || command -v docker || true)"
    [ -n "$engine" ] || { echo "build-linux-portable needs podman or docker" >&2; exit 1; }
    # setuptools-scm reads the version from git inside the container
    # (ADR-0013). In a `git worktree` checkout, .git is a pointer into the main
    # checkout's git dir, so mount that too, at the same absolute path, and
    # the checkout at its own path so the pointer still resolves.
    mounts=(-v "$PWD:$PWD:Z")
    common="$(cd "$(git rev-parse --git-common-dir)" && pwd)"
    case "$common" in "$PWD"/*) ;; *) mounts+=(-v "$common:$common:z") ;; esac
    "$engine" run --rm "${mounts[@]}" -w "$PWD" -e DECKD_VERSION \
        -e DECKD_UPDATE_REPO -e GITHUB_REPOSITORY \
        "quay.io/pypa/manylinux_2_28_$(uname -m)" bash scripts/build_linux_manylinux.sh

# Needs podman or docker.
[doc("Boot the newest tarball on old and non-Debian distros")]
test-linux-floor *images:
    scripts/test_linux_floor.sh "$(ls -t dist/deckd-*-"$(uname -m)".tar.gz | head -n1)" {{images}}

# Extra args pass through (e.g. --desktop gnome, --uninstall).
[doc("Run the privileged integration helper from a checkout")]
install-system-integration *args:
    #!/usr/bin/env bash
    set -euo pipefail
    stage="$(mktemp -d)"
    trap 'rm -rf "$stage"' EXIT
    just _stage-linux-integration "$stage"
    sudo packaging/linux/install-system-integration.sh --assets "$stage" {{args}}

[doc("Run the Nix flake checks")]
nix-check:
    nix flake check -L

# --- Worktrees ------------------------------------------------------------
# Code needs nothing for `git worktree` (every path resolves from the file's
# own location). What a fresh checkout lacks is the gitignored scaffolding —
# .envrc, .venv, client/node_modules, TLS certs — plus a port assignment that
# doesn't collide with its siblings. See docs/ONBOARDING.md#worktrees-git-worktree.

# Idempotent, so it's also the repair command. --no-install skips dependencies;
# --force reassigns ports.
[doc("Make this worktree dev-ready: ports, env, dependencies")]
worktree-adopt *args:
    @bash scripts/worktree.sh adopt {{args}}

[doc("Diagnose why this worktree isn't working")]
worktree-doctor:
    @bash scripts/worktree.sh doctor

[doc("List worktrees with their ports and readiness")]
worktree-list:
    @bash scripts/worktree.sh list

# For a harness-created worktree, run worktree-adopt inside it instead.
[doc("Add a worktree at ../deckd-<branch> and adopt it")]
worktree-create branch *args:
    #!/usr/bin/env bash
    set -euo pipefail
    dir="$(cd "$(git rev-parse --show-toplevel)/.." && pwd)/deckd-{{branch}}"
    git worktree add -b "{{branch}}" "$dir"
    cd "$dir" && just worktree-adopt {{args}}
