// Kept apart from GNOME Shell so the wire contract is testable without a
// compositor.

// get_window_actors() is on Shell.Global, not Meta.Display. If neither has
// it, return [] (throwing on every poll is worse) but call onMissing so it
// gets logged: a silent [] looks exactly like "no windows open".
export function resolveWindowActors(globalObj, onMissing) {
  if (typeof globalObj.get_window_actors === "function") {
    return globalObj.get_window_actors();
  }
  if (globalObj.display && typeof globalObj.display.get_window_actors === "function") {
    return globalObj.display.get_window_actors();
  }
  onMissing();
  return [];
}

export function activeWindowPayload(window, callOrNull) {
  if (!window) {
    return {
      app_id: null,
      wm_class: null,
      title: null,
      pid: null,
    };
  }

  return {
    app_id: callOrNull(window, "get_gtk_application_id"),
    wm_class: callOrNull(window, "get_wm_class"),
    title: callOrNull(window, "get_title"),
    pid: callOrNull(window, "get_pid"),
  };
}

function positivePid(pid) {
  return Number.isInteger(pid) && pid > 0 ? pid : null;
}

export function windowPayload(metaWindow, callOrNull, sandboxedAppId) {
  const id = callOrNull(metaWindow, "get_id");
  if (id === null) return null;

  const workspace = callOrNull(metaWindow, "get_workspace");
  const appId = sandboxedAppId(metaWindow);
  const app = metaWindow.get_app ? metaWindow.get_app() : null;
  return {
    window_id: String(id),
    wm_class: callOrNull(metaWindow, "get_wm_class"),
    gtk_application_id: callOrNull(metaWindow, "get_gtk_application_id"),
    sandboxed_app_id: appId,
    app_name: app && typeof app.get_name === "function" ? app.get_name() : null,
    title: callOrNull(metaWindow, "get_title"),
    workspace: workspace !== null && typeof workspace.index === "number" ? workspace.index : null,
    minimized: callOrNull(metaWindow, "minimized") === true,
    // For finding a now-playing player's window. Mutter answers -1 / 0
    // when it doesn't know.
    pid: positivePid(callOrNull(metaWindow, "get_pid")),
  };
}

// ``rows`` arrive in stacking order (bottom first), not use order. Sort by
// get_user_time(), the key Mutter's own alt-tab list uses; ties (never
// interacted with) fall back to topmost first. The daemon relies on this
// order when several windows match: the first is the one used last.
export function mostRecentlyUsedFirst(rows, focusedId) {
  const ranked = rows.map((row, stackIndex) => ({
    entry: row.entry,
    userTime: Number.isFinite(row.userTime) ? row.userTime : 0,
    stackIndex,
  }));
  ranked.sort((a, b) => {
    const aFocused = focusedId !== null && a.entry.window_id === focusedId;
    const bFocused = focusedId !== null && b.entry.window_id === focusedId;
    if (aFocused !== bFocused) return aFocused ? -1 : 1;
    if (a.userTime !== b.userTime) return b.userTime - a.userTime;
    return b.stackIndex - a.stackIndex;
  });
  return ranked.map((row) => row.entry);
}
