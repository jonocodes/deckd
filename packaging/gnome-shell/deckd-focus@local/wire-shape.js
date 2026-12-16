// Pure JSON builders and compositor-accessor resolution kept separate from
// GNOME Shell so the wire contract can be tested without a compositor.

// Resolve the open-window actor list from the Shell ``global``.
// ``get_window_actors()`` lives on the Shell ``global`` (``Shell.Global``),
// NOT on ``global.display`` (``Meta.Display`` has no such method). Prefer it;
// fall back to the display accessor only if a future Shell moves it.
//
// If neither accessor exists we return ``[]`` — the daemon polls at the focus
// cadence (~100ms) and a thrown method every tick is worse than a degraded
// list — but we call ``onMissing`` so the caller can log it (#128). A silent
// ``[]`` is exactly what hid the stage-2 receiver bug (#126): "no windows
// open" and "the enumeration API moved" looked identical to the user.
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
    // Lets the daemon find a now-playing player's window by the MPRIS bus
    // owner's pid (#233). Mutter answers -1 / 0 when it doesn't know.
    pid: positivePid(callOrNull(metaWindow, "get_pid")),
  };
}

// Order the ListWindows snapshot most-recently-used first (#119, #233).
//
// ``rows`` is ``[{entry, userTime}]`` in ``get_window_actors()`` order,
// which is Mutter's stacking order, bottom first — NOT use order. The
// focused window leads; the rest sort by ``Meta.Window.get_user_time()``
// newest first, the same key Mutter's own MRU list (``mru_cmp`` behind
// ``get_tab_list``) uses. Equal times (e.g. windows never interacted
// with, time 0) fall back to stacking order, topmost first. The daemon
// relies on this order when several windows match one player or deck
// identity: the first match is the one the user was in last.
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
