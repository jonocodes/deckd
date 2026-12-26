"""Menu-bar wrapper for the packaged deckd macOS app (issue #165).

PyInstaller entry point for ``deckd.app``. AppKit owns the main thread (a
status item with a small menu); the deckd server runs on a background thread
via ``deckd.macos_app.ServerRunner``.

Only frozen into the app bundle — the daemon never imports this. Requires the
``[macos]`` extra (PyObjC Cocoa). The platform-independent helpers live in
``deckd.macos_app`` so they can be unit-tested on Linux.
"""
from __future__ import annotations

import logging
import webbrowser
from pathlib import Path

from deckd.macos_app import (
    ACCESSIBILITY_SETTINGS_URL,
    DEFAULT_PORT,
    GRANT_ACCESSIBILITY_TITLE,
    LanAccess,
    ServerRunner,
    app_argv,
    app_support_dir,
    client_dist,
    default_log_file,
    decks_src,
    menubar_icon_paths,
    overlay_src,
    resource_root,
    seed_decks,
)
from deckd.macos_permissions import _ax_trusted, request_accessibility

log = logging.getLogger("deckd.menubar")



def _surface_url(port: int = DEFAULT_PORT) -> str:
    return f"http://127.0.0.1:{port}/"


def _menubar_image():
    """The brand mark as a menu-bar template image, or ``None`` if unbundled.

    Loads the bundled 1x/@2x template PNGs into one 18pt NSImage and marks it
    a template, so macOS tints it to match the current menu-bar appearance.
    """
    from AppKit import NSImage, NSImageRep

    paths = menubar_icon_paths(resource_root())
    if paths is None:
        return None
    image = NSImage.alloc().initWithSize_((18.0, 18.0))
    added = False
    for path in paths:
        if not path.is_file():
            continue
        rep = NSImageRep.imageRepWithContentsOfFile_(str(path))
        if rep is None:
            continue
        rep.setSize_((18.0, 18.0))
        image.addRepresentation_(rep)
        added = True
    if not added:
        return None
    image.setTemplate_(True)
    return image


