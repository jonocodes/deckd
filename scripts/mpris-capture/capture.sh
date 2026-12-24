# Runs inside the container: plays a URL in a real browser and prints each new
# MPRIS metadata set it exports, copying any file:// art to /out.
set -u
browser=$1 url=$2 secs=$3

Xvfb :99 -screen 0 1280x800x24 >/dev/null 2>&1 &
export DISPLAY=:99
eval "$(dbus-launch --sh-syntax)"
# Browsers only export MPRIS for media that is actually audible.
pulseaudio --start --exit-idle-time=-1 >/dev/null 2>&1
pactl load-module module-null-sink >/dev/null
pactl set-default-sink null

profile=$(mktemp -d)
case $browser in
  firefox)
    printf '%s\n' 'user_pref("media.autoplay.default", 0);' \
      'user_pref("media.autoplay.blocking_policy", 0);' > "$profile/user.js"
    firefox-esr --version
    firefox-esr --no-remote --profile "$profile" "$url" >/dev/null 2>&1 &
    ;;
  chromium)
    chromium --version
    chromium --no-sandbox --no-first-run --user-data-dir="$profile" \
      --autoplay-policy=no-user-gesture-required "$url" >/dev/null 2>&1 &
    ;;
  *) echo "unknown browser: $browser (firefox or chromium)" >&2; exit 2 ;;
esac

end=$((SECONDS + secs)) seen=""
while [ $SECONDS -lt $end ]; do
  for player in $(playerctl -l 2>/dev/null); do
    metadata=$(playerctl -p "$player" metadata 2>/dev/null) || continue
    title=$(playerctl -p "$player" metadata xesam:title 2>/dev/null)
    art=$(playerctl -p "$player" metadata mpris:artUrl 2>/dev/null)
    case $seen in *"|$player|$title|$art|"*) continue ;; esac
    seen="$seen|$player|$title|$art|"
    echo "== t=${SECONDS}s"
    echo "$metadata"
    case $art in
      file://*)
        path=$(printf '%b' "$(printf '%s' "${art#file://}" | sed 's/%/\\x/g')")
        if [ -f "$path" ]; then
          copy="/out/${browser}-$(date +%s)-$(basename "$path")"
          cp "$path" "$copy"
          echo "art: $(file -b "$path") -> $(basename "$copy")"
        fi
        ;;
    esac
  done
  sleep 2
done
