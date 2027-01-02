# deckd — user & setup guide

Everything a user needs beyond the [README](../README.md): installing and running deckd on each platform, the security model, writing decks, and using the client. Development (the dev loop, worktrees, tests) is in [ONBOARDING.md](ONBOARDING.md); environment variables and diagnostic endpoints in [REFERENCE.md](REFERENCE.md); what works on which OS in [PLATFORM-PARITY.md](PLATFORM-PARITY.md).

## Contents

- [Install and run](#install-and-run) — [from a checkout](#from-a-checkout) ([macOS](#macos-from-a-checkout), [KDE Plasma](#kde-plasma-wayland)), [phone/tablet](#from-a-phone-or-tablet), [uinput permissions](#uinput-permissions), [focus watcher](#focus-watcher), [as a service](#running-as-a-service), [macOS app](#macos-app-experimental), [AppImage](#linux-appimage-experimental), [tarball](#linux-tarball), [Nix](#nix-flake-nixos-and-home-manager)
- [Security model](#security-model) — what the password gates, what isn't encrypted, where to expose the daemon
- [Writing decks](#writing-decks) — actions, macros, confirmation, web-app decks, overlays, app badge and icons, buttons that follow the app, live widgets, VLC, live reload
- [Using the client](#using-the-client) — chrome, feedback, manual control, now playing, running programs, deck editor, tuning, accessibility, pinning decks, PWA install
- [Troubleshooting](#troubleshooting)

## Install and run

Pick one: a [packaged build](#macos-app-experimental) (macOS DMG, Linux AppImage or tarball) needs no toolchain; [Nix](#nix-flake-nixos-and-home-manager) installs it declaratively; a [checkout](#from-a-checkout) is for hacking on it. Installed deckd listens on port **8765**; a checkout uses **8865**, so the two can run side by side.

### From a checkout

You need Python 3.11+ and Node 22+ (CI and the flox environment use Node 24 LTS). Dependencies are managed with [uv](https://docs.astral.sh/uv/) (`just setup` does steps 2–3 for you and picks the right platform):

```sh
# 1. Install uv (one-time)
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"

# 2. Install the Python deps pinned in uv.lock into ./.venv
uv sync --locked --extra dev --extra uinput --extra dbus   # aarch64: source-builds python-evdev — see note below

# 3. Install JS client deps (once)
cd client && npm install && cd ..

# 4. Build the client so the daemon can serve it
just build-client

# 5. Run the daemon (serves the built client at http://127.0.0.1:8865)
just run-daemon
```

Open `http://127.0.0.1:8865` in any browser. You should see the active deck's buttons filling the main area, an always-on jogstrip pinned to the right edge, and a chrome bottom strip with the app name, a connection status dot, a `manual control` button, and a `settings` button. Drag or flick vertically on the right-side jogstrip to scroll the focused window (on Linux this needs [uinput permissions](#uinput-permissions); without them input is only logged). Tap the `manual control` button to swap the button grid for a combined trackpad + IME surface — see the [Manual control mode](#manual-control-mode) section.

> **aarch64 Linux (e.g. Asahi):** there is no prebuilt `evdev-binary` wheel for aarch64, so `just setup-linux` source-builds `python-evdev` instead. That needs a C compiler and kernel headers (the flox dev env pins `gcc` for this):
>
> ```sh
> sudo apt install build-essential linux-libc-dev     # Debian/Ubuntu
> sudo dnf install gcc kernel-headers                 # Fedora
> sudo pacman -S base-devel linux-api-headers         # Arch
> ```
>
> With that plus `/dev/uinput` write access, injection works natively on aarch64, **including KDE Plasma Wayland** — keys are injected at the kernel evdev layer, so the compositor routes them to the focused window. If the build is skipped, input is only logged.

### macOS (from a checkout)

This runs deckd from a checkout on a Mac; for the packaged app see [macOS app](#macos-app-experimental). The `[macos]` extra pulls in PyObjC for the trackpad and scroll strip. The `[dbus]` extra is Linux-only and skipped: macOS has no session bus, so `dbus:` actions and now playing (MPRIS) aren't available.

Setup (no uinput bits):

```sh
just setup            # auto-picks setup-macos on Mac, setup-linux elsewhere
just build-client
just dev-daemon       # listens on http://127.0.0.1:8865, auto-restarts on Python edits
```

`just run-daemon` is the plain one-shot equivalent. To force a specific platform's setup: `just setup-linux` or `just setup-macos`.

The first time you focus a non-default window, macOS asks whether the terminal running the daemon may control **System Events**. Accept it once and focus-following works from then on. On macOS the focused app's process name is its identity, so decks match by process name — `firefox`, `Terminal`, `kitty`, `code` etc. work as-is. The GNOME-specific per-app YAMLs (`org.gnome.Console`, `foot`, `konsole`…) won't match on macOS unless you rename them to the Mac process name.

Focus, key injection, window listing and raising, the trackpad and the scroll strip all work on macOS; `dbus:` actions and now playing (MPRIS) don't. The per-feature matrix, what has actually been observed on hardware, and how macOS permissions (TCC) are attributed — to the terminal or launchd agent that started the daemon, not to `python` — are in [PLATFORM-PARITY.md](PLATFORM-PARITY.md). Read that before debugging a Mac where focus works but the trackpad doesn't.

When the deck doesn't switch as expected, run `python scripts/check_focus_macos.py` for a one-shot diagnostic: it prints what macOS reports as the frontmost app, whether the [auto-ignore](#pinning-and-overriding-decks) rule would hold, and which deck would be picked — enough for the common cases (permission denied, stale daemon, wrong app id).

### KDE Plasma Wayland

Two KDE-specific pieces on top of the base setup: a **KWin script** for focus-based deck switching, and `/dev/uinput` **access** so button/scroll/trackpad injection actually reaches apps. This walkthrough is distro-neutral; Nix/flox users get the extra CLI tools automatically (see the [Tooling note](#kde-plasma-wayland-sessions) under the focus watcher) and can skip the package-install hints.

**0. Check the KDE CLI tools are present.** These ship with a standard Plasma 6 desktop; run this to spot any gaps:

```sh
for t in kpackagetool6 kwriteconfig6 qdbus; do command -v "$t" >/dev/null || echo "missing: $t"; done
```

If something is missing, install it from your distro: `kpackagetool6`/`kwriteconfig6` come with **KDE Frameworks 6** (KPackage / KConfig tools) and `qdbus` with **Qt 6 tools**.

**1. Install deps and build the client.**

```sh
just setup          # venv + Python/JS deps incl. the uinput sink (auto-picks setup-linux)
just build-client
```

On **aarch64** (e.g. Asahi) this source-builds `python-evdev`; see the [aarch64 note](#from-a-checkout) for the build dependencies.

**2. Grant** `/dev/uinput` **write access.** Without it, keys/scroll/trackpad are silently no-ops (the daemon logs `platform sink unavailable` at startup). Follow [uinput permissions](#uinput-permissions) — the udev rule plus adding yourself to the `input` group, then log out and back in. `just check-uinput` confirms it.

**3. Run the daemon**, then install the focus KWin script:

```sh
just run-daemon                 # owns org.deckd.Focus; serves the client at :8865
just install-focus-kwin         # installs + enables + hot-starts the KWin focus script
```

Order matters slightly: the script pushes focus to the *running* daemon, so start the daemon first (or just re-run `install-focus-kwin` afterwards — see [Cold-start ordering](#kde-plasma-wayland-sessions)). Details and verification are in [KDE Plasma Wayland sessions](#kde-plasma-wayland-sessions) under the focus watcher.

**4. Verify.** Open `http://127.0.0.1:8865`, focus different apps and watch the deck follow (`just watch-focus`), and press a browser button — it should fire the keystroke in the focused window. If buttons do nothing, it's almost always step 2 (`just check-uinput`).

### From a phone or tablet

The phone must load the web client from a daemon address it can reach. Build the client, run the daemon on all interfaces, then open the desktop's LAN IP from the phone:

```sh
just build-client
just run-daemon-lan

# In another terminal, find the desktop IP:
hostname -I
```

Open `http://<desktop-lan-ip>:8865` on the phone, for example `http://192.168.30.117:8865` (an installed deckd uses `:8765` instead). The client connects its WebSocket back to the same host automatically, so no separate `VITE_DECKD_WS` setting is needed for this built-client path.

### uinput permissions

Any real injection — scroll, **keys (browser buttons etc.)**, or trackpad — needs write access to `/dev/uinput`; without it the daemon logs `platform sink unavailable` at startup and every press is a no-op logged as `[key log]`. For a quick one-session test you can grant it with an ACL (reverts on reboot):

```sh
sudo setfacl -m u:"$USER":rw /dev/uinput
```

The reproducible setup is the udev rule plus membership in `input`:

```sh
sudo install -m 0644 packaging/udev/70-deckd-uinput.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=misc --sysname-match=uinput
sudo usermod -aG input "$USER"
```

On **NixOS**, don't do the above by hand — the flake's NixOS module loads the `uinput` module, installs the same udev rule, and creates the `input` group (see [Nix flake, NixOS, and home-manager](#nix-flake-nixos-and-home-manager)). Enable it (or lift those lines into your config) and relog.

Log out and back in, then check:

```sh
ls -l /dev/uinput
id
just check-uinput
```

Both paths (flake modules or the classic unit) end in the same check above; if `/dev/uinput` is writable, injection is live.

### Focus watcher

GNOME Shell's built-in `org.gnome.Shell.Introspect` API returns `AccessDenied` for window queries. Instead, a tiny GNOME Shell extension (`deckd-focus@local`) publishes the focused window and the window list over the session D-Bus (`org.deckd.Focus`) and signals the daemon whenever either changes. An extension older than version 8 doesn't signal list changes, so the daemon polls it instead; one older than version 9 drops off the bus whenever the screen blanks or locks. Reinstall it and log out and back in to fix either.

Install and enable (relogin required on Wayland if the extension is not yet listed):

```sh
just install-focus-extension
# If it says "Installed but not enabled", log out/in then:
gnome-extensions enable deckd-focus@local
```

Verify:

```sh
just watch-focus           # polls and prints focus changes
just watch-focus-once      # single snapshot
```

Expected output:

```text
app_id='org.gnome.Console' wm_class='org.gnome.Console' pid=1234 title='Terminal'
app_id=None wm_class='firefox' pid=188566 title='YouTube — Mozilla Firefox'
```

If the deck doesn't follow focus, see [Troubleshooting](#troubleshooting).

#### X11 sessions (any desktop environment)

On any X11 session — XFCE, MATE, Cinnamon, Budgie, LXQt, KDE-X11, GNOME-X11, standalone i3/openbox, etc. — the focus watcher uses `[xdotool](https://manpages.ubuntu.com/manpages/xdotool)` directly. No GNOME extension is needed; no D-Bus service is required. The daemon picks it automatically when `XDG_SESSION_TYPE=x11`.

Make sure `xdotool` is on `$PATH`:

```sh
# Debian / Ubuntu
sudo apt install xdotool
# Fedora
sudo dnf install xdotool
# Arch
sudo pacman -S xdotool
```

Then verify the same way:

```sh
just watch-focus           # app_id=None, wm_class=<class>, title=<title>
just watch-focus-once
```

On X11 there is no `app_id` analogue (no Wayland / Flatpak app id), so `app_id` is always `None` and decks match on `wm_class` only. If `xdotool` is missing or cannot reach the display, `watch-focus` and the daemon both print an install hint instead of crashing.

#### KDE Plasma Wayland sessions

KDE Plasma Wayland does not export the active window to outside clients over any documented interface (a spike ruled out every Wayland-protocol and `org.kde.KWin` session-bus path; see [ARCHIVE.md](ARCHIVE.md)). Instead deckd ships a tiny **KWin script** that runs inside the compositor and pushes the focused window into the daemon over the session bus. Why it's a push and not a poll is in [PLATFORM-PARITY.md](PLATFORM-PARITY.md#backend-notes).

Install + enable + hot-start in one go:

```sh
just install-focus-kwin
```

**Tooling.** The recipe needs `kpackagetool6`, `kwriteconfig6`, and `qdbus` on `$PATH`. On a stock Plasma 6 install these all come with the desktop. The flox dev env additionally pins `kdePackages.kconfig` (→ `kwriteconfig6` / `kreadconfig6`) so `flox activate` covers the tools NixOS doesn't put in the system profile — see the comments in `.flox/env/manifest.toml`. (`kconfig` is pinned to 6.26.0 there because 6.27+ moves those binaries into a `devtools` output flox's catalog resolver can't select.)

It stays enabled across relogins, and hot-starting it switches the deck to the focused app straight away rather than at the next alt-tab.

Verify:

```sh
just watch-focus           # polls and prints focus changes
just watch-focus-once      # single snapshot
```

Expected output:

```text
app_id='org.kde.dolphin' wm_class='dolphin' pid=4242 title='Dolphin — Home'
app_id=None wm_class='firefox' pid=188566 title='YouTube — Mozilla Firefox'
```

If the KWin script isn't installed or the daemon couldn't own `org.deckd.Focus`, `watch-focus` and the daemon both print the `install-focus-kwin` hint and keep running on the default deck (the same graceful-failure stance the X11 backend takes when `xdotool` is missing).

**Lifecycle note.** The daemon owns `org.deckd.Focus` only on KDE Plasma Wayland sessions (`XDG_CURRENT_DESKTOP=KDE` + `XDG_SESSION_TYPE=wayland`), so the GNOME extension and the KDE daemon-side cache never fight over the same bus name. KDE-X11 falls back to the `xdotool` path documented above.

**Cold-start ordering.** Because KWin scripts can only call out over D-Bus (they can't own a bus name), the script's initial push lands *nowhere* if the daemon isn't yet running. The cache stays empty until the next window activation, or until you re-run `just install-focus-kwin` (which hot-reloads the script and re-fires the initial push against the now-running daemon). Long-running sessions with the script enabled in `kwinrc` automatically re-fire the initial push on the next KWin restart, so day-to-day use doesn't require re-running the recipe.

### Running as a service

The commands above are for a foreground / development run. To have deckd start with your desktop and stay running, install it as a per-user session service.

**deckd is a per-user desktop-session daemon, not a detachable backend.** One process both runs the logic and serves the built web client (there is no separate frontend server in production — `--client-dist client/dist` is served at `:8765`). Because it watches the focused window through a compositor plugin, injects input, and calls your **session** D-Bus bus, it must run **inside your logged-in graphical session**. That makes a **systemd _user_ service** (Linux) or a **launchd LaunchAgent** (macOS) the right vehicle — not a system daemon (no session bus/display) and **not Docker** (it would need host `/dev/uinput`, the host session-bus socket, and the host display, and still couldn't host the compositor plugin — so containerising buys no isolation).

**1. Build the client the daemon serves** (one-time; re-run after upgrading):

```sh
just setup && just build-client
```

**2. Set up input + the focus watcher** for your platform:

- **Linux** — grant `/dev/uinput` write access (udev rule + `input` group, per [uinput permissions](#uinput-permissions); without it injection is a silent no-op), then install the focus watcher for your desktop:

  ```sh
  just install-focus-extension    # GNOME Shell
  just install-focus-kwin         # KDE Plasma Wayland (see the KDE section for prerequisites)
  ```

- **macOS** — no udev/uinput; the first focus change pops a one-time **TCC prompt** for System Events (accept it once). See [macOS](#macos-from-a-checkout).

**3. Install the service** — OS-aware, like `just setup`: the systemd user unit on Linux, the launchd agent on macOS:

```sh
just install-service
```

On Linux that's a systemd user unit ([`packaging/systemd/deckd.service`](../packaging/systemd/deckd.service)) that starts with your graphical session and restarts on failure; on macOS a LaunchAgent ([`packaging/launchd/com.deckd.daemon.plist`](../packaging/launchd/com.deckd.daemon.plist)) that starts at login and is kept alive. Both point at this checkout, so install from your main checkout, not a throwaway worktree.

Auth is on by default — the shared password is read from (or generated at) `~/.config/deckd/password` on first start; the bind is localhost-only unless you add `--bind 0.0.0.0` (or `--bind iface:wlan0`) to the unit's `ExecStart` / the plist's `ProgramArguments`.

```sh
# Linux
systemctl --user status deckd           # check it's running
journalctl --user -u deckd -f           # follow logs
systemctl --user restart deckd          # only after a code/unit change — deck YAML hot-reloads
sudo loginctl enable-linger $USER       # optional: keep running while logged out (headless deck host)

# macOS
launchctl list | grep deckd             # confirm it's loaded
tail -f deckd.log                       # follow logs (written in the checkout)
```

**Prefer not to use `just`?** The recipes are thin wrappers; the `Justfile` has the exact commands to run by hand.

**NixOS** users can skip all of the above — the flake's home-manager module owns the same user service, and the NixOS module owns the udev rule and `input` group. See [Nix flake, NixOS, and home-manager](#nix-flake-nixos-and-home-manager).

### macOS app (experimental)

Beyond the source-checkout + LaunchAgent path above, deckd ships as a self-contained `deckd.app`: a private Python runtime, the built client, and the decks in one bundle, driven by a menu-bar UI. The target Mac needs no Python, Node, or Homebrew. Apple Silicon only for now.

#### Install

1. Download `deckd-<version>.dmg` from the [GitHub releases](https://github.com/jonocodes/deckd/releases) and drag **deckd** into **Applications**.
2. Open it once to get past Gatekeeper. Release DMGs are signed with the project's self-signed certificate (see [Code signing](RELEASING.md#code-signing)) but **not notarized** (no paid Apple Developer Program), so macOS refuses the first launch of a browser download with *"deckd" Not Opened* / *Apple could not verify…*. This happens once per install, not on every launch:
   - **macOS 15 (Sequoia) and later:** click **Done** on that dialog, open System Settings → **Privacy & Security**, scroll down to **Security**, click **Open Anyway** next to the deckd message, confirm, and enter your password. The button only appears after a blocked launch, and only for about an hour. Right-click → **Open** no longer works on these versions.
   - **macOS 14 and earlier:** right-click deckd in Applications → **Open** → **Open**.
   - **Either version, from Terminal:** remove the quarantine flag, then open it normally:

     ```sh
     xattr -dr com.apple.quarantine /Applications/deckd.app
     ```

3. Launch it. deckd runs as a menu-bar app (no Dock icon), seeds decks into `~/Library/Application Support/deckd/decks`, logs to `~/Library/Logs/deckd.log`, and serves the surface on port 8765 to your local network: `http://<your-mac>.local:8765` from a phone or tablet, `http://127.0.0.1:8765` on the Mac. The password for the surface is in `~/.config/deckd/password`. If the macOS firewall is on (System Settings → Network → Firewall), macOS may ask whether deckd may *accept incoming network connections*: click **Allow**, or phones and tablets can't reach it.
4. **Grant permissions** (next section). macOS asks for two of them on its own within seconds of launch. Without them deckd *looks* half-working: decks still follow the focused app, but the trackpad, scroll strip, and every keyboard-shortcut button do nothing, and the phone shows a missing-permission banner.
5. Open the surface on your phone or tablet. **Allow LAN access** is on by default; turn it off for localhost-only (below).

#### Grant permissions

Grants belong to `deckd.app` itself, in System Settings → **Privacy & Security**:

| permission | what breaks without it | how to grant |
| --- | --- | --- |
| **Accessibility** | trackpad pointer, click, drag, scroll strip, keyboard-shortcut buttons (System Events refuses to type for an app without it), raising a specific window | Prompted at every launch until granted: *"deckd would like to control this computer using accessibility features"* → **Open System Settings**, then turn on **deckd** in the list (the prompt has already added it). If you dismissed the prompt, choose **Grant Accessibility permission…** from the deckd menu-bar icon; it opens the same pane and only shows while the permission is missing. If deckd isn't in the list, click **+** under it and pick `/Applications/deckd.app`. The phone's banner clears within a few seconds; if buttons still do nothing after that, restart deckd (menu → Restart server, or quit and relaunch). |
| **Automation → System Events** | following the focused app (decks don't switch), keyboard-shortcut buttons (e.g. Firefox **New window** sends ⌘N) | Prompted shortly after launch, the first time deckd checks which app is focused: *"deckd wants access to control System Events"* → **Allow**. If you clicked Don't Allow, turn it on under **Automation → deckd → System Events**. |
| **Screen Recording** *(optional)* | window titles in the running-windows list (labels fall back to the app name) and `title:` deck matching on enumerated windows | Open **Screen Recording**, add `deckd.app`. |

To check, look for these lines in `~/Library/Logs/deckd.log` after a restart. A clean start has none of them:

- `Accessibility is not granted to deckd.app` → Accessibility missing (or granted to a previous build, see *Upgrading*).
- `osascript is not allowed to send keystrokes (1002)` → Accessibility missing.
- `Not authorized to send Apple events to System Events. (-1743)` → Automation missing.

The phone shows a banner while either grant is missing, and a key press refused for either one toasts straight away. An `applescript:` button that talks to another app (Music, Finder, …) needs Automation for *that* app too: macOS asks on its first press, and if it's refused the toast names the app to turn on under **Automation → deckd**. Automation can't be added with **+**: macOS lists deckd only after it has asked once. If deckd isn't listed, or System Events is on but keys still fail, run `tccutil reset AppleEvents com.deckd.daemon` and click **OK** when macOS asks again.

#### LAN access

**Allow LAN access** is on by default: the app listens on all interfaces, so the surface is at `http://<your-mac>.local:8765` (or the Mac's hostname / IP), and every client other than the Mac itself must enter the password. Untick it in the menu to make the app localhost-only. The choice is remembered across quits, reboots, and upgrades. You can also set it without the menu bar, which helps if macOS isn't showing the icon:

```sh
defaults write com.deckd.daemon AllowLAN -bool false   # localhost-only (true, or `defaults delete com.deckd.daemon AllowLAN`, for the default: LAN on)
osascript -e 'quit app id "com.deckd.daemon"'; open -a deckd   # relaunch to apply
```

The menu offers Open surface / Open decks folder / Restart server / Allow LAN access / Quit, plus **Grant Accessibility permission…** at the top while that permission is missing. Opening deckd.app again while it's already running (Finder, Spotlight, `open -a deckd`) opens the surface in your browser, so the app stays reachable even with no menu-bar icon. Without the menu, restart it with the `osascript … quit` / `open -a deckd` pair above.

#### Upgrading

macOS records each Accessibility / Automation grant against the app's code identity (its "designated requirement"). Builds signed with the project's certificate keep the same identity from version to version, so **your grants carry over when you upgrade**. Two cases still need a re-grant:

- **The first signed build after an ad-hoc one** changes the identity once.
- **Ad-hoc builds** (older releases, local builds without the certificate) are identified by their content hash, so every new build looks like a different app.

In both cases the old grants stop applying. deckd's Accessibility prompt may appear at launch, but switching on the existing entry doesn't help, because that entry belongs to the old build. The symptom is the same as never granting: decks still switch while the trackpad, scroll strip, and shortcut buttons do nothing, and the phone shows the missing-permission banner. The toggle in System Settings may still show *on*, for the old build. `codesign -d -r- /Applications/deckd.app` tells the two kinds apart: `certificate leaf = H"…"` is a signed build, `cdhash H"…"` an ad-hoc one.

To fix it, quit deckd, clear its stale entries (this only touches deckd's grants), reopen it, and grant again as above. On reopening, macOS asks for both permissions again:

```sh
osascript -e 'quit app id "com.deckd.daemon"'
tccutil reset Accessibility com.deckd.daemon
tccutil reset AppleEvents com.deckd.daemon
open -a /Applications/deckd.app
```

(In System Settings you can instead select the `deckd` row by its name, not its toggle, and press **−** under the list.) Decks, the password, and the LAN setting survive an upgrade.

#### Building it yourself

Building the app, the DMG, and signing it are maintainer topics: see [RELEASING.md](RELEASING.md#macos-app-dmg).

### Linux AppImage (experimental)

Beyond the source-checkout + systemd user unit path above, deckd can be built as a self-contained AppImage: a private Python runtime, the built client, and the decks in one file. The target machine needs no Python, Node, or checkout. Release builds run on any distro with **glibc 2.28 or newer** — Debian 10+, Ubuntu 20.04+, RHEL/Alma/Rocky 8+, current Fedora and Arch (x86_64 and aarch64; not musl distros such as Alpine). Download it from the [releases](https://github.com/jonocodes/deckd/releases); to build it yourself see [RELEASING.md](RELEASING.md#linux-appimage-and-tarball).

The AppImage is **unsigned** and deliberately **not sandboxed**: a sandbox cannot write the udev rule, see `/dev/uinput`, reach the session bus, or install the compositor plugin (see [ADR-0012](adr/0012-linux-distribution-appimage.md), which rules out Flatpak/Snap). Download it, make it executable, and run it:

```sh
chmod +x deckd-<version>-x86_64.AppImage
./deckd-<version>-x86_64.AppImage
```

It seeds decks into `~/.local/share/deckd/decks` on first run and logs to `~/.local/share/deckd/deckd.log`. It stays localhost-only until you add `--bind 0.0.0.0`, exactly like the daemon.

deckd has no window of its own — the daemon serves the surface and you use it in a browser. So how you launch the AppImage decides what you see:

- **From the GUI** (double-click in a file manager, or the app-menu entry the install helper adds): it starts the daemon and opens `http://127.0.0.1:8765/` in your default browser once the daemon answers. If deckd is **already running** (autostarted at login, or a second click), it just opens the browser and exits instead of failing on the busy port.
- **From a terminal**: it runs in the foreground like the plain daemon and opens nothing. The log says where it is listening.

`--open` / `--no-open` override the guess either way (the autostart entry passes `--no-open`, so logging in never pops a browser). The guess is "no terminal on stdin and a graphical session (`WAYLAND_DISPLAY`/`DISPLAY`) present". The browser opens the loopback URL, so it is skipped when you bind only to a LAN address or interface (`--bind 192.168.1.5`, `--bind iface:wlan0`) — open the LAN URL yourself. Like the macOS menu-bar app, the first visit shows the password gate; the password is in `~/.config/deckd/password`.

If `libfuse2` is missing (Ubuntu 22.04+/Debian 12 no longer ship it), run with `--appimage-extract-and-run` or set `APPIMAGE_EXTRACT_AND_RUN=1`.

**Updates.** AppImageUpdate, `appimageupdatetool`, and managers built on them (Gear Lever, AppImageLauncher) can update the AppImage from the latest GitHub release, downloading only the blocks that changed. Prereleases (`-rc` tags) are never offered. The menu and autostart entries point at the AppImage's path, so update it in place (`appimageupdatetool --overwrite ./deckd-<version>-x86_64.AppImage`) or re-run the install helper on the new file.

#### uinput, the focus watcher, and autostart

Two things the AppImage can't do by itself. `/dev/uinput` needs a udev rule (a root action), and the focus watcher is desktop-specific. The AppImage carries both — the rule and the GNOME/KWin sources sit under `usr/share/deckd/integration` — and a `deckd-install-system-integration.sh` is attached next to every release. Run it once, pointing at the AppImage: `pkexec` on a desktop gives the native password dialog, `sudo` is the headless/SSH fallback.

```sh
chmod +x deckd-install-system-integration.sh
pkexec ./deckd-install-system-integration.sh ./deckd-<version>-x86_64.AppImage
# headless: sudo ./deckd-install-system-integration.sh ./deckd-<version>-x86_64.AppImage
```

> **NixOS:** `pkexec` resets `PATH` to a distro default that has no system profile, so use `sudo`, or name the interpreter explicitly: `pkexec /run/current-system/sw/bin/bash ./deckd-install-system-integration.sh ./deckd-<version>-x86_64.AppImage` (the helper appends the profile to `PATH` for its own tools). Better yet, use the flake — see the [NixOS note](#nix-flake-nixos-and-home-manager) below.

It installs the udev rule, the GNOME Shell extension or KWin script for the detected desktop (override with `--desktop gnome|kde`), the deckd mark into `~/.local/share/icons/hicolor` (`Icon=deckd` on the menu and autostart entries resolves to it), an app-menu entry at `~/.local/share/applications/deckd.desktop` (launches with `--open`; skip it with `--no-menu`), and `~/.config/autostart/deckd.desktop` so deckd starts with your session (launches with `--no-open`). The rule carries `TAG+="uaccess"`, so the active session user gets `/dev/uinput` access — **no relogin needed**. For a linger/headless setup (a service that runs with no active session), pass `--add-group` to also add the user to `input`; that one does need a logout. The menu and autostart entries point at the AppImage's path, so keep it where it is (or re-run the helper after moving it).

Re-run with `--uninstall` to undo the install. It removes exactly what the helper created — recorded per user in `/var/lib/deckd/system-integration.<user>.state` — so a pre-existing `input` membership or focus extension (say, from a NixOS/home-manager install) is left alone. If the AppImage runtime never sees `--appimage-extract` (a binfmt wrapper such as NixOS's `programs.appimage` runs the payload directly), the helper falls back to the bundled launcher's `--extract-integration` and still works.

From a source checkout the same helper is `just install-system-integration` (it stages the assets and calls the script with `sudo`; pass `--desktop gnome`, `--uninstall`, etc. as extra args).

### Linux tarball

The same frozen payload as the AppImage, as a plain directory: no FUSE, nothing mounted, and a fixed install path. Pick it over the AppImage for a headless or always-on deck host, on a distro without `libfuse2`, or if you'd rather deckd run as a systemd user service than an XDG autostart entry.

Install it with the helper that sits at the top of the extracted directory — no arguments needed, it installs the tree it is in:

```sh
tar xzf deckd-<version>-x86_64.tar.gz
sudo ./deckd-<version>-x86_64/install-system-integration.sh
# desktop password dialog: pkexec "$PWD/deckd-<version>-x86_64/install-system-integration.sh"
```

It does everything the AppImage install does (udev rule, focus watcher, icon, app-menu entry) with two differences:

- The tree is **copied to `~/.local/opt/deckd`**, and everything points there, so the download can be deleted. Re-running the helper from a newer tarball swaps the tree in place and restarts the service — that is the upgrade.
- Autostart is a **systemd user service**, `~/.config/systemd/user/deckd.service` (wanted by `graphical-session.target`, `Restart=on-failure`, `--no-open`), instead of an XDG entry. It is started immediately when the helper can reach your user session, otherwise at next login. Logs: `journalctl --user -u deckd -f`. To add flags such as `--bind 0.0.0.0`, use `systemctl --user edit deckd` (a drop-in with `ExecStart=` cleared, then your own `ExecStart=%h/.local/opt/deckd/bin/deckd --no-open --bind 0.0.0.0`); upgrades rewrite the unit but leave drop-ins alone.

Switching between the AppImage and the tarball is safe: the helper removes the other channel's autostart so two daemons never race for the port. Uninstall with `sudo ~/.local/opt/deckd/install-system-integration.sh --uninstall`. To try it without installing, run `./deckd-<version>-x86_64/bin/deckd` (localhost-only, foreground).

### Nix flake, NixOS, and home-manager

The flake at the repo root builds the daemon and the client, and ships
modules for both halves of a NixOS install. The split mirrors how deckd
runs: prerequisites are system-wide, the daemon is a per-user session
service.

| Output | What it is |
|---|---|
| `packages.deckd` | daemon + built client + bundled decks + the udev rule |
| `packages.deckd-focus-gnome` / `-kwin` | the focus watcher bundles |
| `nixosModules.deckd` | system prerequisites: `uinput` module, udev rule, `input` group, `openFirewall` |
| `homeModules.deckd` | the user service: ExecStart, decks dir, password file |
| `homeModules.deckd-gnome` / `-kde` | `homeModules.deckd` plus the desktop's focus watcher |

Try it without installing anything (`nix run` serves the bundled client
and decks; auth is on by default and the password lands in
`~/.config/deckd/password`):

```sh
nix run github:jonocodes/deckd
```

A NixOS + home-manager install looks like this:

```nix
# flake.nix of your own config (needs experimental-features = nix-command flakes)
inputs.deckd.url = "github:jonocodes/deckd";

# configuration.nix
imports = [ inputs.deckd.nixosModules.deckd ];
services.deckd = {
  enable = true;
  users = [ "jono" ];    # optional: add to the `input` group (uaccess usually covers it)
  openFirewall = true;   # only needed when binding beyond localhost
};

# home.nix
imports = [ inputs.deckd.homeModules.deckd-gnome ];   # or deckd-kde
services.deckd = {
  enable = true;
  bind = [ "0.0.0.0" ];  # default is localhost-only
};
```

Then `sudo nixos-rebuild switch --flake .` and log in again after the first switch (the GNOME extension appears once the Shell restarts; the KWin script is hot-started when Plasma is running). `nix flake update deckd` moves your config to newer commits. To reach it from a phone, `nix run github:jonocodes/deckd -- --bind 0.0.0.0` works for a trial too.

`homeModules.deckd` owns:

- a **user** service (`systemd.user.services.deckd`,
  `WantedBy=graphical-session.target`) running `packages.deckd` with the
  built client and your writable decks dir;
- **decks seeding**: the bundled decks are copied into
  `~/.config/deckd/decks` on first activation and never overwritten after
  (`seedDecks = false` opts out, e.g. when the directory is in a dotfiles
  repo);
- the **password file** default (`~/.config/deckd/password`, generated on
  first start). Point `passwordFile` at a secret if you'd rather manage it.

The full option set is documented inline in the modules
(`nix/modules/home.nix`, `nix/modules/nixos.nix`); the example above
covers the ones that matter for install.

**Desktop flavours.** `homeModules.deckd-gnome` installs the
`deckd-focus@local` Shell extension via `programs.gnome-shell.extensions`;
it appears after a relogin and needs the dconf database (NixOS GNOME
enables this). `homeModules.deckd-kde` installs and enables the KWin
script on every home-manager switch, and hot-starts it when a Plasma
session is running.

**NixOS without home-manager.** `nixosModules.deckd` covers the system
half; run the daemon and watcher the classic way above
(`just install-service`, `just install-focus-extension` /
`just install-focus-kwin`), or add home-manager.

**Home-manager without NixOS** (e.g. Nix on another distro) uses the same
home-manager import; the udev rule and `input` group for `/dev/uinput` are
then yours to install (see [uinput permissions](#uinput-permissions)).

**Without flakes:** `nix profile install github:jonocodes/deckd` (or
`nix build github:jonocodes/deckd` and run `./result/bin/deckd`), then start
it yourself.

**Caveats.**

- The package builds against Python 3.12, while the declared floor is 3.11
  (see the version policy in [ONBOARDING.md](ONBOARDING.md#verification-ladder)).
- Other Wayland compositors have no focus watcher yet, so only GNOME and
  KDE flavours exist — see [Platform parity](PLATFORM-PARITY.md).
- Verify the install with `just nix-check` (or `nix flake check`): both
  build the packages, evaluate the modules, and boot the packaged daemon
  on loopback.

## Security model

deckd is remote control of your desktop. This section says plainly what protects it and what doesn't, so you can choose where to expose it.

**The password is the whole gate.** Anyone who has it can do everything a client can:

- inject keystrokes, text, pointer, and scroll into the focused window — with a terminal focused, that is command execution;
- press any deck button, including `shell` and `dbus` actions;
- write decks through the editor's write API (`PUT /decks/{id}`, `POST /decks`, `POST /decks/{id}/rename`) — so they can author a `shell` action and then press it;
- run any action once through the editor's **Try it** (`POST /actions/try`), which is the same power as saving it and pressing it.

Treat the password like an SSH key to your user account. A `confirm: true` prompt and the screen-lock input gate are guards against accidents, not against someone holding the password.

**The password does not encrypt anything.** The daemon speaks plain HTTP and `ws://`. On a LAN, the password (in the WebSocket `hello` frame, or the `X-Deckd-Password` header) and everything you send — including text typed in [manual control mode](#manual-control-mode) — cross the network in cleartext. Whoever can read that traffic can read your input and reuse the password: on WPA2-Personal Wi-Fi, anyone who knows the Wi-Fi password; on open Wi-Fi, anyone nearby; and on any network, an attacker who can redirect traffic (ARP spoofing).

**A few read-only endpoints answer without the password:** `/health`, `/diag`, `/metrics`, `/actions/recent`, `/mpris/players`, `GET /decks` (summary only), the album-art proxies, and `source: desktop` app icons (`/desktop-apps/<id>/icon`; the app *list* needs the password). They never carry the password or action payloads (no shell strings, no typed text), but they do reveal the host's identity, the focused app **including its window title**, and what's playing, to anyone who can reach the port. Web pages on other sites can't read them through your browser; see [Cross-site requests](#cross-site-requests).

### The password

Every client authenticates with one shared password, on by default. There is **no** source-address exemption: a browser on the same machine is treated exactly like a phone on the LAN. The check looks only at the password the client sends, never at its IP, so it stays correct behind a proxy (a TLS terminator, or the Vite dev proxy) without trusting forwarded headers. `--no-auth` turns it off — fine for local development, never for a LAN bind.

- **Where it lives.** `~/.config/deckd/password` (`$XDG_CONFIG_HOME/deckd/password` if set), plaintext, mode `0640`. `--password-file <path>` moves it.
- **First start.** If the file is absent, the daemon generates a random 32-character password, writes it, and logs it **once**. To choose your own, write the file before first start: `pwgen 32 | tee ~/.config/deckd/password && chmod 640 ~/.config/deckd/password`. The daemon **refuses to start** if the file is unreadable or more permissive than `0640`.
- **On the phone.** A client without the right password lands on a password screen. Tap the eye button to check what you typed and tap it again to hide the password. Once entered, the browser remembers it (per origin, so `localhost:5173` and `<host>.ts.net:5173` each ask once). There's no QR code, token file, or URL parameter.
- **`deckctl`** doesn't read the file: pass `--password` or set `DECKD_PASSWORD`.
- **Rotation:** edit the file and restart the daemon.

### Cross-site requests

A web page you visit can make your browser send requests to `localhost` or your LAN. So the daemon refuses any browser request whose `Origin` isn't its own: the page can't open the WebSocket, read the open endpoints, or reach the write API. Without that, a page could, under `--no-auth`, write a deck with a `shell` button and press it. Writes must also be `Content-Type: application/json`, which a plain HTML form can't send.

- **Same origin** means the `Origin` matches the `Host` the request was sent to, so the built client, the Vite dev proxy, and `tailscale serve` all qualify. A TLS proxy that rewrites `Host` must pass the original in `X-Forwarded-Host`.
- **No `Origin` at all** (`deckctl`, `curl`, scripts) is allowed; the password still applies.
- **`/health`** stays readable from any origin.
- A client served from somewhere else (built with `VITE_DECKD_WS`) needs `--allow-origin <its origin>`, for example `--allow-origin http://192.168.1.5:5173`.

### Bind scope

By default the daemon listens on **localhost only** (`127.0.0.1` + `::1`), so a fresh install is invisible on the LAN. To reach it from a phone, repeat `--bind` with what it should listen on ([ADR-0009](adr/0009-bind-scope-control.md)):

```sh
deckd --bind 0.0.0.0                 # every IPv4 interface (LAN)
deckd --bind 100.64.0.1              # one address, e.g. your tailnet IP
deckd --bind iface:wlan0             # every IP on an interface; survives DHCP changes
deckd --bind 127.0.0.1 --bind ::1 --bind 100.64.0.1   # combine them
```

Typos and unknown interfaces are rejected at startup rather than silently falling back. `deckctl status` (and `/health`) print the **pairing URL** to type into the phone — a wildcard bind is shown as the host's LAN address, never `0.0.0.0`. The home-manager module takes the same list as `services.deckd.bind`; see [Nix](#nix-flake-nixos-and-home-manager).

### Choosing where to expose it

| Phone/tablet is on… | Bind with | Encrypted on the wire? |
|---|---|---|
| The same machine | the default (`127.0.0.1` + `::1`) | n/a — traffic never leaves the host |
| Your tailnet | `--bind iface:tailscale0` → `http://100.x.y.z:8765` | **Yes.** Tailscale is WireGuard; the link is encrypted end to end even though the URL says `http://` |
| A home LAN you trust | `--bind iface:wlan0` (see [Bind scope](#bind-scope)) | **No** |
| A network you don't control (café, hotel, conference, shared office) | don't bind to it — use Tailscale | — |

### HTTPS is a separate question

Over Tailscale the link is already encrypted; HTTPS on top adds a browser **secure context**, which is what unlocks PWA install, Screen Wake Lock, and the clipboard. It isn't what keeps your input private. Today the daemon doesn't terminate TLS itself — put `tailscale serve` (or another TLS proxy) in front of it, as in [PWA install over HTTPS](#pwa-install-over-https-tailscale). Native `--tls-cert` / `--tls-key` flags, a `--tls self-signed` mode for connecting by LAN IP, a production Tailscale HTTPS recipe, and a startup warning for plaintext LAN binds are tracked in [#181](https://github.com/jonocodes/deckd/issues/181); warning-free HTTPS on a plain LAN with your own domain name is [#184](https://github.com/jonocodes/deckd/issues/184).

A bare LAN IP (`https://192.168.x.y`) can never get a publicly trusted certificate — certificate authorities don't issue them for private addresses — so connecting by IP means self-signed. Measured on desktop Chrome: after clicking through the warning, the page *is* a secure context (wake lock and clipboard work, unlike plain HTTP) but is **not installable** as a PWA. A self-signed certificate stops sniffing; it only stops an active attacker if you compare its fingerprint on first connect.

### Deliberately not done

- **No pairing / QR codes.** The shared password stays the only credential, so a brand-new phone can connect from another room by typing it — no trip to the desktop to scan or approve anything.
- **No in-browser encryption over `ws://`.** The client's JavaScript is itself served over plain HTTP, so an attacker who can tamper with traffic could replace it; encrypting inside the page would only stop passive sniffing. Real protection comes from an encrypted link (Tailscale) or HTTPS with a certificate the phone trusts.
- **No deckd certificate authority to install on phones.** Installing a root CA is unusual, and fetching one over plain HTTP risks trusting an attacker's CA for all your browsing.
- **Why native apps (KDE Connect, Linksy) don't have this problem:** they pin each other's keys at pairing time. A web page can't — the browser's certificate store is its only source of trust. That's the price of "any browser, nothing to install on the phone".

## Writing decks

A deck is a YAML file in the decks directory — one per app, plus a `default.yaml` fallback. The shipped decks cover `default`, `firefox`, the common terminals (`org.gnome.Console`, `foot`, `kitty`, `gnome-terminal`, `konsole`, `alacritty`, `com.gexperts.Tilix`), `vlc`, `gimp` (the whole toolbox, following GIMP's own tool slots on Linux — see [Buttons that follow the app](#buttons-that-follow-the-app-control--variants)), and the [web-app decks](#web-app-decks). Copy one as a starting point, or use the [deck editor](#deck-editor). The schema is `daemon/deckd/decks.py`: whatever passes its Pydantic models is a valid deck. A deck's **id is its file name** without the extension: `decks/youtube.yaml` is deck `youtube` ([ADR-0016](adr/0016-deck-id-is-file-name.md)). Its `match:` patterns only decide when it shows, so they can be reordered or changed freely, and two decks can share one.

```yaml
match: [firefox]           # which apps this deck covers (app_id / wm_class, or title: globs)
display_name: Firefox      # optional app badge identity — see Chrome app badge
jogstrip: true             # false hides the persistent right-side scroll strip
widgets:
  - id: new-tab
    kind: button
    label: New tab
    icon: {source: lucide, name: plus}   # lucide, simple-icons, or desktop
    color: "#1e3a8a"                     # any CSS colour; buttons only
    action: {key: "primary+t"}
  - id: gap
    kind: blank                           # an empty cell, for visual gaps
  - id: cpu
    kind: meter
    source: cpu_percent
    size: [2, 1]                          # span in cells; default [1, 1]
```

- **`match`** decides which focused app gets the deck; the deck with `match: [default]` is the fallback. Matching is on the app's `app_id` or `wm_class` (case-insensitive), or on the browser's window title for [web-app decks](#web-app-decks).
- **`widgets`** is an ordered list. The client packs it left to right and wraps, computing columns from the screen width ([ADR-0010](adr/0010-grid-reflow.md)); there are no grid coordinates, and portrait just fits fewer columns. `size: [w, h]` is the only layout input.
- **Kinds** are `button`, `blank`, `jogstrip`, `meter`, `stats`, `media` and `nowplaying` (the trackpad is a chrome mode, not a widget).
- **`icon`** is a `{source, name}` pair: `lucide` and `simple-icons` are bundled in the client; `desktop` is an installed app's own icon ([App icons](#app-icons-source-desktop)).

### Actions

A button's `action` is one primitive:

- `key: "ctrl+t"` — a keystroke or combo. Modifiers are `ctrl`, `shift`, `alt`, `super` (Cmd on macOS) and `primary`, which is Ctrl on Linux and Cmd on macOS — write `primary+z` and one deck works on both. A letter or symbol means the key that types it on the desktop's layout ([Keyboard layouts](#keyboard-layouts)).
- `shell: "..."` — run a command, fire-and-forget (the way to launch a program, e.g. `shell: firefox`). Its output and exit code are ignored.
- `terminal: true` — open your terminal (`$TERMINAL`, else the first common one found). It takes no command; use `shell:` to launch a specific program.
- `url: "https://…"` — open in the default browser (`http`, `https` and `file` only).
- `text: "hello"` — type a string into the focused window. `text_mode: paste` pastes it via the clipboard instead (restoring the old clipboard a second later unless `restore_clipboard: false`); strings the desktop's keyboard layout can't type, such as emoji, fall back to paste unless `text_mode: simulate` is set, in which case those characters are dropped. On Linux, paste needs `wl-clipboard` on Wayland or `xclip`/`xsel` on X11 (the Nix package bundles them); without one, it types instead.
- `raise: "firefox"` — bring a running app to the front, matched case-insensitively against its window class or app id (on macOS its name, bundle id or executable). On macOS the whole app comes forward rather than one window. GNOME, KDE and macOS; X11 ignores it. On GNOME it needs a recent focus extension: after installing or updating the extension, log out and back in, or `raise:` does nothing.
- `dbus: "service:path org.Interface.Method args…"` — call a D-Bus method (Linux, needs the `[dbus]` extra). System-bus services (`login1`, `systemd1`, …) are detected from the interface name. Without the `service:path` prefix, deckd calls whichever bus name is the longest prefix of the interface (`org.freedesktop.login1.Manager.Suspend false` goes to `org.freedesktop.login1`); add the prefix when the service lives somewhere else. Arguments are typed from the method's introspected signature (`true`/`false`, numbers, strings); container types can't be written in a deck.
- `applescript: …` — run an AppleScript (macOS; the counterpart to `dbus:`). It isn't run through a shell, so quotes need no escaping; use `applescript: |` for a multi-line script. A script gets 10 s before it's stopped. The first time a script talks to an app, macOS asks whether deckd may control it; a refusal shows as a toast naming the app to allow. On Linux it logs and does nothing, so one deck can carry both.

Errors from an action go to the daemon log, not the phone, except OS permission refusals, which toast.

**Macros** chain steps in one press. Each step is `{type, value}` with `type` one of `key`, `shell`, `dbus`, `applescript`, `url`, `text` or `delay` (milliseconds). A macro stops at the first failing step unless it sets `continue_on_error: true`. See the `macro-example` in `decks/default.yaml`.

### Keyboard layouts

Keys and typed text follow the keyboard layout the desktop is using, so a deck written on one layout works on another ([ADR-0017](adr/0017-keys-follow-the-keyboard-layout.md)):

- **Letters and symbols** in `key:` mean the key that types them: on a German desktop `primary+z` presses the key labelled Z, where QWERTY has Y. A symbol that needs Shift or AltGr gets it (`ctrl+@`).
- **Digits and named keys** (`f4`, `enter`, `left`, `minus`, …) are the same physical key on every layout.
- **Text** (`text:` and manual control) comes out as written, including accented letters the layout has.

On Linux the daemon reads the active layout from GNOME or KDE, else `setxkbmap` (X11), else `localectl`, and picks up a layout switch within a couple of seconds. If it reads the wrong one, start it with `--keyboard-layout de` (XKB notation: `de(nodeadkeys)`, `us(intl)`). It needs libxkbcommon, which every Linux desktop has; without it typing assumes US. `deckctl diag` shows what was detected under `input.keyboard_layout`.

On macOS text is typed as characters, so the Mac's layout doesn't matter; combos go through System Events, which follows the layout too.

### Confirming dangerous actions (`confirm: true`)

Mark a button (or a macro widget) as dangerous by adding `confirm: true`. On press the daemon **withholds** the action and asks the phone to confirm; it runs only on Confirm. The widget also carries a red border + ⚠ badge at rest, so danger reads at a glance before any press.

```yaml
- id: rm-all
  kind: button
  label: Remove all
  confirm: true                # require a confirmation before running
  action:
    shell: "rm -rf ~/Downloads/tmp"

# A macro is gated as a whole — one confirm covers every step.
- id: full-reset
  kind: button
  label: Full reset
  confirm: true
  macro:
    steps:
      - type: key
        value: "ctrl+alt+Delete"
      - type: shell
        value: "systemctl --user restart deckd"
```

- Opt-in only: the daemon never decides on its own that an action is dangerous.
- Only on a widget with an `action` or a `macro`, and it gates the main press only (media transport is never gated).
- **Silence means no.** The daemon decides, not the client: an unanswered prompt expires after about 30 s, the action is dropped, and the prompt disappears with it, so a visible prompt is always a live one.
- In the prompt, `Enter` confirms and `Esc` cancels. Cancelled and expired prompts show up in `/actions/recent`.
- The screen-lock gate (`--allow-while-locked` in [REFERENCE.md](REFERENCE.md#flags-worth-knowing-about)) applies when the action would run, not only at the press: if the screen locks while the prompt is up, confirming is refused.

It's a guard against accidental taps, not against someone who has the password (see [Security model](#security-model)).

### Web-app decks

A deck normally claims a desktop app by putting its `app_id`/`wm_class` in the
`match:` list. A deck can also claim a **website** with a `title:` token — a
case-insensitive glob matched against the focused browser's *window title*
(any whitespace, including the non-breaking spaces some sites put in their
titles, matches a plain space):

```yaml
match:
  - "title:*- YouTube*"   # any tab whose title ends in "- YouTube"
```

When the focused app is a browser, a `title:` match outranks a generic
browser deck (so `youtube.yaml` wins over `firefox.yaml`), and falls back to
the browser deck when no site matches. The buttons are ordinary actions —
the shipped `decks/youtube.yaml`, `decks/netflix.yaml`, `decks/prime-video.yaml`,
`decks/disney-plus.yaml`, `decks/apple-tv.yaml`, `decks/google-meet.yaml`
and `decks/gmail.yaml` drive each site's own keyboard shortcuts (`key: k`,
`key: s`, …), so no special capability is needed beyond a deck file. (Gmail
ships with its shortcuts off: turn on Settings → General → "Keyboard
shortcuts on".)

The same idea also turns a site into an **on-screen musical keyboard**:
`decks/musicca.yaml` matches `title:*Musicca*` and fires the letter/number
keys that [Musicca](https://www.musicca.com/piano)'s keyboard instruments listen
for (top letter row = white keys, number row = black keys). Because Musicca's
piano and synthesizer share one mapping, a single deck plays both — and any
other site using the same mapping, once you add its title to `match:`. It's just
keystrokes (no MIDI/velocity).

**This is a heuristic.** Desktop focus backends can only see the browser's
window title, never the active tab's URL, so:

- a site is only matchable if its name appears in the `<title>`;
- sub-pages of the same site can't be told apart (both share a title suffix);
- the match breaks silently if a site changes how it formats its title;
- when several site decks match one title, the first by filename wins — so a
  YouTube trailer titled "… | Disney+ - YouTube" gets the Disney+ deck
  (harmless in practice: YouTube's player takes the same Space/F/M/arrow keys).

Reliable URL/domain matching is planned via a browser extension
([#90](https://github.com/jonocodes/deckd/issues/90)).

### Per-platform overlay

The daemon also loads a sibling directory next to `--decks-dir` whose name is suffixed with the current platform: `decks.macos/` on macOS, `decks.linux/` on Linux. A missing overlay is fine (the most common case). Overlay entries load first and **replace** any base entry with the same `id` — so `decks.macos/firefox.yaml` overrides `decks/firefox.yaml` on Mac without you touching the shared base. The watcher also watches the overlay dir, so edits reload live. Pass `--no-overlay` to skip the overlay even when it exists (debugging, cross-platform checkout debugging, etc.).

Most decks don't need one: a shortcut that is Ctrl on Linux and Cmd on macOS is written `primary+…` and works on both (the GIMP deck is one file for this reason). Use an overlay only when the keys really differ. `decks.macos/firefox.yaml` exists for back/forward, which are `alt+Left` / `alt+Right` on Linux but `super+[` / `super+]` on the Mac. Since an overlay replaces the whole deck, a test (`test_macos_firefox_deck_differs_only_in_back_and_forward`) keeps the rest of the two copies identical.

### Chrome app badge

The bottom strip's app badge carries the focused app's brand identity, sourced from the active deck's YAML — three optional top-level fields the daemon relays opaquely to the client:

- `display_name: Mozilla Firefox` — the human-readable label shown instead of the raw `match` token. Without it the badge falls back to the match token.
- `theme: "#ff7139"` — any CSS colour string (hex, `hsl(...)`, named); tints the badge border and a thin accent stripe along the top edge of the bottom chrome, so the focused app reads at a glance from across the room.
- `icon: { source: simple-icons, name: firefox }` — the same `{source, name}` dispatch widgets already use (ADR-0006); reuses the bundled Lucide + Simple Icons sets, so badging a new app is a YAML edit with no client/daemon rebuild.

A deck with none of these keeps the chrome unchanged (the badge is just the bold app name). The daemon never *derives* an icon on its own, from `.desktop` files or the web. Presentation stays in user-owned config, exactly like per-widget `color`. A deck can explicitly opt in to the app's own icon with `source: desktop` (see [App icons](#app-icons-source-desktop)). See ADR-0007 and ADR-0014 for the full rationale.

```yaml
match:
  - firefox
display_name: Firefox
theme: "#ff7139"
icon:
  source: simple-icons
  name: firefox
widgets:
  - ...
```

### App icons (`source: desktop`)

Besides the bundled Lucide glyphs and Simple Icons logos, any widget or badge `icon` can name an installed app's own full-colour icon, the one your dock shows:

```yaml
icon:
  source: desktop
  name: com.gexperts.Tilix   # Linux: the .desktop file's basename
# name: org.mozilla.firefox  # macOS: the app's bundle id
```

**This is opt-in only.** deckd never swaps in a host icon by itself. The shipped decks and every default keep their bundled icons. In the deck editor, the icon picker's **Apps** tab lists installed apps so you don't need to know the id.

On Linux ([ADR-0014](adr/0014-desktop-app-icon-source.md)) `name` is the `.desktop` file's basename; deckd finds it in the XDG data dirs, Flatpak exports and Nix profiles, and shows its `Icon=` from the `hicolor` theme or `pixmaps/`.

On macOS `name` is the app's bundle id (e.g. `org.mozilla.firefox`, `com.apple.calculator`; find one with `osascript -e 'id of app "Firefox"'`). deckd looks in `/Applications`, `/System/Applications` and `~/Applications`, one level of subfolders deep, and caches converted icons in `~/Library/Caches/deckd/app-icons/`.

Either way, a newly installed app shows up within 30 seconds, no restart needed.

Things to know:

- **Portability.** A deck naming a `desktop` icon only renders it on hosts with that app installed. Elsewhere you get the usual missing-icon placeholder. Ids are per OS and case-sensitive. A Linux desktop id and a macOS bundle id sometimes match (the Firefox Flatpak and Firefox for Mac are both `org.mozilla.firefox`) but often don't (VLC is `org.videolan.VLC` on Flathub, `org.videolan.vlc` on macOS), so a deck shared between the two may show a `desktop` icon on only one of them. Windows resolves nothing yet, so the Apps tab is empty there.
- **Full colour.** These icons keep their own colours. They ignore the button's text colour, and in the badge they skip the themed circle. A few icons are dark (Tilix, for one) and are hard to see on the default dark button. Give that button a lighter `color` or pick a different icon.
- **Your icon theme isn't used.** deckd shows the app's own `hicolor` icon, so a theme like Papirus that restyles your dock won't restyle deckd. On macOS a custom icon you pasted onto an app in Finder isn't used either, for apps that ship an `.icns`.
- **Demo mode.** With no daemon (`?demo=` / `?playground`), a few bundled fixture icons in `client/public/demo-app-icons/` stand in. `?demo=apps` shows them mixed with the other sources.

### Buttons that follow the app (`control` / `variants`)

On Linux a button can mirror one of the focused app's own toggle buttons ([ADR-0015](adr/0015-app-state-from-accessibility.md)). The shipped GIMP deck does this for the whole toolbox: the button for a tool slot lights up while that tool is active. When you switch the slot to another tool in GIMP (hold the toolbox button and pick one, or press the tool's key), the deck's button switches to that tool's label, icon and shortcut.

```yaml
- id: paintbrush
  kind: button
  label: Paintbrush
  icon: {source: lucide, name: paintbrush}
  action: {key: p}
  control: "Paintbrush Tool*"            # lit while this app toggle is checked
  variants:                              # other tools that share the slot
    - {control: "Pencil Tool*", label: Pencil, icon: {source: lucide, name: pencil}, action: {key: n}}
    - {control: "Airbrush Tool*", label: Airbrush, icon: {source: lucide, name: spray-can}, action: {key: a}}
```

- **`control`** is a case-insensitive glob matched against the labels of the app's toggle buttons, as the app publishes them on the desktop's accessibility bus (the one screen readers use). A toggle's label is its accessible name, else its description, else its parent's description. In GIMP that last one is "Pencil Tool: Hard edge painting…", hence `"Pencil Tool*"`.
- **`variants`** are other **faces** for the same slot. Each has its own `control` and `action`, plus an optional `label`, `icon` and `color`. A face is complete: fields it leaves out render blank, not borrowed from the default face. The daemon shows the face whose `control` is on screen (a checked one wins) and lights it if checked. A press runs the action of the face on screen, so tapping the paint slot while GIMP shows Pencil selects Pencil.
- Button-only, and not combined with a `macro`. A button with `variants` needs its own `control` too.
- **No plug-in, nothing to install.** The daemon reads the accessibility bus with `dbus-fast` (the same `[dbus]` extra as `dbus:` actions). It does this only while a deck with such buttons is on screen. It finds the app through the deck's own `match` tokens: `org.gimp.GIMP` (Flatpak) matches a `gimp` deck.
- **Linux only.** On macOS, and with any app that publishes nothing, the buttons stay static: their own face, never lit.
- **Finding labels for a new deck:** run the app, then `python scripts/probe_app_state.py <app>` to list its toggles (`*` = checked), or `--deck decks/<app>.yaml --watch` to see the faces deckd would push update live as you click around. `--list` shows every app on the bus.

### Live widgets (`meter` and `stats`)

A deck can include widgets that display values pushed by the daemon in real time. A `meter` is a numeric readout with a horizontal bar; a `stats` widget (below) lists several readings. A meter looks like a button in the grid, doesn't react to taps, and renders the value the daemon keeps pushing on the bound sensor source.

```yaml
- id: cpu_percent
  kind: meter
  label: CPU
  icon:
    source: lucide
    name: cpu
  source: cpu_percent  # daemon-side sensor name
  min: 0               # bar's left edge (default 0)
  max: 100             # bar's right edge (default 100)
```

The daemon polls the sensor and pushes each change to the phone. The bar fills proportionally between `min` and `max` and is color-graded cool→hot so a glance tells you whether the number is OK before you read it.

Built-in sensors (all from `psutil`, polled every second; CPU frequency and battery would be easy additions):

| Source         | What it shows                                                       |
|----------------|---------------------------------------------------------------------|
| `cpu_percent`  | Whole-system CPU utilisation (the first reading is `0`: no baseline yet) |
| `mem_percent`  | Memory used / total                                                 |
| `swap_percent` | Swap used / total (`0` with no swap)                                |
| `disk_percent` | Root filesystem (`/`) used / total                                  |

A `stats` widget shows several sources at once as a compact list of `label: value` rows, without bars (`metrics: [{source: cpu_percent, label: CPU}, …]`; see `decks/default.yaml`).

#### Why no CPU temperature?

We deliberately don't ship a `cpu_temp` source. The short version is that **Apple Silicon doesn't expose a stable, unprivileged CPU temperature API**:

- `psutil.sensors_temperatures()` has **no macOS backend at all** (verified against the upstream source — there's no IOKit call, no SMC probe, no entitlement handling).
- `osx-cpu-temp` (Homebrew, ~100 lines of C) and `istats` (the `iStats` Ruby gem) both read classic Intel SMC keys (`TC0P`, `TC0D`, `TC0E`). Apple Silicon uses a completely different sensor namespace that Apple doesn't document and that changes per SoC generation; the brew arm64 bottle exists because the binary compiles and runs, not because it returns valid temperature data.
- The only reliable M-series source is Apple's own `sudo powermetrics`, which requires root, an undocumented/unstable output format, and either a privileged helper or interactive sudo prompts.

Net result: a cross-platform `cpu_temp` source would either silently fail on most Apple Silicon Macs (deceptive) or require a deployment story heavier than the rest of deckd put together (overkill). `cpu_percent` and `mem_percent` cover the same "is the box healthy" use case and work on every Linux + every macOS without any per-OS install step. Users who really want CPU temp on Linux specifically can keep a custom deck pointing at `/sys/class/thermal` (we removed the in-tree reader because nothing on macOS could share the code path; bringing it back is a small PR).

The meter rendering is a regular cell in the grid (it picks up `--content-scale` and the user's Button-size preference like every other widget). When the daemon hasn't pushed a value yet, the cell renders "—" with the bar at 0% and a dashed border so you can see at a glance it's waiting.

Append `?demo=meter` to the client URL to see simulated CPU and memory readings change every second. You can try the meters without sensors or a running daemon.

### VLC media widgets

The `media` kind is a single responsive composite widget. It uses configured keyboard actions by default, so basic play/pause remains available without extra VLC configuration. Add `media_http` to receive live playback state, timestamps, volume, and text metadata from VLC's local HTTP interface:

```yaml
- id: vlc-media
  kind: media
  size: [4, 2]
  controls: [play, volume, position]
  action: {key: space}
  volume_down_action: {key: volumedown}
  volume_up_action: {key: volumeup}
  media_http:
    host: 127.0.0.1
    port: 8080
    password_ref: VLC_HTTP_PASSWORD
```

#### Configure VLC HTTP

In VLC, open **Tools → Preferences → Interface** and select **Web** under **Main interfaces**. Under **Interface → Main interfaces → Lua**, set the **Lua HTTP password**, save, and restart VLC. VLC's HTTP interface listens on port `8080` by default.

For a Flatpak VLC installation, starting it explicitly is useful for testing:

```sh
flatpak run org.videolan.VLC \
  --extraintf=http \
  --http-host=127.0.0.1 \
  --http-port=8080 \
  --http-password=dummy
```

Keep the HTTP interface bound to localhost unless remote access is specifically required. Export the same password before starting deckd:

```sh
export VLC_HTTP_PASSWORD=dummy
```

Verify VLC independently before debugging deckd:

```sh
curl -u ':$VLC_HTTP_PASSWORD' \
  http://127.0.0.1:8080/requests/status.json
```

A successful response is JSON with fields such as `state`, `time`, `length`, `volume`, and `information.meta`. A `401 Unauthorized` response means VLC is running but the supplied password does not match the active Lua HTTP password. If the endpoint cannot connect, enable the Web interface, confirm VLC was restarted, and check that port `8080` is listening.

The daemon polls this endpoint once per second and forwards changed values to the client over its WebSocket. Volume and seek commands use the same HTTP interface; play/pause remains the configured keyboard action. Without `media_http`, a media widget renders keyboard-only `−`/`+` controls backed by `volume_down_action` and `volume_up_action`; with HTTP configured, it preserves the live volume slider. If VLC HTTP becomes unavailable, live values are explicitly shown as unavailable. The password is never stored directly in deck YAML, and `password_ref` must name a non-empty environment variable.

#### Album art

The media cell shows cover art in its centre, falling back to the VLC logo when none is available. Because the phone can't read the daemon host's local art cache or hold VLC's password, the daemon proxies the image: the client requests `/media/<widget-id>/art` (unauthenticated — album art is low-value and an `<img>` tag can't carry the password header) and the daemon streams back the current item's art. The URL is cache-busted per track, so the browser fetches each cover only once.

Art sources are chosen with `art_source` (default `[vlc]`):

```yaml
  art_source: [vlc, itunes]
```

- `vlc` — VLC's own art (embedded tags or its art cache; enable VLC's *album-art download policy* if you want VLC itself to fetch online art).
- `itunes` — when VLC has no art, the daemon looks the cover up via Apple's public iTunes Search API using the track's artist/album/title. This is opt-in because it **sends that metadata to a third party**; drop `itunes` to keep all metadata local. Results (including misses) are cached in memory, so a track is looked up at most once.

> On some setups (e.g. NixOS) Python's TLS can't find a CA bundle, which makes the HTTPS lookup fail silently (art just falls back to the logo). If that happens, set `SSL_CERT_FILE` / `NIX_SSL_CERT_FILE` for the daemon.

### Live reload

Deck YAML is watched by the daemon itself — any edit under the decks directory is picked up automatically and pushed to every connected client; no `deckctl reload` needed. A broken save (bad YAML, schema violation) is trapped: the daemon keeps the last-good decks live and the client shows the error in place of the grid until the next good save. (Editing the daemon's Python is a development topic; see [ONBOARDING.md](ONBOARDING.md#dev-loop).)

## Using the client

### Client chrome

Every deck renders inside a persistent **chrome** shell that the daemon does not know about:

- **Bottom strip** (always visible): the current app badge (optionally a branded icon + `display_name` + `theme` colour from the deck's YAML, see [Chrome app badge](#chrome-app-badge)), a connection dot (live / reconnecting / disconnected) whose text label collapses to just the dot when the strip is too narrow for it (portrait phones) and returns on rotation to a wider viewport, a `manual control` button that swaps the main area for the combined trackpad + IME surface (see [Manual control mode](#manual-control-mode)), a `now playing` button (when enabled — see [Now playing](#now-playing)), a `running programs` button (see [Running programs](#running-programs)), a `fullscreen` button that toggles the browser's fullscreen mode, and a `settings` button (see [Client tuning](#client-tuning)). To keep the strip uncluttered on narrow screens, the daemon-driven buttons appear only when they're actionable: `manual control`, `now playing`, and `running programs` all require a live connection, so they're hidden while disconnected (leaving the badge, status, `fullscreen`, and `settings`); `now playing` additionally appears only when a media session is present (playing or paused), staying out of the way when there's nothing to control. (`fullscreen` and `settings` are client-side, so they stay put regardless of connection.) The deck editor is reached from the `settings` view rather than the strip (see [Deck editor](#deck-editor)).
- **Right-side jogstrip** (always visible): a full-height scroll strip that works the same as the in-grid `jogstrip` widget. A deck can suppress it with `jogstrip: false` at the YAML top level.

The deck fills the rest: its widgets reflow to the screen in list order (see [Writing decks](#writing-decks) and the in-app **How layout and sizing work** explainer).

### Feedback and recovery

Every non-happy state explains itself in plain language rather than leaving a stale or dead surface:

- **Reconnecting / disconnected** — when the socket drops, or stops answering without closing (a phone waking from sleep, a Wi-Fi handoff, a stuck daemon), an overlay sits over the last-rendered deck naming the attempt count and the last error (e.g. *Attempt 3 — daemon not reachable*). While the client is retrying it offers **Cancel** to pause the auto-retry loop; once paused (or when the socket is closed) it offers **Retry** to reconnect immediately. The bottom-strip connection dot keeps showing live / reconnecting / disconnected alongside it.
- **Screen locked / asleep** — the full-surface lock takeover names the cause (*Screensaver or lock screen active on ‹host›*) and states that input is held until you unlock. The soft "asleep" banner shown for a blank that hasn't locked says *suspend or display blank*, and a press wakes the machine.
- **Deck errors** — a deck that fails to load (bad YAML or a schema violation) replaces the grid with the pydantic detail plus a plain-language line naming the deck and the offending widget (`Couldn't load the "firefox" deck. Widget "back" is invalid.`) and a **Return to focused app** button that clears a pinned chrome view. A chrome view that no longer resolves shows *That view isn't available on this daemon.* with the same button.
- **Missing permissions** — when the daemon knows input will fail silently because an OS permission is missing (today: macOS Accessibility or Automation → System Events not granted), a banner above the grid names the problem, what won't work (*trackpad & clicks, scrolling, key presses, raising windows from the list, switching decks with the app in front*), and the exact fix, including the app to grant and the System Settings path. Pressing a key button the OS refuses also shows a toast at once (*Key press blocked: deckd.app needs Accessibility permission.*). It clears by itself a few seconds after you grant the permission, with no reconnect needed. **Dismiss** hides it for the rest of this page session. `deckctl diag` shows the same list under `health`.
- **Media errors** — a media command the daemon couldn't deliver (player gone, method rejected, or no reply within 2 s — a hung or stopped player) surfaces a non-blocking toast naming the player (`VLC media player — player disappeared`) with **Retry** (re-sends the last command for that player) and **Dismiss**.

Each of these is announced through the client's `aria-live` region, and every animation is suppressed under `prefers-reduced-motion: reduce` or the in-app *Reduce motion* setting.

### Manual control mode

Tap the `manual control` button in the bottom chrome and the deck area is replaced by a single combined surface: a **trackpad** for cursor movement and a **keyboard passthrough** for typing into the currently-focused desktop app, both live at the same time. No mode switching. The trackpad handles pointing and clicking, and a small **strip at the top** of the surface hosts the few keys mobile IMEs can't produce (Esc, Tab, arrows) plus a keyboard-icon toggle that raises the phone's soft keyboard when you want to type. When the IME is open you can still drag on the trackpad area to move the cursor — the two coexist.

Manual control covers the long tail decks don't: URL bars, chat boxes, ad-hoc commands, plus anywhere you'd normally reach for a trackpad. Known per-app shortcuts stay in decks as buttons.

**Trackpad gestures:**


| Gesture                                                      | Action                                                            |
| ------------------------------------------------------------ | ----------------------------------------------------------------- |
| One-finger drag                                              | Move the desktop cursor (relative motion, like a laptop trackpad) |
| Quick tap (< 250ms, < 10px)                                  | Left click                                                        |
| Two-finger tap (both down, both up together)                 | Right click                                                       |
| Tap-and-a-half (tap, then touch again within 400ms and drag) | Left button held during the drag; release on finger lift          |


The helper strip is a 4×2 keypad — the four arrows on the top row, and `esc` / `tab` / a sticky `ctrl` / the IME toggle on the bottom — with every key at the 44px touch minimum. The right-side jogstrip stays available for scrolling while you're pointing. Tap `ctrl` to arm it (it highlights); the next key or typed character is then sent as a `ctrl+…` combo and the modifier clears — tap it again to cancel.

**Keyboard passthrough** is opt-in: the IME is closed when you enter manual control. Tap the keyboard-icon button on the strip to raise the phone's soft keyboard; tap it again to dismiss. While the IME is open, what you type goes to the focused desktop app by the same path deck `key` actions use, and you can still move the cursor on the trackpad.

- **The IME does the typing.** Letters, symbols, autocorrect, swipe-typing — whatever the IME commits is what the desktop gets. Enter and Backspace are sent as keys.
- **Minimal strip.** Mobile keyboards have no Esc / Tab / arrow keys, so the strip at the top of the surface sends those as named combos. Longer combos belong in decks.
- **Follows the desktop's layout.** Each character is typed with the keys that produce it on the desktop's [keyboard layout](#keyboard-layouts). On Linux, a character the layout has no key for (emoji, CJK, `é` on a US layout) is logged and dropped; macOS types any character.
- **Focus guard.** Injected keystrokes land on whatever window has desktop focus. If that's the deckd client itself (you opened the client on the same machine as the daemon), the daemon drops the typing rather than feed the client's own input back into itself.
- **Physical keyboards.** A Bluetooth keyboard paired to the phone works with no extra setup.

> ⚠️ **Security.** The keyboard passthrough is a remote text-injection primitive — with a terminal focused it is arbitrary command execution. The shared password gates it but doesn't encrypt it; read the [Security model](#security-model) before exposing the daemon beyond localhost.

### Now playing

Now playing is a global media-control surface that works independently of the focused app: it lists every media player the desktop exposes over MPRIS (VLC, mpv, Spotify, Firefox and Chrome tabs, …) and gives each a prev / play-pause / next transport. Tapping a player opens a full-screen view of it. It's a *chrome view* — a full-bleed panel that replaces the deck area, reached from the bottom chrome — and it stays put across focus changes until you leave it.

It's separate from the [VLC media widget](#vlc-media-widgets): that one is per-VLC and lives in the VLC deck; now playing is per-host. A user with both sees each in its own place, not interfering. Now playing is Linux-only; macOS has no MPRIS (see [PLATFORM-PARITY.md](PLATFORM-PARITY.md)).

#### Enable it

Drop a deck that declares the `nowplaying` widget kind into your decks directory. The shipped `mpris.yaml` is exactly this:

```yaml
match: [mpris]
display_name: Now playing
widgets:
  - id: browser
    kind: nowplaying
    size: [4, 2]
```

`mpris` isn't a real app: it's the name the chrome view is addressed by. A daemon with no `nowplaying` deck never connects to the session bus for media at all.

Once the deck is loaded (decks hot-reload), the bottom chrome gains a **music-note button**, shown while a player is present. Tapping it pins *this* phone to the view; tapping it again returns to the focused app's deck. A second phone keeps following focus. A small green dot pulses on the button whenever any player is playing, so a phone on the desk shows "something is playing" without opening the view. Where now playing can't work (macOS, or Linux without the `[dbus]` extra) the button is hidden, and a bookmarked `/now-playing` says "now playing: unsupported on this platform".

#### The list

One row per player, in the same order as GNOME's own media widget. A player that quits drops out within about a second; the `playerctld` multiplexer is left out, since it would only duplicate another row. Each row has:

- the player's name (e.g. "Firefox", "VLC media player") as a header, when it publishes one;
- cover art, when the player publishes it (falling back to the player's brand icon, then a disc glyph);
- title and artist;
- previous / play-pause / next, each greyed out when the player says it can't do it;
- a thin progress line along the bottom, when the player reports a track length (live streams get none). It moves on its own between updates.

A player that says it can't be controlled at all is **view-only**: its row is tagged "view only" and every control is disabled. Nearly every player claims full control (see [`docs/research/mpris-capabilities.md`](research/mpris-capabilities.md)), so this is rare. With only one player, the view skips the list and opens straight onto it.

Some players forget a track's length for a moment — Firefox on YouTube does after any seek — and deckd keeps the last known length so the progress line doesn't vanish or jump to the start. It only knows lengths it has seen: if deckd starts while a Firefox tab is already past a seek, that row looks live until you pause and play it once in the browser.

#### Expanded player

Tapping a row's name, art or title opens a **full-screen player** for it (the bottom chrome stays). It shows big cover art, title and artist, an `Album · Track 3` line (whichever parts the player publishes; browsers and mpv never send a track number), a position scrubber, and previous / back 10 s / play-pause / forward 10 s / next.

- **Scrubber.** Drag and let go: one seek is sent when you lift your finger, and updates from the player don't fight your thumb while you drag. Keyboard arrows seek one step per press. With no track length (a live stream, or a page that doesn't say, like Disney+ in Firefox) the scrubber is replaced by a red **● LIVE** tag and the ±10 s skips are hidden, since there's nothing to aim at. If a page ignores the skips, use its deck's keyboard shortcuts.
- **Volume.** A slider for that player's own volume (not the system volume), when the player reports one — never for browser players: Chrome ignores the setting and Firefox un-mutes the tab when it's written. Use the page's own control or the system volume there.
- **Speed.** Chips from `0.75×` to `2×`, on players that publish a real speed range — in practice VLC and mpv. The highlighted chip moves only when the player confirms the new speed.
- **Bring to front.** The app name in the header is a button that shows the player on the desktop. deckd raises the player's window itself where it can find it among the open windows (the same raise as the [running programs list](#running-programs)), and otherwise asks the player to raise itself. It's refused while the screen is locked, a browser raises its most recently used window (which may not be the playing tab), and with neither route available the name is plain text. Asking the player is the fallback because many (Chrome, Spotify, mpv) report success and do nothing. Finding the window by process needs GNOME extension 7+ or the current KWin script; older ones fall back to matching by name.
- **Back.** `‹ Players`, the browser back button and Android's back gesture all return to the list. If the player quits while open, the view drops back to the list (or to the remaining player).

A view-only player shows a banner and disables every control. When a command can't be delivered (the player vanished, refused, or didn't answer in 2 s), the phone toasts with **Retry**; see [Feedback and recovery](#feedback-and-recovery).

#### Album art

The phone can't read the host's local art cache or carry a player's credentials, so the daemon serves each player's cover itself. It handles the three shapes players publish (a local file, an `http(s)` URL it fetches server-side, or an inline `data:` image). Art is served **without** the password — it's low-value, an `<img>` tag can't send the password header, and the daemon only ever serves art derived from the player's current metadata — and is cache-busted per track, so each cover is fetched once.

Browsers hand over small art: at most 150 px from Chrome, and about 336×188 from Firefox for a YouTube video. When Firefox is on a YouTube watch page, it also reports the page URL, and the daemon then fetches YouTube's 1280×720 thumbnail for that video from `i.ytimg.com`. That is the server YouTube already loaded the page's images from. If the video has no HD thumbnail, the daemon serves Firefox's own copy. YouTube Music is left as is, because its own art is the square album cover.

#### Configuration knob

```yaml
- id: browser
  kind: nowplaying
  size: [4, 2]
  empty_state: show         # or "hide"
```

`empty_state: show` (the default) renders a "Nothing playing" row when no players exist; `hide` collapses the cell. It only covers the *transient* "nothing playing right now" case — a host that can't run MPRIS at all always says "unsupported on this platform", because a blank screen would answer the question with silence.

The chrome-view mechanism (how a client pins a view the daemon serves) is [ADR-0008](adr/0008-chrome-view-carveout.md); the expanded view's design mockup is [docs/mockups/nowplaying-expanded.html](mockups/nowplaying-expanded.html).

### Running programs

A second chrome view lists every open window on the host. Tap the deck-grid button in the bottom chrome and the deck area is replaced with one row per window, labelled by the deck that window would get (Firefox's row reads "Firefox", with the Firefox icon). A window no deck claims shows its raw class or title with a generic glyph — not a guessed brand icon, because the list is per window and two windows of the same unbranded app shouldn't look like one. Tapping a row raises that window and closes the list.

It works on **GNOME, KDE Plasma and macOS**. X11 can't list windows, so there the view shows "running programs: unsupported on this platform"; an idle desktop shows "no running programs" instead, so the two cases read differently. On macOS, windows that are minimised or on another Space aren't listed, rows are labelled by app name unless deckd has Screen Recording permission, and macOS's own agents (permission prompts, Control Center) are left out. See [PLATFORM-PARITY.md](PLATFORM-PARITY.md).

The view needs the shipped `decks/windows.yaml` (an empty deck the chrome view pins to). Labels follow deck edits on the next refresh, with no restart.

### Deck editor

Open **settings** and tap the prominent **Edit deck** button at the top to build and edit decks in the browser — no hand-editing YAML. (Editing is occasional, so its launch point lives in settings rather than taking a permanent slot in the bottom chrome; the `4` keyboard shortcut still opens it directly.) Like manual control and now playing, it's a chrome view that swaps in over the button grid.

- **Palette** — pick a widget kind (button, meter, stats or blank) to append it to the deck.
- **Reflow canvas** — widgets render exactly as the live deck does (ADR-0010, ordered-list reflow). Drag to reorder, adjust a widget's `size` span, and toggle the deck's `overflow` mode; the canvas repacks as you go.
- **Properties panel** — edit the selected widget's `label`, `icon` (via a searchable picker with Lucide, Brands (Simple Icons) and Apps tabs; Apps lists the host's installed apps, see [App icons](#app-icons-source-desktop)), `color`, and its `action`. Macros aren't editable yet. The key-combo field autocompletes from the key names deckd understands and flags an unknown one (which deckd would otherwise skip silently), and **Try it** runs the action as entered, unsaved, on whatever window has desktop focus: tap it on the phone while the target app is focused on the desktop to check a key works before you save. `color` offers a native colour swatch plus one-tap presets, alongside a free-text field that still accepts any CSS colour string; values the swatch can't hold (named colours, `hsl(...)`, `#RRGGBBAA`) show as a read-only preview and stay editable as text. Clearing the field unsets `color`. Fields the editor doesn't model yet are passed through opaquely, so editing a deck never drops hand-authored config.
- **New decks** — create a deck from scratch, setting its first `match:` pattern. On first save its file name (and id) comes from the display name, so a deck called "Apple TV" is saved as `apple-tv.yaml`; with no display name, from the pattern. When a browser is focused, the editor also offers a deck for the current site: it splits the tab title into its parts (dropping the browser's own name) and offers each as a `title:*…*` pattern, site name first, so "Watch Dark Matter - Apple TV" offers `title:*Apple TV*` rather than a pattern that only matches that one page. **Start from** picks what the deck begins with: empty, a template (*Video player*: Play/Pause, Back, Forward, Mute, Fullscreen and Subtitles on Space, ←, →, M, F and C), or a copy of any existing deck, shipped ones included. A copy takes the deck's widgets, theme, icon, jogstrip and overflow, but not its match patterns, so it doubles as "duplicate deck".
- **Shows for** — with no widget selected, the properties panel lists the deck's `match:` patterns. All of them can be edited, removed or added to, e.g. a second site title on the same deck. Blank rows are dropped on save; a deck with none only shows when picked by hand. Above them, **File name** shows the deck's id and renames its file (not available for `default`).

Saving writes the deck file back to disk (password required), preserving YAML comments, and every connected client reloads it. A saved deck reads back exactly as the editor showed it, YAML anchors and merge keys (`<<: *base`) included: a change to an inherited field becomes an override on that widget, and a widget that drops an inherited field, or is moved above its anchor, gets its fields written out and stops inheriting. The anchor and its other users are left as they were. The editor is in active development — most YAML is round-trippable today, but hand-editing remains the escape hatch for anything it doesn't yet surface.

### Client tuning

Tap the `settings` button in the bottom chrome for a control panel:

- **Scroll scale** (slider, integer 1–10, default 3) — high-resolution wheel units per CSS pixel.
- **Scroll invert** (toggle) — flip vertical scroll direction.
- **Bar width** (slider, 40%–100%, default 100%) — width of the persistent right-side jogstrip (the scroll bar), as a fraction of its responsive base width, so you can slim it down on devices where it reads as too wide.
- **Trackpad sensitivity** (slider, float 0.5×–3.0×, default 1.0×) — multiplier applied to raw pointer deltas before they're sent to the daemon.
- **Min button size** (slider, 48–400 px, default 100 px) — the smallest a button may be drawn, which is what decides *how many* fit: raise it and fewer show. Under **Hide extras** it is a hard floor; under **Shrink buttons** it is never applied.
- **Max button size** (slider, 48–400 px, default 240 px) — a cap on how large buttons grow, so a two-widget deck doesn't become two enormous tiles on a large screen.
- **When there's no room** (Follow deck / Hide extras / Shrink buttons) — what happens when the deck doesn't fit at **Min button size**. **Hide extras** keeps the floor and hides trailing buttons; **Shrink buttons** shows every button and ignores the floor; **Follow deck** uses the active deck's `overflow:` default. Default is **Hide extras** ([ADR-0011](adr/0011-reflow.md)).
- **How layout and sizing work** — opens the in-app explainer at `/help`: a live, resizable sandbox plus three illustrated answers (why buttons move, why some are hidden, and why the last row is short). The same page ships standalone as `help.html`; changes to the size sliders there are only applied if you tap **Apply** when you close.
- **Content size** (slider, float 0.75×–2.5×, default 1.0×) — multiplier for grid content (button icon + label, in-grid jogstrip) on top of the responsive base, so the deck stays readable across phone and tablet screens. The persistent chrome is unaffected.
- **Text size** (slider, float 0.5×–1.5×, default 1.0×) — multiplier for the button label (the caption under each icon), applied on top of Content size, so the text can be dialled down without shrinking the icon.
- **Bottom bar** (slider, 40%–100%, default 100%) — size of the persistent bottom chrome bar (app badge, connection indicator, trackpad + settings buttons), so you can shrink it down on devices where it reads as too tall.
- **Keep screen awake** (toggle, default on) — holds a Screen Wake Lock while the socket is open and the tab is visible, so a phone acting as the surface doesn't sleep mid-use. Released on tab hidden / socket disconnect; re-acquired on visible / reconnect. Unsupported browsers or denied permissions are logged and swallowed.
- **Show key hints** (toggle, default off) — renders the key combo a button sends (its `action.key`, or the first `key` step of a macro) as a small dimmed caption under the label, e.g. `Ctrl+A`. Modifiers are named the way the host's keyboard does: `primary` reads Ctrl on Linux and Cmd on macOS, and on a Mac `super` reads Cmd and `alt` reads Option. Buttons whose action isn't a key combo (shell, url, dbus, …) show no hint.

Values persist per-device to `localStorage` — closing and reopening the client keeps your tuning. The persistent right-side jogstrip stays live inside the settings view so you can feel scale/invert changes immediately.

URL query parameters override a setting for one visit without touching `localStorage`:

```text
http://<host>:5173/?scrollScale=2
http://<host>:5173/?scrollScale=4&scrollInvert=1
http://<host>:5173/?padSensitivity=1.5
http://<host>:5173/?contentScale=1.5
http://<host>:5173/?labelScale=0.7
http://<host>:5173/?jogWidth=0.6
http://<host>:5173/?bottomScale=0.7
http://<host>:5173/?wakeLock=0
http://<host>:5173/?showKeyHints=1
```

Flick momentum runs in the daemon ([ADR-0002](adr/0002-momentum-daemon-side.md)), so it's tuned with daemon flags, `--scroll-momentum-friction` (default `0.90`) and `--scroll-momentum-cutoff` (default `20`). Lower friction decays faster; `--scroll-momentum-friction 0` effectively disables momentum after one frame.

### Accessibility

The client is usable end-to-end without a mouse.

**Touch targets** — every interactive control has a hit area of at least 44×44 CSS pixels, with at least 8px between adjacent controls in the bottom chrome and on the manual-control key strip. This floor holds even when the visible glyph is smaller or the Bottom-bar size is dialled down; the settings sliders, toggles, media transport, and now-playing transport carry the same minimum. The optional Larger-controls preference raises it to 48px.

**Keyboard navigation** — `Tab` walks every interactive element in DOM/logical order: the bottom-chrome buttons (manual control / now playing / settings), the deck's widgets, the in-grid jogstrip, the settings sliders and toggles. `Shift+Tab` walks back. The focused element has a high-contrast cyan focus ring (meets WCAG 2.1 SC 1.4.11 contrast) that shows for keyboard focus only, not mouse clicks.

**Keyboard activation** — every button (chrome, grid, media, now playing, settings, jog-strip) responds to `Enter` and `Space`.

**Keyboard alternatives for the pointer surfaces** — the right-side jogstrip and the trackpad each expose a keyboard mode so they aren't pointer-only:

| Surface     | Keys                                                                                            |
| ----------- | ----------------------------------------------------------------------------------------------- |
| JogStrip    | `↑/↓/←/→` (small step), `PageUp/PageDown` (large step), `Home`/`End` (jump), held = auto-repeat |
| Trackpad    | `↑/↓/←/→` (move), `Numpad 1/3/7/9` (diagonals), `PageUp/PageDown` (big step), held = auto-repeat; `Space`/`Enter` (left click, once per press) |

**Global shortcuts** — `1` toggles manual control, `2` opens now playing, `3` opens settings, `4` opens the deck editor, `5` opens running programs, `Escape` returns to the focused-app deck. Shortcuts are suppressed while a text input is focused, so typing into the password gate or the trackpad IME isn't hijacked.

**Focus restoration** — opening a chrome view (settings, trackpad, now playing) pushes focus into the first interactive element of that view; closing it (via `Escape` or the same button) hands focus back to the chrome button that opened it. The password gate also restores focus to the surface after a successful submit, so a keyboard user can Tab into the deck without clicking anywhere.

**OS-level preferences** — the theme respects `prefers-contrast: more` (thicker focus ring, higher-contrast cell borders, white halo on the connection dot) and `prefers-reduced-motion: reduce` (the connection-state pulse and the media-icon playback dot stop animating; press feedback loses its scale-down but keeps the static brightness shift). Status (connection state, playback state) is conveyed by **icon + text + colour** so it doesn't depend on colour alone: the connection indicator has a visible "live" / "reconnecting" / "disconnected" / "sign-in needed" label, and the media icon carries a screen-reader-only "now playing" / "idle" string alongside the pulsing green dot.

**Typography** — labels scale with the browser zoom *and* the Text-size slider, and cells grow with the viewport. The Content-size and Bottom-bar sliders affect icon + chrome sizes without clipping adjacent content.

### Pinning and overriding decks

Three ways to control which deck shows, besides focusing the app:

**Auto-ignore.** When the browser window showing the deckd client itself gains focus (recognised by deckd's port or page title in the window title), the daemon **holds the current deck** instead of switching away. So clicking the browser tab that's rendering the control surface doesn't flip the deck to the browser's own (e.g. Firefox) deck while you're testing something else.

**Deck override.** `deckctl deck <name>` force-switches every connected client to a named deck regardless of focus, so you can test a specific app's deck without opening that app:

```sh
deckctl deck firefox    # force the firefox deck on all clients
deckctl deck default    # back to the default deck
deckctl deck nonexistent  # error: unknown deck (exit 1)
```

The override is **global** (every connected client) and **not sticky**: the next genuine (non-deckd-window) focus change clears it and normal focus-driven switching resumes.

**Per-client pin (`?deck=<name>`).** For a demo device you want to park on one view, append `?deck=<name>` to the client URL (e.g. `?deck=tilix`). The daemon pins **just that session** to the named deck, ignoring host focus and unaffected by other clients — so a window switch on the host won't move it. The pinned deck is fully live, not view-only: presses, media controls, app-state faces, and `meter` / `stats` readings all follow the deck the pinned client shows. The name is matched case-insensitively against each deck's id, `display_name`, or any `match` token, so `?deck=Tilix` and `?deck=com.gexperts.Tilix` both find the `tilix` deck, and pins written before deck ids became file names (ADR-0016) keep working. `deckctl deck <name>` resolves names the same way. The pin lives in the URL (survives reload) and re-resolves from disk on `deckctl reload`; an unknown name is ignored and the client follows focus as normal. Unlike the daemon-free `?demo=<name>` fixtures (see [ONBOARDING.md](ONBOARDING.md#dev-loop)), `?deck=` serves the *real* daemon decks, so it never drifts.

### PWA install over HTTPS (Tailscale)

"Add to Home Screen" on Android Chrome / Edge only prompts over a **secure context** (`localhost` or HTTPS). Plain `http://<lan-ip>:8765` from a phone doesn't qualify, so the install banner never shows. iOS Safari is looser and accepts HTTP LAN, so it's Chrome/Edge that need help.

If the desktop and the phone are on the same [Tailscale](https://tailscale.com/) tailnet, let Tailscale terminate HTTPS in front of the installed daemon:

```sh
# One-time: enable HTTPS certificates for your tailnet
# https://login.tailscale.com/admin/dns  →  "Enable HTTPS"
tailscale serve --bg 8765
```

Tailscale then proxies `https://<host>.<tailnet>.ts.net/` to `127.0.0.1:8765`, so deckd can keep its default localhost-only bind. Open that URL on the phone, enter the password, and use **Add to Home Screen**; deckd installs fullscreen. `tailscale serve status` shows the mapping and `tailscale serve reset` removes all of Tailscale's serve config. From a checkout, serve the built client on the dev port instead: `just build-client`, `just run-daemon`, `tailscale serve --bg 8865`.

The password is stored per origin, so enter it again on the `ts.net` URL even if you've already used deckd at another address. There's no `just` recipe for this setup yet ([#181](https://github.com/jonocodes/deckd/issues/181)). For an installable client with hot reload while developing, see [PWA over HTTPS from the dev server](ONBOARDING.md#pwa-over-https-from-the-dev-server).

After you upgrade deckd and restart it, an open or installed client reloads itself onto the new build the next time it reconnects, comes back online, or is restored from the background. There's no service worker, so the client needs the daemon to load at all.

## Troubleshooting

- **Buttons, scrolling and the trackpad do nothing (Linux).** Almost always `/dev/uinput` access: the daemon logs `platform sink unavailable` at startup and presses are only logged. Fix it per [uinput permissions](#uinput-permissions) and confirm with `just check-uinput`.
- **They do nothing (macOS).** A missing permission; the phone shows a banner naming it. See [Grant permissions](#grant-permissions) for the app, or [PLATFORM-PARITY.md](PLATFORM-PARITY.md#backend-notes) for why a daemon started from a different terminal behaves differently.
- **The deck is stuck on Home.** Check `deckctl diag` → `focus.healthy`: it's `true` only when the focus watcher is running and its latest query succeeded, and `focus.query_error` carries the current failure (e.g. the GNOME extension isn't loaded yet). The watcher keeps retrying and wakes the moment the extension claims its bus name, so a daemon started at login before the extension is ready catches up on its own. If it reads `false` only while the screen is blanked or locked, the extension predates version 9 (see [Focus watcher](#focus-watcher)). On KDE, re-run `just install-focus-kwin` if the daemon started after the KWin script ([cold-start ordering](#kde-plasma-wayland-sessions)); on macOS run `python scripts/check_focus_macos.py`.
- **The phone can't connect.** The daemon is localhost-only until you [bind it](#bind-scope) wider; `deckctl status` prints the URL to use. Installed deckd is on `:8765`, a checkout on `:8865`. On macOS, allow incoming connections if the firewall asks.
- **The daemon won't start: `cannot bind … another process is already listening there`.** Usually a stale `deckd`; `just kill` (checkout) or `pkill -f bin/deckd` clears it.
- **Anything else.** [REFERENCE.md](REFERENCE.md#debug-workflow) has the diagnostic endpoints and a debug workflow.

### Which version am I running?

Releases are CalVer tags (`v20261114.0`; see [RELEASING.md](RELEASING.md#versioning)). Ask any running daemon which one it is: `deckd --version`, `deckctl status`, `curl -s localhost:8765/health | jq .version`, or the client's **settings** diagnostics.