def _prepare() -> tuple[Path, Path, Path]:
    """Seed writable data, returning (decks_dir, client_dist, log_file)."""
    root = resource_root()
    decks_dir = app_support_dir() / "decks"
    if seed_decks(decks_src(root), decks_dir, overlay=overlay_src(root)):
        log.info("seeded bundled decks into %s", decks_dir)
    log_file = default_log_file()
    log_file.parent.mkdir(parents=True, exist_ok=True)
    return decks_dir, client_dist(root), log_file


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )

    import objc
    from AppKit import (
        NSApp,
        NSApplication,
        NSImage,
        NSMenu,
        NSMenuItem,
        NSStatusBar,
        NSURL,
        NSUserDefaults,
        NSVariableStatusItemLength,
        NSWorkspace,
    )
    from Foundation import NSObject
    from PyObjCTools import AppHelper

    from deckd.__main__ import parse_args

    decks_dir, web, log_file = _prepare()

    class MenuTarget(NSObject):
        def initWithDecks_lan_(self, decks, lan):
            self = objc.super(MenuTarget, self).init()
            if self is None:
                return None
            self._decks_dir = decks
            self._lan = lan  # LanAccess: the remembered "Allow LAN access"
            self._runner = None
            self._grant_item = None  # set once the menu is built
            self._start_runner()
            return self

        def _start_runner(self):
            bind = self._lan.bind()
            argv = app_argv(
                decks_dir=self._decks_dir,
                client_dist=web,
                bind=bind,
                log_file=log_file,
            )
            self._runner = ServerRunner(parse_args(argv))
            self._runner.start()

        def openSurface_(self, _sender):
            webbrowser.open(_surface_url())

        def openDecks_(self, _sender):
            NSWorkspace.sharedWorkspace().openURL_(
                NSURL.fileURLWithPath_(str(self._decks_dir))
            )

        def restartServer_(self, _sender):
            if self._runner is not None:
                self._runner.stop()
            self._start_runner()

        def grantAccessibility_(self, _sender):
            # The launch prompt already listed deckd in this pane, so the
            # user only has to switch it on.
            NSWorkspace.sharedWorkspace().openURL_(
                NSURL.URLWithString_(ACCESSIBILITY_SETTINGS_URL)
            )

        # NSMenuDelegate: re-check on every open, so the grant item
        # disappears once Accessibility is on (no restart needed).
        def menuNeedsUpdate_(self, _menu):
            if self._grant_item is not None:
                self._grant_item.setHidden_(_ax_trusted() is not False)

        def toggleLan_(self, sender):
            sender.setState_(1 if self._lan.toggle() else 0)
            self.restartServer_(sender)

        # NSApplicationDelegate: opening deckd.app again while it's running
        # (Finder, Spotlight, `open -a deckd`) opens the surface — a way in
        # even when macOS hides the menu-bar icon.
        def applicationShouldHandleReopen_hasVisibleWindows_(self, _app, _flag):
            self.openSurface_(None)
            return False

        def quit_(self, _sender):
            if self._runner is not None:
                self._runner.stop()
            NSApp.terminate_(None)

    def add_item(menu, target, title, action, key=""):
        item = menu.addItemWithTitle_action_keyEquivalent_(title, action, key)
        item.setTarget_(target)
        return item

    app = NSApplication.sharedApplication()
    # Accessory: menu-bar only, no Dock icon (also declared via LSUIElement
    # in Info.plist so the Dock icon never appears even for a moment).
    app.setActivationPolicy_(1)

    lan = LanAccess(NSUserDefaults.standardUserDefaults())
    target = MenuTarget.alloc().initWithDecks_lan_(decks_dir, lan)
    app.setDelegate_(target)

    status_item = NSStatusBar.systemStatusBar().statusItemWithLength_(
        NSVariableStatusItemLength
    )
    # The menu bar wants a monochrome template image, not the full-colour
    # brand mark: the system tints a template for light/dark. Prefer the
    # bundled brand mark, fall back to the matching SF Symbol (macOS 11+,
    # we ship 12+), and finally to the text title.
    button = status_item.button()
    icon = _menubar_image()
    if icon is None:
        icon = NSImage.imageWithSystemSymbolName_accessibilityDescription_(
            "square.grid.2x2", "deckd"
        )
        if icon is not None:
            icon.setTemplate_(True)
    if icon is not None:
        button.setImage_(icon)
    else:
        button.setTitle_("deckd")

    menu = NSMenu.alloc().init()
    menu.setDelegate_(target)
    # Only shown while Accessibility is missing (menuNeedsUpdate_).
    grant_item = add_item(menu, target, GRANT_ACCESSIBILITY_TITLE, "grantAccessibility:")
    grant_item.setHidden_(_ax_trusted() is not False)
    target._grant_item = grant_item
    add_item(menu, target, "Open deckd surface", "openSurface:")
    add_item(menu, target, "Open decks folder", "openDecks:")
    add_item(menu, target, "Restart server", "restartServer:")
    lan_item = add_item(menu, target, "Allow LAN access", "toggleLan:")
    lan_item.setState_(1 if lan.enabled else 0)
    menu.addItem_(NSMenuItem.separatorItem())
    add_item(menu, target, "Quit deckd", "quit:", "q")
    status_item.setMenu_(menu)

    # Without Accessibility the trackpad, scroll strip and key buttons do
    # nothing, and macOS never asks on its own. Ask once per launch while
    # it's missing: the system dialog opens the right pane and lists deckd
    # there, so the user doesn't have to find the app with +.
    if request_accessibility() is False:
        log.info("Accessibility not granted; showing the macOS prompt")

    AppHelper.runEventLoop()


if __name__ == "__main__":
    main()
