import Gio from "gi://Gio";
import GLib from "gi://GLib";
import Meta from "gi://Meta";
import * as Main from "resource:///org/gnome/shell/ui/main.js";
import {Extension} from "resource:///org/gnome/shell/extensions/extension.js";
import {activeWindowPayload, mostRecentlyUsedFirst, resolveWindowActors, windowPayload} from "./wire-shape.js";

const BUS_NAME = "org.deckd.Focus";
const OBJECT_PATH = "/org/deckd/Focus";

const DBUS_XML = `
<node>
  <interface name="org.deckd.Focus">
    <method name="GetActiveWindow">
      <arg type="s" name="window_json" direction="out"/>
    </method>
    <method name="ListWindows">
      <arg type="s" name="windows_json" direction="out"/>
    </method>
    <method name="RaiseWindow">
      <arg type="s" name="window_id" direction="in"/>
      <arg type="b" name="raised" direction="out"/>
    </method>
    <method name="RaiseApp">
      <arg type="s" name="identity" direction="in"/>
      <arg type="b" name="raised" direction="out"/>
    </method>
    <signal name="ActiveWindowChanged">
      <arg type="s" name="window_json"/>
    </signal>
  </interface>
</node>`;

export default class DeckdFocusExtension extends Extension {
  enable() {
    // window_id -> Meta.Window, filled by ListWindows() and pruned on
    // unmanage; RaiseWindow resolves through it.
    this._windowMap = new Map();
    this._unmanagingIds = new Map();
    // Warn once per enable(), not on every poll.
    this._enumerationApiWarned = false;
    // Export first, then own the name with the standalone 6-arg
    // Gio.bus_own_name: the method-style Gio.DBus.session.own_name() fails
    // on GNOME 50 ("At least 6 arguments required").
    this._dbus = Gio.DBusExportedObject.wrapJSObject(DBUS_XML, this);
    this._dbus.export(Gio.DBus.session, OBJECT_PATH);

    this._busNameId = Gio.bus_own_name(
      Gio.BusType.SESSION,
      BUS_NAME,
      Gio.BusNameOwnerFlags.REPLACE,
      (conn, name) => log(`[deckd-focus] bus acquired ${name}`),
      (conn, name) => log(`[deckd-focus] name registered ${name}`),
      (conn, name) => log(`[deckd-focus] bus lost/failed ${name}`),
    );

    this._focusSignalId = global.display.connect("notify::focus-window", () => {
      this._emitActiveWindowChanged();
    });

    this._emitActiveWindowChanged();
  }

  disable() {
    if (this._unmanagingIds) {
      for (const [metaWindow, handlerId] of this._unmanagingIds) {
        try {
          metaWindow.disconnect(handlerId);
        } catch (_e) {
          // window already gone; nothing to disconnect
        }
      }
      this._unmanagingIds.clear();
      this._unmanagingIds = null;
    }
    if (this._windowMap) {
      this._windowMap.clear();
      this._windowMap = null;
    }
    if (this._focusSignalId) {
      global.display.disconnect(this._focusSignalId);
      this._focusSignalId = 0;
    }
    if (this._dbus) {
      this._dbus.unexport();
      this._dbus = null;
    }
    if (this._busNameId) {
      Gio.bus_unown_name(this._busNameId);
      this._busNameId = 0;
    }
  }

  GetActiveWindow() {
    return this._activeWindowJson();
  }

ListWindows() {
    return JSON.stringify(this._sortedWindowEntries());
  }

  _sortedWindowEntries() {
    const actors = resolveWindowActors(global, () => {
      if (!this._enumerationApiWarned) {
        log("[deckd-focus] ListWindows: no get_window_actors() on global or global.display — enumeration API missing, returning empty list (see #128)");
        this._enumerationApiWarned = true;
      }
    });
    const rows = [];
    for (const actor of actors) {
      const metaWindow = actor.meta_window;
      if (!metaWindow) continue;
      const entry = this._windowJson(metaWindow);
      if (entry) {
        rows.push({entry, userTime: this._callOrNull(metaWindow, "get_user_time")});
        this._trackWindow(entry.window_id, metaWindow);
      }
    }
    return mostRecentlyUsedFirst(rows, this._focusedWindowId(global.display.focus_window));
  }

  // Main.activateWindow also unminimizes and switches workspace.
  RaiseWindow(window_id) {
    const metaWindow = this._windowMap ? this._windowMap.get(window_id) : undefined;
    if (!metaWindow) return false;
    Main.activateWindow(metaWindow);
    return true;
  }

  RaiseApp(identity) {
    if (!this._windowMap) return false;
    for (const entry of this._sortedWindowEntries()) {
      if (![entry.wm_class, entry.gtk_application_id, entry.sandboxed_app_id].includes(identity)) continue;
      const metaWindow = this._windowMap.get(entry.window_id);
      if (!metaWindow) continue;
      Main.activateWindow(metaWindow);
      return true;
    }
    return false;
  }

  _trackWindow(windowId, metaWindow) {
    if (!this._windowMap) return;
    this._windowMap.set(windowId, metaWindow);
    if (this._unmanagingIds && !this._unmanagingIds.has(metaWindow)) {
      const handlerId = metaWindow.connect("unmanaging", () => {
        this._forgetWindow(windowId, metaWindow);
      });
      this._unmanagingIds.set(metaWindow, handlerId);
    }
  }

  _forgetWindow(windowId, metaWindow) {
    if (this._windowMap) this._windowMap.delete(windowId);
    if (this._unmanagingIds && this._unmanagingIds.has(metaWindow)) {
      try {
        metaWindow.disconnect(this._unmanagingIds.get(metaWindow));
      } catch (_e) {
        // already disconnected
      }
      this._unmanagingIds.delete(metaWindow);
    }
  }

  _emitActiveWindowChanged() {
    if (!this._dbus) return;
    this._dbus.emit_signal("ActiveWindowChanged", new GLib.Variant("(s)", [this._activeWindowJson()]));
  }

  _activeWindowJson() {
    return JSON.stringify(activeWindowPayload(global.display.focus_window, this._callOrNull.bind(this)));
  }

  _windowJson(metaWindow) {
    return windowPayload(metaWindow, this._callOrNull.bind(this), this._sandboxedAppId.bind(this));
  }

  _focusedWindowId(focused) {
    if (!focused) return null;
    const id = this._callOrNull(focused, "get_id");
    return id === null ? null : String(id);
  }

  _sandboxedAppId(metaWindow) {
    // Flatpak / Snap app id (e.g. org.flathub.Firefox); null for windows
    // with no app object.
    const app = this._callOrNull(metaWindow, "get_app");
    if (!app) return null;
    return this._callOrNull(app, "get_id");
  }

  _callOrNull(obj, method) {
    if (!obj || typeof obj[method] !== "function") return null;
    const value = obj[method]();
    return value === undefined ? null : value;
  }
}
