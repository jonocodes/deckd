# MPRIS capability matrix — what each player really supports

> Research for the now-playing **expanded player** (progress / scrub, ±10 s,
> per-player volume, speed, richer metadata, capability gating, Raise).
> Compiled 2026-12-16. Five research passes, each re-checked against its cited
> source by an independent fact-checker. Coverage: Firefox, Chromium / Chrome,
> the streaming web apps deckd ships decks for, Spotify desktop, and VLC /
> mpv (mpv-mpris) / Rhythmbox. Most claims come from **reading the players'
> source** (searchfox, chromium.googlesource, upstream repos). The Firefox
> 162 row was also observed live (busctl, user's machine), and a hand test
> on 2026-12-16 checked Firefox + YouTube / Disney+, Chrome + YouTube,
> Spotify desktop and VLC through deckd (marked **verified 2026-12-16**
> below; see [Hand test 2026-12-16](#hand-test-2026-12-16)). Everything
> else still needs the manual checklist below before we rely on it.

## Bottom line

MPRIS is a spec most players only loosely follow. Many `Can*` flags are
**hard-coded `true`**, and several writable properties **accept a write and do
nothing**. So deckd should **gate each control on behaviour that is actually
observable, not on the `Can*` flags**:

| Control | Show / enable when | Don't trust |
|---|---|---|
| Progress line + scrubber | `mpris:length` > 0 — but keep the last length when the *same* track (trackid + title + url) re-sends its `Metadata` without one (#243) | `CanSeek` is always `true` on Firefox and mpv, even for live streams. A `Metadata` without a length on its own: Firefox + YouTube drops it after every seek |
| Position | Poll `Properties.Get(Position)`, which never emits a change signal. Extrapolate with `Rate` while `PlaybackStatus == Playing`, and resync on every `Seeked` | Treating `Rate` as the paused signal (Firefox reports 0 while paused, which is invalid). Treating `Seeked` as "the user seeked": it also fires on play/pause, rate change and track change. A `Position` of 0 while a dropped length is being carried (#243): Firefox reads 0 until a pause/play |
| **±10 s** | **Hidden without a length** (#244; same test as the scrubber's LIVE tag). Otherwise **`SetPosition(trackid, Position ± 10 s)`**, clamped to `[0, length]`, when length and position are known (a carried length and the extrapolated position count, #243). Fall back to `Seek(±10 s)` otherwise. Never send `Seek(0)` or a negative position | `Seek(offset)` alone: YouTube ignores the offset and steps **5 s × speed**; Chrome drops the offset; Firefox caps it at 10 s. `CanSeek` as the live-stream test. Disney+ in Firefox ignores MPRIS seeks entirely |
| Scrub | One `SetPosition` on release. Accept trackid typed `o` *or* `s` (Rhythmbox and Spotify send `s`) and always send it as `o`. With no usable trackid, `Seek` by the difference from a non-zero `Position` | Taking that difference from `Position` 0: old Spotify builds report 0 wherever they are, so the seek lands at position + target |
| Volume | Not a browser player (`firefox.*` / `chromium.*` bus names), and `Volume` is readable | Chrome: a constant 1.0, and writes are silently ignored. Firefox: a write-only shadow value starting at 1.0 that never reflects the page (see below) |
| Speed | `MinimumRate < MaximumRate`, both readable. Clamp to the range and never send 0 | Firefox (Min/Max "not supported", `Rate` write errors), Chrome (Min = Max = 1, writes ignored), Spotify (Min = Max = 1), Rhythmbox (fixed rate). **In practice only VLC and mpv get speed controls** (ranges verified live 2026-12-16 for Firefox, Chrome and Spotify) |
| Album / track no. | Non-empty `xesam:album`. `xesam:trackNumber` > 0 (also accept VLC's lower-case string `xesam:tracknumber`) | Empty strings: Firefox and VLC send `""` |
| Raise | Use **deckd's own window raise** (the running-windows backend, #122), matching on `DesktopEntry` / identity. Use MPRIS `Raise` only as a fallback where `CanRaise` is true | MPRIS `Raise` on Wayland: MPRIS has no way to pass an activation token, so compositors may just highlight the window. Chrome and Spotify: `Raise` is a no-op that returns success. VLC reports `CanRaise=false`, but Raise works |
| CanControl / CanPlay / CanPause | Wired up in #232: `CanControl` false makes the row and expanded player view-only; `CanPause` false (while playing) or `CanPlay` false (while paused / stopped) disables play-pause; a paused / stopped player with `CanPause` false gets `Play` instead of `PlayPause` (the spec has `PlayPause` error then). Unreported = live | They're effectively constant `true` everywhere surveyed. This gating will rarely change what's shown |

Two side findings:

- **Firefox's `xesam:url` is the real page URL**, e.g. the YouTube watch URL.
  That's the "real URL" web-app detection has lacked (#90), but only while a
  tab plays media, and not in private windows. Chrome doesn't send it.
- **A method that returns success doesn't prove anything happened.** Chrome
  answers success to every property write and to `Raise`. Firefox drops actions
  when no tab is controlling media, after already replying OK. deckd's
  feedback should read state back, not trust the reply.

## Matrix

Legend: ✅ works · ⚠️ works with caveats · ❌ no / fake · ❓ unknown (needs the manual test).

| Capability | Firefox 162 | Chrome / Chromium | Spotify desktop | VLC 3 | mpv + mpv-mpris | Rhythmbox |
|---|---|---|---|---|---|---|
| Position readable | ⚠️ whole seconds; 0 when no position state, **and 0 after every seek on YouTube until a pause/play** (verified 2026-12-16, #243) | ✅ ~100 ms extrapolated | ✅ accurate (verified 2026-12-16); 0 on older builds | ✅ | ✅ (0 while loading) | ⚠️ whole seconds; Get errors when nothing is loaded |
| `Seeked` signal | ⚠️ fires on every position update; after a seek it carries the **correct** µs even though `Position` then reads 0 (verified 2026-12-16) | ⚠️ fires on every material change | ❓ | ⚠️ heuristic; a seek while paused is reported late | ✅ | ✅ |
| `mpris:length` | ⚠️ whole seconds; absent when unknown / live; **removed ~30 ms after every seek on YouTube** (same track re-sent without it, verified 2026-12-16, #243) | ⚠️ 0 when unknown; huge value for live | ✅ typed `t`, not `x` (verified 2026-12-16) | ⚠️ may be −1 | ⚠️ omitted when unknown | ⚠️ always present; 0 for streams |
| `Seek(offset)` | ⚠️ capped at 10 s; the site's handler may ignore the offset | ⚠️ the offset is dropped when the page has seek handlers | ❓ | ✅ | ✅ | ⚠️ whole seconds; under 1 s does nothing |
| `SetPosition` | ✅ trackid ignored (constant `/org/mpris/MediaPlayer2/firefox` for every track) | ✅ trackid ignored | ✅ trackid typed `s` (`/com/spotify/track/<id>`), sent back as `o` (verified 2026-12-16) | ✅ (verified 2026-12-16; needs a valid trackid) | ⚠️ trackid format varies by version | ⚠️ whole seconds; **a negative value wraps to a huge seek** |
| `CanSeek` honest | ❌ always true | ⚠️ false for live | ❓ | ✅ | ❌ always true | ✅ |
| Volume read | ❌ shadow value, starts at 1.0 | ❌ constant 1.0 | ✅ the app's own slider (reported 1.0 at full, verified 2026-12-16) | ✅ the stream (PulseAudio) volume, can exceed 1 | ⚠️ mpv's software volume | ✅ |
| Volume write | ⚠️ applies to the tab's media and un-mutes the tab; ignored if equal to the cached value | ❌ silently ignored | ✅ (since ~1.2.63; verified 2026-12-16) | ✅ (verified 2026-12-16) | ⚠️ out-of-range writes silently ignored | ✅ clamped |
| Rate write | ❌ errors | ❌ silently ignored | ❓ (moot: fixed 1/1 range) | ✅ 0.032–32 (verified 2026-12-16) | ✅ 0.01–100 | ❌ NotSupported |
| Min/MaxRate | ❌ "not supported" (verified 2026-12-16) | ❌ fake 1/1 (verified 2026-12-16) | ❌ 1/1 (verified 2026-12-16) | ✅ | ✅ | ✅ 1/1 (fixed) |
| `CanControl`/`CanPlay`/`CanPause` | ❌ always true | ⚠️ CanControl always true; CanPlay = CanPause | ❓ | ⚠️ CanPause accurate | ⚠️ depends on mpv-mpris version | ⚠️ CanPlay always true |
| Raise | ⚠️ `CanRaise` true; on Wayland ❓ | ❌ no-op, `CanRaise=false` | ❌ no-op | ⚠️ works via Qt despite `CanRaise=false` | ❌ | ⚠️ `CanRaise` true; on Wayland ❓ |
| Album | ⚠️ from the site; often `""` | ⚠️ from the site | ✅ | ⚠️ may be `""` | ✅ | ✅ |
| Track number | ❌ | ❌ | ✅ | ⚠️ lower-case string key | ❌ never sent | ✅ (0 = unknown) |
| `xesam:url` | ✅ page URL | ❌ | ✅ share link | ✅ the file/stream address | ✅ | ✅ |
| Bus name | `firefox.instance_<id>` (one per browser) | `chromium.instance<pid>` (one per browser, even for Chrome) | `spotify` | `vlc` / `vlc.instance<pid>` | `mpv[.instance-XXXXXXXX]` | `rhythmbox` |

### Streaming web apps (through the browser's Media Session)

What the site publishes decides what the browser exposes. The sites' JavaScript
was read for YouTube / YouTube Music, Spotify Web and Apple TV+. Netflix,
Disney+ and Prime Video sit behind a login, so they are **unknown until tested
by hand**.

| Site | Metadata | Position state | Seek handlers | Prev / next |
|---|---|---|---|---|
| YouTube | title, channel as artist, album `""`, art | ✅ for on-demand video; live → none | seekto ✅; ±seek **5 s × speed, ignores offset** | only in playlists |
| YouTube Music | + album, art | ✅ | same as YouTube | ✅ with a queue |
| Spotify Web | title, artists, album, art | ✅ | ✅ (honours the offset) | ✅ (not for some podcasts / audiobooks) |
| Apple TV+ | title, show as artist, album, art | ✅ | seek ✅ only when the content allows; seeking past the end jumps to the next item | ❓ |
| Disney+ (Firefox) | ❓ | ❓ | ❌ MPRIS seeks do nothing: deckd's ±10 s buttons showed and had no effect (hand test 2026-12-16). Since #244 they hide if the page reports no length; either way, use the deck's keyboard shortcuts to skip | ❓ |
| Netflix / Prime Video | ❓ | ❓ (Firefox's own picture-in-picture code uses the site's player API instead of the `<video>` element, which hints at trouble) | ❓ | ❓ |

### Artwork

A page lists one or more artwork images in its Media Session metadata. The browser picks one, saves it as a PNG file and puts that file's `file://` URL in `mpris:artUrl`. It never passes on the page's own https URL. The browsers pick differently:

- **Firefox** saves the image at full size, with no resizing or cropping, to `firefox-mpris/<pid>_<n>.png` in its profile folder. Up to version 158 it uses the first image the page lists that loads. From 159 it tries the largest declared size first, skipping any declared side over 1024 px ([`MediaMetadata.cpp`](https://searchfox.org/mozilla-central/source/dom/media/mediasession/MediaMetadata.cpp), [`MPRISServiceHandler.cpp`](https://searchfox.org/mozilla-central/source/widget/gtk/MPRISServiceHandler.cpp)).
- **Chromium** scores each listed image against a 150 px target and downloads only the winner. It shrinks the image to fit inside 150×150, keeping its shape, and writes it to `/tmp/.org.chromium.Chromium.XXXXXX` with no file extension. The daemon therefore works out the image type from the file's bytes ([`media_image_manager.cc`](https://source.chromium.org/chromium/chromium/src/+/main:services/media_session/public/cpp/media_image_manager.cc), [`system_media_controls_linux.cc`](https://source.chromium.org/chromium/chromium/src/+/main:components/system_media_controls/linux/system_media_controls_linux.cc)).

Captured with `just capture-mpris` on 2026-12-23, using Firefox ESR 153 and Chromium 156 on Debian:

| Source | What the page lists | Firefox art | Chromium art |
|---|---|---|---|
| YouTube video | one 16:9 crop of the thumbnail, declared 320×180, actually 336×188 | 336×188 | 150×83 |
| YouTube Music, album track | the same square cover at 60, 120, 226 and 544 px | 60×60 (first in the list) | 120×120 |
| YouTube Music, music video | one 16:9 thumbnail, actually 400×225 | not captured | not captured |
| Ads on either site | one 16:9 thumbnail | 16:9 | 150×84 |

- **No black bars.** YouTube lists a cropped 16:9 thumbnail, not the 4:3 `hqdefault.jpg`, whose bars are part of the image. So the art's pixel size is its true shape.
- **The art is small.** It is at most 150 px from Chromium, and 60 px from Firefox before 159 on YouTube Music. It looks soft when drawn large.
- **Only Firefox sends the page URL** (`xesam:url`, which has the YouTube video ID in it). Chromium sends no URL.

Two real captures are kept as test fixtures in `client/e2e/fixtures/art/`.

## What this changes in our plan

1. **Fix ±10 s now** (branch `feat/mpris-seek-10s-controls`): compute the target
   ourselves and send `SetPosition`. Fall back to `Seek` only when position or
   length is unknown. Otherwise the button says 10 but moves 5 s on YouTube.
2. **Progress and scrub** depend on polling Position (Firefox truncates it to
   whole seconds; extrapolate on the client) and on `mpris:length > 0`.
3. **Volume**: show it for native players and Spotify. **Hide it for Chrome
   and Firefox** (decided 2026-12-16). Chrome's value is fake and writes are
   ignored. Firefox's writes work, but it can't report the page's volume (the
   slider would always start at 100%), and a write un-mutes the tab.
   *Built in #229:* the daemon drops `Volume` and refuses writes for
   `firefox.*` / `chromium.*` bus names, caps VLC's >1.0 reading at 100 %,
   clamps writes to `[0, 1]`, and re-reads `Volume` after each write.
4. **Speed**: build it, knowing it will mainly appear for VLC and mpv. Web apps
   keep their deck's keyboard shortcuts for speed. Built in #230: chips show
   only when `MinimumRate < MaximumRate`, and a write is clamped to the range
   (so never 0). Re-checked live on Firefox 162.0 (2026-12-16):
   `Get MinimumRate` / `MaximumRate` both answer "not supported", and
   `Rate` reads 1.
5. **Raise**: go through deckd's own window raise (#122), not MPRIS `Raise`.
   Built in #233: match the window by the bus owner's pid, then
   `DesktopEntry`, the bus-name stem and `Identity`; fall back to MPRIS
   `Raise` only when `CanRaise` is true. `DesktopEntry` and `CanRaise` sit
   on the root `org.mpris.MediaPlayer2` interface, not on Player. Observed
   live (Firefox 162, GNOME Wayland, 2026-12-16): `DesktopEntry = "firefox"`,
   `CanRaise = true`, `Identity = "Mozilla firefox"`, and the window's
   `wm_class` is `firefox`, so the window match works without a pid.
6. **Gating (item 7)**: cheap but low-yield. Most players hard-code the flags.
   Done in #232; the client's `nowplaying-gating.ts` holds the rules.
7. **Firefox forgets the length after a seek (#243)**: carry it over.
   Built in #243: for the same track (`mpris:trackid` **and** `xesam:title`
   **and** `xesam:url`, because Firefox's trackid is one constant for every
   track) a `Metadata` without a usable length that arrives within 1 s of a
   `Seeked` (Firefox's sends it ~30 ms after) keeps the last one; a drop
   with no `Seeked` before it (a preroll ad giving way to a live stream on
   the same page) is believed. While
   it's carried, a `Position` of 0 is unknown: the daemon keeps the last
   good anchor (the `Seeked` µs, or the last non-zero read) and goes on
   extrapolating, and ±10 s / the scrubber plan `SetPosition` from the
   carried length and that position. A failed `Position` read is treated
   like a 0. A real length, a non-zero `Position` (for the position), a
   different track, or the playhead reaching the carried length (a track
   can't play past its end) ends it; a track that never had a length (a
   real live stream) has nothing to carry. The rule is generic, not a
   Firefox special case (`_TrackLength` in `daemon/deckd/mpris.py`). The
   memory is in RAM only, so a length deckd never saw can't be carried:
   after a daemon restart (or bus reconnect) mid-video, a tab already past
   a seek looks live (no line, LIVE, no ±10 s) until one pause / play.
8. **Hide ±10 s without a length (#244)**: the expanded player hides the
   skips when there's no usable length, the same test as the scrubber's
   LIVE tag (`hasTrackLength` in `client/src/playback-position.ts`). Without
   a length a skip can only be `Seek(offset)`, which a live stream ignores
   or turns into a jump to the live edge.

## Hand test 2026-12-16

The maintainer drove each player through deckd's phone UI; the Firefox
sequence was then reproduced on the live session bus (`dbus-monitor` +
`busctl`) against `org.mpris.MediaPlayer2.firefox.instance_*`.

- **Firefox + YouTube** (#243): after *any* seek (deckd's scrubber, ±10 s, or
  YouTube's own progress bar):
  1. `Seeked(x)` with the **correct** µs position (e.g. `2639000115`);
  2. ~30 ms later, `PropertiesChanged` `Metadata` for the **same** track
     (`mpris:trackid` `o "/org/mpris/MediaPlayer2/firefox"`, same
     `xesam:title` and `xesam:url`) with `mpris:length` **removed**;
  3. from then on `Get(Position)` answers **0**, while `PlaybackStatus` stays
     `Playing` and `Rate` 1;
  4. a pause / play makes YouTube resend its Media Session position state,
     and the length and `Position` come back.

  Before #243 the row's progress line and the scrubber disappeared until a
  pause/play. Most likely YouTube clears its position state on a seek and
  Firefox mirrors it. Chrome + YouTube and VLC don't do this.
- **Disney+ in Firefox**: the ±10 s buttons showed but did nothing. The page
  doesn't handle MPRIS seeks; use the deck's keyboard shortcuts. With #244
  they hide if Disney+ reports no length.
- **Spotify desktop**: position, seeking, track changes and volume all work.
  `MinimumRate = MaximumRate = 1` (no speed chips), `Volume` 1.0 at full,
  `mpris:trackid` typed `s` (`"/com/spotify/track/<id>"`), `mpris:length`
  typed `t`.
- **VLC**: seek, ±10 s, volume and speed all work.
- **Speed ranges seen live**: Firefox `MinimumRate` / `MaximumRate` both
  answer "not supported"; Chrome 1 / 1; Spotify 1 / 1. So only VLC (and,
  from source, mpv) get speed chips.

## Manual test checklist

Run on the desktop session that will be used day to day (GNOME or KDE,
Wayland). Setup:
`P=$(busctl --user list | awk '/org.mpris.MediaPlayer2.NAME/{print $1; exit}'); O=/org/mpris/MediaPlayer2; I=org.mpris.MediaPlayer2.Player`.
`playerctl -l` lists players and `dbus-monitor --session "member='Seeked'"`
watches seeks. Record the player version for every row; behaviour differs
between versions (e.g. Firefox 162.0 vs 162.0.1).

**Every player:**

- [ ] `busctl --user call $P $O org.freedesktop.DBus.Properties GetAll s $I`: save the baseline. Check the type of `mpris:trackid` (`o` or `s`) and of `mpris:length` (`x` or `t`). Note `CanControl` / `CanPlay` / `CanPause`: if any is `false`, the phone should show that row as "view only" (CanControl) or grey out play-pause in that direction (CanPlay / CanPause), and `GET /mpris/players` should report the same values.
- [ ] Position: `for i in $(seq 5); do busctl --user get-property $P $O $I Position; sleep 1; done` while playing (~+1 s per line), then while paused (frozen).
- [ ] Seek: `busctl --user call $P $O $I Seek x 10000000`, then `x -10000000`. Did it move exactly 10 s?
- [ ] SetPosition: `busctl --user call $P $O $I SetPosition ox <trackid> 60000000` → lands at 1:00?
- [ ] Volume: `busctl --user set-property $P $O $I Volume d 0.3`. Audible change? Does it read back? Change the volume in the app, then read again.
- [ ] Rate: read `Rate MinimumRate MaximumRate`; `set-property … Rate d 1.5` (error, ignored, or applied?).
- [ ] Raise: minimise the player, then `busctl --user call $P $O org.mpris.MediaPlayer2 Raise`. Focused / "is ready" notice / highlight / nothing?
- [ ] Album / track: `playerctl -p NAME metadata` shows `xesam:album` and `xesam:trackNumber` (or VLC's `xesam:tracknumber`). The phone's expanded player shows `Album · Track N`, dropping whichever part is missing or empty, and no line at all when both are.
- [ ] Phone: scrubber lands where released; ±10 s moves 10 s; the bar keeps pace after pause/resume and after seeking in the app.

**Player-specific:**

- [ ] **Firefox / YouTube**: `Seek x 30000000` moves only +10 s (the cap). On a YouTube page, `Seek x 10000000` moves **5 s** (the site's step). After any seek (including YouTube's own progress bar) Firefox re-sends the track's metadata without `mpris:length` and `Position` reads 0 until pause/play (seen 2026-12-16; earlier source reading suggested 162.0.1 fixed it). On the phone, the progress line and scrubber must stay put through a scrub, ±10 s and an in-page seek (#243). A YouTube **live** stream: no line, LIVE, and no ±10 s (#244).
- [ ] **Firefox volume**: set YouTube's slider to 30%; MPRIS still reads 1. Mute with YouTube's own button, then set Volume 0.6: does the audio stay muted?
- [ ] **Chrome**: `Volume d 0.3` and `Rate d 2.0` both "succeed" and change nothing. `Raise` does nothing. Don't send `Seek x 0`: it trips an internal check in Chromium.
- [x] **Spotify** (verified 2026-12-16): Position is accurate, seeking (deckd's `SetPosition` with the `/com/spotify/track/<id>` trackid) and track changes work, volume works. Still open: does `Seeked` fire, and does raw `Seek` ±10 s honour the offset?
- [ ] **Spotify (old build: `spotify:track:` URI trackid, Position stuck at 0)**: the phone's scrubber refuses with "can't jump to a position" rather than seeking by the whole target from 0.
- [ ] **Rhythmbox**: a track with no number tag sends `xesam:trackNumber 0`: the phone shows no `Track`. Position is whole seconds; `Seek x 500000` does nothing. **Never** send a negative `SetPosition`. It wraps to a huge seek.
- [ ] **VLC**: is `xesam:tracknumber` a string (`"3"` or `"3/12"`) and does the phone show `Track 3`? A file with no album tag sends `xesam:album ""`: no album on the phone. mpris:length on a live stream (−1?); `Rate d 1.5` works; `Raise` works despite `CanRaise=false`.
- [ ] **mpv**: `CanSeek` is true even on a live stream; `Volume d 1.5` is silently ignored.
- [ ] **Netflix / Disney+ / Prime Video** (login-gated, never inspected): capture `playerctl -p firefox metadata`, Position vs on-screen time, Seek ±10 s, SetPosition. On Prime Video, try SetPosition while paused and watch for a frozen frame. Disney+ in Firefox (2026-12-16): ±10 s did nothing; does it publish `mpris:length` (if not, #244 hides the buttons)?

## Uncertain / not verified

- Raise behaviour on GNOME Wayland and KDE Wayland, for every player.
- Spotify: `Seek` (raw offset) and `Seeked` on current 1.2.9x builds. (`Rate` is moot: Spotify reports a fixed 1/1 range.)
- Netflix and Prime Video entirely; Disney+ beyond "MPRIS seeks do nothing in Firefox" (does it publish a length?).
- Whether the Firefox post-seek length loss is YouTube-specific or any page that resets its Media Session position state on a seek.
- mpv and Rhythmbox: everything comes from reading their source; nothing was run. (VLC was hand-tested 2026-12-16: seek, ±10 s, volume and speed work.)

## Sources

The main sources per player. The raw run (every cell, with its citations and
the full step-by-step test scripts) is workflow `wf_bc77f61f-dcf`.

**Firefox** (45 sources)

- <https://raw.githubusercontent.com/mozilla-firefox/firefox/FIREFOX_162_0_1_RELEASE/widget/gtk/MPRISServiceHandler.cpp>
- <https://raw.githubusercontent.com/mozilla-firefox/firefox/FIREFOX_162_0_RELEASE/dom/media/mediacontrol/MediaStatusManager.cpp>
- <https://raw.githubusercontent.com/mozilla-firefox/firefox/FIREFOX_162_0_1_RELEASE/dom/media/mediacontrol/MediaStatusManager.cpp>
- <https://searchfox.org/firefox-main/source/dom/media/mediasession/MediaSession.cpp>
- <https://searchfox.org/firefox-main/source/dom/media/mediacontrol/MediaPlaybackStatus.cpp>
- <https://searchfox.org/firefox-main/source/dom/html/HTMLMediaElement.cpp>
- <https://bugzilla.mozilla.org/show_bug.cgi?id=2085676>
- <https://bugzilla.mozilla.org/show_bug.cgi?id=2099154>
- <https://bugzilla.mozilla.org/show_bug.cgi?id=2065930>
- <https://bugzilla.mozilla.org/show_bug.cgi?id=1979495>
- <https://bugzilla.mozilla.org/show_bug.cgi?id=1950461>
- <https://searchfox.org/firefox-main/source/dom/media/mediacontrol/MediaControlService.cpp>
- <https://bugzilla.mozilla.org/show_bug.cgi?id=1949425>
- <https://searchfox.org/firefox-main/source/dom/webidl/MediaSession.webidl>
- <https://w3c.github.io/mediasession/#the-mediapositionstate-dictionary>
- <https://bugzilla.mozilla.org/show_bug.cgi?id=1896774>
- <https://bugzilla.mozilla.org/show_bug.cgi?id=2039193>
- <https://raw.githubusercontent.com/mozilla-firefox/firefox/FIREFOX_162_0_RELEASE/dom/media/mediacontrol/MediaControlKeySource.cpp>
- …and 27 more in the raw research run

**Chromium / Chrome** (37 sources)

- <https://chromium.googlesource.com/chromium/src/+/main/components/system_media_controls/linux/system_media_controls_linux.cc>
- <https://chromium.googlesource.com/chromium/src/+/main/content/browser/media/session/media_session_impl.cc>
- <https://chromium.googlesource.com/chromium/src/+/main/third_party/blink/renderer/platform/media/web_media_player_impl.cc>
- <https://chromium.googlesource.com/chromium/src/+/main/services/media_session/public/cpp/media_position.cc>
- <https://github.com/chromium/chromium/commit/4abf7ac119>
- <https://chromium.googlesource.com/chromium/src/+/main/content/browser/media/system_media_controls/system_media_controls_notifier.cc>
- <https://chromium.googlesource.com/chromium/src/+/main/components/dbus/properties/dbus_properties.h>
- <https://chromium.googlesource.com/chromium/src/+/main/services/media_session/media_controller.cc>
- <https://chromium.googlesource.com/chromium/src/+/main/content/browser/media/active_media_session_controller.cc>
- <https://chromium.googlesource.com/chromium/src/+/main/content/browser/media/media_keys_listener_manager_impl.cc>
- <https://chromium.googlesource.com/chromium/src/+/main/third_party/blink/renderer/modules/mediasession/media_session_type_converters.cc>
- <https://chromium.googlesource.com/chromium/src/+/main/chrome/browser/extensions/extension_keybinding_registry.cc>
- <https://w3c.github.io/mediasession/>
- <https://github.com/chromium/chromium/commit/2d6c9c7a01>
- <https://specifications.freedesktop.org/mpris-spec/latest/Player_Interface.html>
- <https://bugzilla.mozilla.org/show_bug.cgi?id=1674654>
- <https://chromium.googlesource.com/chromium/src/+/main/components/dbus/properties/dbus_properties.cc>
- <https://chromium.googlesource.com/chromium/src/+/main/dbus/exported_object.cc>
- …and 19 more in the raw research run

**Streaming web apps** (40 sources)

- <https://searchfox.org/mozilla-central/source/widget/gtk/MPRISServiceHandler.cpp>
- <https://searchfox.org/mozilla-central/source/dom/media/mediacontrol/MediaPlaybackStatus.cpp>
- <https://searchfox.org/mozilla-central/source/dom/media/mediaelement/HTMLMediaElement.cpp>
- <https://searchfox.org/mozilla-central/source/dom/media/mediasession/MediaSession.cpp>
- <https://searchfox.org/mozilla-central/source/dom/media/mediacontrol/MediaStatusManager.cpp>
- <https://bugzilla.mozilla.org/show_bug.cgi?id=1887128>
- <https://bugzilla.mozilla.org/show_bug.cgi?id=1950461>
- <https://source.chromium.org/chromium/chromium/src/+/main:components/system_media_controls/linux/system_media_controls_linux.cc>
- <https://source.chromium.org/chromium/chromium/src/+/main:content/browser/media/session/media_session_impl.cc>
- <https://www.youtube.com/s/player/fa0822aa/player_es6_tcl.vflset/en_US/base.js>
- <https://open.spotifycdn.com/cdn/build/web-player/web-player.56c4a98d.js>
- <https://tv.apple.com/assets/mediakit~C7yW4tqufE.js>
- <https://searchfox.org/mozilla-central/source/browser/extensions/pictureinpicture/video-wrappers/netflix.js>
- <https://searchfox.org/mozilla-central/source/browser/extensions/pictureinpicture/video-wrappers/disneyplus.js>
- <https://bugzilla.mozilla.org/show_bug.cgi?id=1949425>
- <https://source.chromium.org/chromium/chromium/src/+/main:content/browser/media/system_media_controls/system_media_controls_notifier.cc>
- <https://searchfox.org/mozilla-central/source/dom/media/mediacontrol/MediaControlKeySource.cpp>
- <https://searchfox.org/mozilla-central/source/dom/media/mediacontrol/ContentPlaybackController.cpp>
- …and 22 more in the raw research run

**Spotify desktop** (29 sources)

- <https://github.com/arthur044/wallpaper-changer/pull/22>
- <https://bugs.kde.org/show_bug.cgi?id=451500>
- <https://bugs.kde.org/show_bug.cgi?id=396083>
- <https://community.spotify.com/t5/Desktop-Linux/Position-from-DBus/td-p/4912637>
- <https://community.spotify.com/t5/Desktop-Linux/Position-volume-through-dbus/td-p/4534107>
- <https://community.spotify.com/t5/Desktop-Linux/Populate-the-position-value-in-Dbus-with-the-position-of-the/td-p/5617426>
- <https://discuss.kde.org/t/keyboard-shortcut-for-spotify-song-like-function/33494>
- <https://community.spotify.com/t5/Desktop-Linux/Proper-MPRIS-support/td-p/4755748>
- <https://community.spotify.com/t5/Desktop-Linux/Command-Line-not-complet/td-p/6437482>
- <https://community.spotify.com/t5/Desktop-Linux/MPRIS-Length-is-not-correct/m-p/7351268>
- <https://github.com/DrakRosmann/cosmic-ext-applet-dynamic-island/blob/HEAD/src/media.rs>
- <https://invent.kde.org/plasma/plasma-workspace/-/blob/master/libkmpris/playercontainer.cpp>
- <https://bugs.kde.org/show_bug.cgi?id=482603>
- <https://community.spotify.com/t5/Desktop-Linux/SOLVED-Linux-Spotify-DBus-MPRIS2-support-not-fully-working/td-p/1208249/page/2>
- <https://github.com/altdesktop/playerctl/blob/master/playerctl/playerctl-player.c>
- <https://github.com/DrakRosmann/cosmic-ext-applet-dynamic-island/issues/1>
- <https://community.spotify.com/t5/Desktop-Linux/Spotify-s-volume-doesn-t-react-to-external-changes-anymore-and/td-p/7040582>
- <https://community.spotify.com/t5/Content-Questions/Getting-the-position-via-DBUS-in-Linux/td-p/4911883>
- …and 11 more in the raw research run

**VLC / mpv-mpris / Rhythmbox** (88 sources)

- <https://github.com/videolan/vlc/blob/3.0.x/modules/control/dbus/dbus_player.c#L44>
- <https://github.com/hoyon/mpv-mpris/blob/master/mpris.c#L739>
- <https://gitlab.gnome.org/GNOME/rhythmbox/-/blob/master/plugins/mpris/rb-mpris-plugin.c#L843>
- <https://gitlab.gnome.org/GNOME/rhythmbox/-/blob/master/shell/rb-shell-player.c#L2231>
- <https://gitlab.gnome.org/GNOME/rhythmbox/-/blob/master/backends/gstreamer/rb-player-gst.c#L964>
- <https://specifications.freedesktop.org/mpris/latest/Player_Interface.html>
- <https://github.com/videolan/vlc/blob/3.0.x/modules/control/dbus/dbus.c#L1033>
- <https://github.com/videolan/vlc/blob/3.0.x/src/input/input.c#L657>
- <https://github.com/videolan/vlc/blob/3.0.x/src/input/var.c#L606>
- <https://github.com/hoyon/mpv-mpris/blob/master/mpris.c#L1247>
- <https://github.com/hoyon/mpv-mpris/pull/28>
- <https://gitlab.gnome.org/GNOME/rhythmbox/-/blob/master/plugins/mpris/rb-mpris-plugin.c#L1325>
- <https://github.com/videolan/vlc/blob/3.0.x/modules/control/dbus/dbus.c#L1283>
- <https://github.com/videolan/vlc/blob/3.0.x/include/vlc_input_item.h#L333>
- <https://github.com/hoyon/mpv-mpris/blob/master/mpris.c#L451>
- <https://gitlab.gnome.org/GNOME/rhythmbox/-/blob/master/plugins/mpris/rb-mpris-plugin.c#L579>
- <https://github.com/videolan/vlc/blob/3.0.x/modules/control/dbus/dbus_player.c#L109>
- <https://github.com/hoyon/mpv-mpris/blob/master/mpris.c#L658>
- …and 70 more in the raw research run

