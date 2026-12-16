# Android notification-shade media controls for the PC's players

> Research note, 2026-12-16. Not tied to an issue: this records a parked idea
> and the reasoning behind it, so it doesn't have to be re-derived. Nothing here
> is planned work.
>
> Question: can deckd put the PC's now-playing (MPRIS) controls into the
> Android notification shade / lock screen when the client is installed as a
> PWA? And why is that easy for native apps (Google Home, KDE Connect) but hard
> for us?

---

## Bottom line

**Not cleanly from the web.** The browser only shows a media notification for
media the page itself is playing. The only web-only route is a silent-audio
hack, which takes over the phone's audio focus. The clean route is a **thin
native Android shell** around the existing client with one native
`MediaSession` plugin. That means shipping an APK, which is a strategic call
(does deckd ship an Android app?), not a now-playing feature. For now: parked.
Users who want shade controls today can run KDE Connect alongside deckd.

---

## Why native is easy and web is hard

- **Native apps** use Android's `MediaSession` directly. A session is just
  metadata + action handlers; Android renders it in the shade, lock screen,
  Quick Settings media carousel and Bluetooth/headset buttons. **No local audio
  is needed.** Remote-control sessions are a supported case (remote volume, the
  Cast / media-router stack Google Home uses). KDE Connect's Android app uses
  this to show the PC's MPRIS players on the phone, which is exactly this
  feature.
- **Web pages** never touch that API. Chrome is a single Android app that owns
  the native session and arbitrates between every site. The web
  [Media Session API](https://w3c.github.io/mediasession/) only *describes media
  the page is playing*. Chrome shows the notification only for a **playing
  `<audio>`/`<video>` element over 5 seconds long**, and requests **full audio
  focus** for it
  ([Chrome: media notifications](https://developer.chrome.com/blog/media-notifications/),
  [web.dev: Media Session](https://web.dev/articles/media-session)). That gate is
  deliberate: otherwise any site could pin a permanent notification with
  buttons. "Control playback happening on another device" has no web API.
- **Installing as a PWA changes nothing:** it is still a Chrome tab in a nicer
  window, with no extra access to Android.

## Options considered

| # | Option | Verdict |
|---|--------|---------|
| 1 | **Silent-audio hack**: loop a silent `<audio>` clip (started from a tap, because Android blocks autoplay); mirror daemon now-playing into `navigator.mediaSession` (`metadata`, `setPositionState`); relay `setActionHandler` callbacks over the WebSocket. | Works in principle. **Main cost:** it takes audio focus, so it pauses Spotify or podcasts on the phone, and the phone's own audio takes focus back. Pause semantics are awkward (see below). Would only make sense as an opt-in per-device setting. |
| 2 | **Service-worker notification** with action buttons (⏯ / ⏭). | No audio-focus problem, but not media-style: no media carousel, no lock-screen media controls, and only about 2 actions. Updating it in the background needs push messages, which is awkward for a LAN-only daemon. |
| 3 | **Thin native shell** (Capacitor or a small Kotlin wrapper) + a native `MediaSession` plugin fed by the existing WebSocket. | **The honest solution.** Real shade, lock screen, headset and Quick Settings controls without hijacking audio. Would also open other doors: staying connected in the background, haptics. Cost: building, signing and distributing an APK. |
| 4 | **Don't build it**; point Android users at KDE Connect for shade controls. | Zero cost. The current default. |

## Unverified / would need a device spike

- Whether Chrome's media notification follows `mediaSession.playbackState`
  while the silent clip keeps running. That would let the PC pause without
  pausing the local element. Otherwise a long pause may drop the notification,
  and restarting the clip from a WebSocket message (not a user gesture) may be
  blocked by autoplay rules.
- The silent-audio approach is common folklore, not documented Chrome
  behaviour; it needs checking on current Chrome.
- Android foreground-service type requirements for a native remote-control
  `MediaSession` (relevant to option 3) were not researched.
- iOS was not examined.

## Related

- [mpris-capabilities.md](mpris-capabilities.md): what each MPRIS player
  exposes (the data any of these options would mirror).
- Now-playing expanded player epic:
  [#225](https://github.com/jonocodes/deckd/issues/225).
