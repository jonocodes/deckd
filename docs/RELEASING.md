# Releasing

Maintainer-only: how versions work, how a release is cut, how the packaged
artifacts are built, and how the macOS app is signed. Installing those
artifacts is user-facing and lives in the [guide](GUIDE.md).

## Versioning

Releases use CalVer, **`vYYYYMMDD.N`** ([ADR-0013](adr/0013-calver-versioning.md)):
the UTC date as one number, then a counter from `0` for releases made that
day — `v20261114.0`, a same-day fix `v20261114.1`, then `v20261115.0`. A
release candidate takes a suffix (`v20261201.0-rc1`) and publishes as a
GitHub prerelease without using up its number.

The git tag is the only place a version lives. `setuptools-scm` derives the
package version from it at install time — exactly `20261114.0` on the tag,
`20261114.0.post1.dev3+g<sha>` after it — so there are no version files to
bump. `just version` prints the current version (live from git when
`setuptools-scm` is installed, which the `dev` extra provides).

The tag minus its leading `v` also names every artifact (`deckd-20261114.0.dmg`,
`deckd-20261114.0-x86_64.AppImage`, …) and the macOS bundle version. Release
CI passes it in as `DECKD_VERSION`; a local build without it is named by
`just version`.

## Cutting a release

From an up-to-date, clean `main`:

```sh
just release   # shows the next tag + commit, asks, then tags and pushes
```

The pushed `v*` tag runs both release workflows
([`release-macos.yml`](../.github/workflows/release-macos.yml) and
[`release-linux.yml`](../.github/workflows/release-linux.yml)). Each publishes
only after its own builds and tests pass, and both attach to the same GitHub
release. Either workflow can also be run by hand: against an existing tag, or
with **publish** unticked to build and upload workflow artifacts without
making a release. Pull requests that touch packaging run the build and tests
too (never publish), so a packaging break shows on the PR rather than at
release time.

### Release notes

Each release starts from GitHub's generated notes, grouped by
[`.github/release.yml`](../.github/release.yml), and is then edited by hand
into highlights. Label a PR `breaking-change` when it changes something users
or their scripts rely on. It then appears under **Breaking changes** at the top
of the generated notes, so it can't slip out of the highlights. Say what
breaks and what to do about it.

Credit anyone outside the maintainers on the line for their change, for
example `(#274, thanks @handle)`, and add a short welcome for each first-time
contributor. GitHub's generated **New Contributors** list names the
first-timers, but it ends up folded away under *All changes*.

## macOS app (DMG)

Build **on a Mac** (a `.app` needs Apple tooling):

```sh
just build-macos-app     # -> dist/deckd.app
just build-macos-dmg     # -> dist/deckd-<version>.dmg
```

Without the signing certificate a local build is ad-hoc signed, so running it
means granting permissions to `dist/deckd.app`, and again after every rebuild.
Set `DECKD_CODESIGN_IDENTITY` to sign with the project certificate instead
(see [Code signing](#code-signing)).

The DMG is **arm64 only** (Apple Silicon), because the `macos-15` release
runners are Apple Silicon. An Intel / `universal2` build is a follow-up.

### What release CI checks

Before anything is published, a `test-app` job installs the DMG on a second,
fresh runner and clicks through the real menu-bar item
([`packaging/macos/test/test-app.sh`](../packaging/macos/test/test-app.sh)):
the menu's items, **Allow LAN access** (on by default, toggling the port,
persisting across a relaunch), restart, open-decks-folder, open-surface, quit,
and an in-place upgrade keeping the password and decks. It uploads screenshots
as a workflow artifact.

This works on GitHub's free hosted runners because they have a real logged-in
desktop and the image grants Accessibility and Screen Recording to
`bash`/`osascript`. The script pre-writes deckd's own TCC grants (CI only),
otherwise the System Events consent prompt would block every System Events
call. So CI **can't** show two things: grants surviving an upgrade (they're
pre-written) and Gatekeeper quarantine on a browser download. The first needs a
human: grant Accessibility to build N, install build N+1 over it, and confirm
the trackpad still works without re-adding the app.

To run the same test on your own Mac (it replaces `/Applications/deckd.app`;
your terminal needs Accessibility + Screen Recording):

