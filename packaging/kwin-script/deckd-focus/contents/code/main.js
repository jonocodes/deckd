// deckd-focus: pushes the active window and the window list into the
// daemon's org.deckd.Focus cache, and performs raises the daemon queues.
//
// KWin scripts can only call D-Bus outbound; they can't own a name or take
// inbound calls. So focus and enumeration are pushed, and raises are polled
// (DrainPendingRaises on a QTimer). See docs/PLATFORM-PARITY.md.
//
// If the daemon starts after the script, the initial pushes go nowhere
// until the next activation; `just install-focus-kwin` reloads the script
// and re-fires them.

const BUS_NAME = "org.deckd.Focus";
const OBJ_PATH = "/org/deckd/Focus";
const IFACE = "org.deckd.Focus";
const METHOD_PUSH = "UpdateActiveWindow";
const METHOD_PUSH_LIST = "UpdateWindowList";
const METHOD_DRAIN_RAISES = "DrainPendingRaises";
// Worst-case lag between a tap and the raise.
const RAISE_POLL_MS = 200;

function snapshot(win) {
    if (!win) {
        return JSON.stringify({
            app_id: null,
            wm_class: null,
            title: null,
            pid: null,
        });
    }
    return JSON.stringify({
        // Empty for some XWayland clients; the daemon falls back to wm_class.
        app_id:  win.desktopFileName || null,
        wm_class: win.resourceClass  || null,
        title:   win.caption         || null,
        pid:     win.pid             || null,
        // Diagnostic only; the daemon ignores it.
        uuid:    win.internalId      ? String(win.internalId) : null,
    });
}

function push(win) {
    // Throws while the daemon isn't running; it catches up on the next push.
    try {
        callDBus(BUS_NAME, OBJ_PATH, IFACE, METHOD_PUSH, snapshot(win));
    } catch (err) {
        console.error("deckd-focus: callDBus UpdateActiveWindow failed:", err);
    }
}

function windowId(win) {
    return win && win.internalId ? String(win.internalId) : null;
}

function windowSnapshot(win) {
    // Same shape as the GNOME extension's windowPayload (wire-shape.js).
    const desktops = win.desktops;
    // x11DesktopNumber is 1-based; GNOME's workspace index is 0-based.
    // No desktops means on all desktops: null, as on GNOME.
    const ws =
        desktops && desktops.length && typeof desktops[0].x11DesktopNumber === "number"
            ? desktops[0].x11DesktopNumber - 1
            : null;
    return {
        window_id: windowId(win),
        wm_class: win.resourceClass || null,
        // desktopFileName is the closest analogue to GNOME's Meta.App id,
        // so it rides in sandboxed_app_id for the deck matcher.
        gtk_application_id: null,
        sandboxed_app_id: win.desktopFileName || null,
        app_name: null,
        title: win.caption || null,
        workspace: ws,
        minimized: win.minimized === true,
        // Lets the daemon find a now-playing player's window by pid.
        pid: win.pid > 0 ? win.pid : null,
    };
}

function enumerableWindows() {
    // windowList() is Plasma 6 only (Plasma 5 had clientList()).
    const all = typeof workspace.windowList === "function" ? workspace.windowList() : [];
    const out = [];
    for (let i = 0; i < all.length; i++) {
        const win = all[i];
        if (!win) continue;
        // The only filter: it drops panels and OSDs. Don't also require a
        // resourceClass; GNOME lists windows without one.
        if (win.skipTaskbar) continue;
        out.push(win);
    }
    return out;
}

// Windows whose state signals are already connected.
const trackedWindows = {};

function trackWindow(win, id) {
    if (trackedWindows[id]) return;
    trackedWindows[id] = true;
    // Never disconnected: KWin drops the connections when the window is
    // destroyed.
    if (win.captionChanged) {
        win.captionChanged.connect(function () {
            // Decks can match on the title, so a retitled focused window
            // (a browser tab switch) is a focus change too.
            if (workspace.activeWindow === win) push(win);
            pushWindowList();
        });
    }
    if (win.minimizedChanged) win.minimizedChanged.connect(pushWindowList);
    if (win.desktopsChanged) win.desktopsChanged.connect(pushWindowList);
}

function stackingRanks() {
    const ranks = {};
    const order = workspace.stackingOrder;
    if (!order || typeof order.length !== "number") return ranks;
    for (let i = 0; i < order.length; i++) {
        const id = windowId(order[i]);
        if (id !== null) ranks[id] = i;
    }
    return ranks;
}

function rankOf(ranks, id) {
    return Object.prototype.hasOwnProperty.call(ranks, id) ? ranks[id] : -1;
}

function pushWindowList() {
    const wins = enumerableWindows();
    const activeId = windowId(workspace.activeWindow);
    const entries = [];
    for (let i = 0; i < wins.length; i++) {
        const entry = windowSnapshot(wins[i]);
        if (entry.window_id === null) continue;
        entries.push(entry);
        trackWindow(wins[i], entry.window_id);
    }
    // Most-recently-used first, which the daemon relies on when several
    // windows match: the active window, then topmost first. KWin raises a
    // window on activation, so stacking order tracks use order.
    const stackRank = stackingRanks();
    entries.sort(function (a, b) {
        const aActive = a.window_id === activeId;
        const bActive = b.window_id === activeId;
        if (aActive !== bActive) return aActive ? -1 : 1;
        return rankOf(stackRank, b.window_id) - rankOf(stackRank, a.window_id);
    });
    try {
        callDBus(BUS_NAME, OBJ_PATH, IFACE, METHOD_PUSH_LIST, JSON.stringify(entries));
    } catch (err) {
        console.error("deckd-focus: callDBus UpdateWindowList failed:", err);
    }
}

function activateById(id) {
    const wins = typeof workspace.windowList === "function" ? workspace.windowList() : [];
    for (let j = 0; j < wins.length; j++) {
        if (String(wins[j].internalId) === id) {
            workspace.activeWindow = wins[j]; // raises and focuses
            return;
        }
    }
    // No match: the window closed after the raise was queued.
}

function drainRaises() {
    try {
        callDBus(BUS_NAME, OBJ_PATH, IFACE, METHOD_DRAIN_RAISES, function (reply) {
            if (!reply) return;
            let ids;
            try {
                ids = JSON.parse(reply);
            } catch (e) {
                return;
            }
            if (!ids || !ids.length) return;
            for (let k = 0; k < ids.length; k++) activateById(String(ids[k]));
        });
    } catch (err) {
        console.error("deckd-focus: callDBus DrainPendingRaises failed:", err);
    }
}

push(workspace.activeWindow);
pushWindowList();

// Activation reorders the window list too.
workspace.windowActivated.connect(function (win) {
    push(win);
    pushWindowList();
});

if (workspace.windowAdded) {
    workspace.windowAdded.connect(pushWindowList);
}
if (workspace.windowRemoved) {
    workspace.windowRemoved.connect(function (win) {
        const id = windowId(win);
        if (id) delete trackedWindows[id];
        pushWindowList();
    });
}

const raiseTimer = new QTimer();
raiseTimer.interval = RAISE_POLL_MS;
raiseTimer.timeout.connect(drainRaises);
raiseTimer.start();