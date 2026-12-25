#!/usr/bin/env bash
# Install the Python deps pinned in uv.lock, with the given extras.
#
# Usage:  scripts/sync_python.sh [--inexact] EXTRA...
#
# Targets the active venv ($VIRTUAL_ENV: flox, or a worktree's .envrc), else
# ./.venv (or $UV_PROJECT_ENVIRONMENT), created on Python ${UV_PYTHON:-3.11}.
# The sync is exact: packages outside the lock and the named extras are
# removed. --inexact keeps them, for build recipes that add an extra to a
# dev venv.
#
# aarch64 has no evdev-binary wheel, so the uinput extra builds python-evdev
# from source. Nix/flox has no /usr/include, so evdev's build is pointed at
# the compiler's kernel headers via CPATH. If the build still fails, the sync
# drops uinput and key injection no-ops, as on any machine without evdev.
set -euo pipefail

args=(--locked)
if [ "${1:-}" = --inexact ]; then
    args+=(--inexact)
    shift
fi
if [ -n "${VIRTUAL_ENV:-}" ]; then
    args+=(--active)
else
    args+=(--python "${UV_PYTHON:-3.11}")
fi

uv_sync() {
    local cmd=(uv sync "${args[@]}") e
    for e in "$@"; do cmd+=(--extra "$e"); done
    "${cmd[@]}"
}

builds_evdev=0
if [ "$(uname -s)" = Linux ] && [ "$(uname -m)" != x86_64 ]; then
    for e in "$@"; do [ "$e" = uinput ] && builds_evdev=1; done
fi
if [ "$builds_evdev" -eq 0 ]; then
    uv_sync "$@"
    exit
fi

echo "note: $(uname -m) has no evdev-binary wheel; source-building python-evdev." >&2
if command -v cc >/dev/null 2>&1; then
    for d in $(echo | cc -xc -E -v - 2>&1 \
            | sed -n '/#include <...> search starts/,/End of search/p' | grep '^ '); do
        if [ -f "$d/linux/uinput.h" ]; then
            export CPATH="$d${CPATH:+:$CPATH}"
            break
        fi
    done
fi
uv_sync "$@" && exit

echo "warn: python-evdev build failed (needs a C compiler and kernel headers);" \
    "syncing without the uinput extra, so key injection will no-op." >&2
rest=()
for e in "$@"; do [ "$e" = uinput ] || rest+=("$e"); done
uv_sync ${rest[@]+"${rest[@]}"}