```sh
just test-macos-app                       # newest dist/deckd-*.dmg
just test-macos-app path/to/deckd.dmg     # or a downloaded one
```

### Code signing

Release builds are signed with a self-signed code-signing certificate that
never changes, so users' permission grants survive upgrades (macOS keys a
grant to the app's designated requirement; see
[Upgrading](GUIDE.md#upgrading)). It's free, unlike a Developer ID, but it does
**not** clear Gatekeeper's "unidentified developer" warning; that still needs
Developer ID + notarization ($99/yr), a later step.

The certificate is generated **once** for the project. A new certificate is a
new identity to macOS, so every user would have to re-grant;
`make-cert.sh` refuses to overwrite an existing one for that reason.

```sh
packaging/macos/signing/make-cert.sh ~/deckd-signing     # needs only openssl; prints the SHA-1 identity
base64 < ~/deckd-signing/deckd-codesign.p12 | gh secret set DECKD_CODESIGN_P12_BASE64
gh secret set DECKD_CODESIGN_P12_PASSWORD < ~/deckd-signing/deckd-codesign.p12.password
```

Keep `deckd-codesign.p12` and its password somewhere durable, such as a
password manager: the GitHub secrets can't be read back, and these files are
the only way to sign a release by hand. To do that on a Mac, import the
certificate into your login keychain once and name its identity when building:

```sh
security import ~/deckd-signing/deckd-codesign.p12 -k ~/Library/Keychains/login.keychain-db -T /usr/bin/codesign
DECKD_CODESIGN_IDENTITY=<sha1 from make-cert> just build-macos-dmg
```

Without the secrets (forks, fork PRs) the release build warns and stays
ad-hoc. The bundle is re-signed after PyInstaller rather than through
PyInstaller's own signing option, because that would force the hardened
runtime, whose library validation rejects a self-signed bundle with no Team
ID. The scripts in [`packaging/macos/signing/`](../packaging/macos/signing/)
assert the result is certificate-based, not `cdhash`-based;
`tests/test_macos_signing.py` covers them, and its end-to-end case runs on
macOS CI or locally with `DECKD_TEST_CODESIGN=1`.

## Linux AppImage and tarball

```sh
just build-linux-appimage   # -> dist/deckd-<version>-<arch>.AppImage (+ .zsync)
just build-linux-tarball    # -> dist/deckd-<version>-<arch>.tar.gz
just build-linux            # both, from one freeze
```

A local build freezes against **your** system's glibc, so its artifacts only
run on distros at least as new as your machine — fine for trying things, wrong
for a release. The release build freezes inside a `manylinux_2_28` container
(AlmaLinux 8, glibc 2.28) instead, with Python from python-build-standalone
(manylinux's own Pythons are static, and PyInstaller needs a shared
libpython):

```sh
just build-linux-portable   # needs podman or docker; the same build CI runs
just test-linux-floor       # boots the newest tarball on debian:10, ubuntu:22.04, debian:12, fedora:latest
```

`test-linux-floor` is the proof: a tarball frozen on the GitHub runner's
Ubuntu 24.04 (glibc 2.39) fails there with `GLIBC_2.38 not found` on all but
Fedora; the manylinux build passes all four.

The release workflow builds and floor-tests **x86_64** and **aarch64**,
smoke-tests each AppImage and tarball, and only once both architectures pass
attaches both AppImages with their `.zsync` files, both tarballs, and
`deckd-install-system-integration.sh` to the release. aarch64 source-builds
`python-evdev` (there is no `evdev-binary` wheel for it).

Each AppImage embeds `gh-releases-zsync` [update
information](https://github.com/AppImage/AppImageSpec/blob/master/draft.md#update-information)
naming the repo's latest release, so updaters find the next build's `.zsync`
and fetch only changed blocks. It names upstream by default, a fork's CI
build names the fork (`GITHUB_REPOSITORY`), and `DECKD_UPDATE_REPO=owner/repo`
overrides both. The release workflow fails if the embedded string or the
`.zsync` header is wrong.

The install helper's logic is tested without root: `DECKD_HELPER_TEST_ROOT=DIR`
sandboxes its system paths and the user's home under `DIR` (sudo and pkexec
scrub it from the environment, so a real install never sees it) — see
`tests/test_install_helper.py`.
