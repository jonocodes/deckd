#!/usr/bin/env bash
# Starts the desktop scripts/layout_e2e.py types into: a root Xorg with the
# dummy video driver and libinput, whose udev hotplug adopts deckd's uinput
# keyboard as it would real hardware. Xvfb can't stand in: it ignores evdev.
#
# Needs Linux and sudo: it loads uinput, grants you /dev/uinput and runs a
# root X server. While it runs, new "deckd" input devices are put on a seat of
# their own, so the test's keystrokes stay out of your desktop session and a
# deckd you already run is left alone. --apt installs the packages first
# (Debian/Ubuntu).
set -euo pipefail

[ "$(uname)" = Linux ] || { echo "layout-e2e needs Linux" >&2; exit 1; }
repo="$(cd "$(dirname "$0")/.." && pwd)"
display="${DECKD_LAYOUT_E2E_DISPLAY:-:57}"
seat=seat-deckd-e2e
rule=/run/udev/rules.d/99-deckd-layout-e2e.rules

if [ "${1:-}" = --apt ]; then
    sudo apt-get update -qq
    sudo apt-get install -y -qq --no-install-recommends \
        xserver-xorg-core xserver-xorg-video-dummy xserver-xorg-input-libinput \
        x11-xkb-utils x11-xserver-utils xinput xclip \
        gsettings-desktop-schemas libglib2.0-bin acl
fi

missing=()
for tool in Xorg setxkbmap xhost xinput xclip gsettings setfacl; do
    command -v "$tool" >/dev/null || missing+=("$tool")
done
if [ ${#missing[@]} -gt 0 ]; then
    echo "missing: ${missing[*]} (re-run with --apt on Debian/Ubuntu)" >&2
    exit 1
fi
python -c 'import tkinter, evdev' || { echo "python needs tkinter and the [uinput] extra" >&2; exit 1; }

work="$(mktemp -d)"
cleanup() {
    [ -f "$work/xorg.pid" ] && sudo kill "$(cat "$work/xorg.pid")" 2>/dev/null || true
    sudo rm -f "$rule" && sudo udevadm control --reload || true
    if [ -n "${DECKD_LAYOUT_E2E_KEEP:-}" ]; then echo "logs kept in $work"; else rm -rf "$work"; fi
}
trap cleanup EXIT

sudo modprobe uinput
sudo setfacl -m "u:$(id -un):rw" /dev/uinput
sudo mkdir -p "$(dirname "$rule")"
echo "SUBSYSTEM==\"input\", ATTRS{name}==\"deckd\", ENV{ID_SEAT}=\"$seat\"" | sudo tee "$rule" >/dev/null
sudo udevadm control --reload

# Every input device is ignored except deckd's, so the host's own keyboards
# can't type into the test and the test can't grab them.
cat > "$work/xorg.conf" <<'EOF'
Section "ServerFlags"
    Option "AutoAddDevices" "true"
    Option "DontVTSwitch" "true"
EndSection

Section "InputClass"
    Identifier "ignore everything"
    MatchDevicePath "/dev/input/event*"
    Option "Ignore" "true"
EndSection

Section "InputClass"
    Identifier "deckd"
    MatchProduct "deckd"
    MatchDevicePath "/dev/input/event*"
    Driver "libinput"
    Option "Ignore" "false"
EndSection

Section "Device"
    Identifier "dummy"
    Driver "dummy"
    VideoRam 16384
EndSection

Section "Screen"
    Identifier "screen"
    Device "dummy"
    DefaultDepth 24
    SubSection "Display"
        Depth 24
        Virtual 1024 768
    EndSubSection
EndSection
EOF

sudo sh -c 'echo $$ > "$1"; exec Xorg "$2" -config "$3" -logfile "$4" -seat "$5" -noreset -nolisten tcp -novtswitch' \
    sh "$work/xorg.pid" "$display" "$work/xorg.conf" "$work/Xorg.log" "$seat" >/dev/null 2>&1 &

for _ in $(seq 50); do
    sudo env DISPLAY="$display" xhost "+SI:localuser:$(id -un)" >/dev/null 2>&1 && break
    sleep 0.2
done
if ! DISPLAY="$display" xinput list >/dev/null 2>&1; then
    echo "Xorg did not come up on $display:" >&2
    sudo cat "$work/Xorg.log" >&2 || true
    exit 1
fi

status=0
DISPLAY="$display" LANG=C.UTF-8 python -u "$repo/scripts/layout_e2e.py" --workdir "$work" || status=$?
if [ "$status" -ne 0 ]; then
    echo "--- Xorg input log ---" >&2
    sudo grep -iE 'deckd|input|libinput|xkb' "$work/Xorg.log" | tail -40 >&2 || true
fi
exit "$status"
