// Shared long-form content for the homepage mockups, so the three designs
// differ only in style. Mount points: <div data-dk="platforms|security|compare|roadmap|faq">.
// Facts come from README.md, docs/GUIDE.md and docs/PLATFORM-PARITY.md —
// keep them in step when those change.

const GH = "https://github.com/jonocodes/deckd";
const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
const YES = '<span class="dk-y" aria-label="yes">✓</span>';
const PART = '<span class="dk-p" role="img" aria-label="partly"></span>';
const NO = '<span class="dk-n" aria-label="no">—</span>';

const PLATFORMS = [
  ["Decks follow the focused app", YES, YES, YES, YES],
  ["Website decks (by window title)", YES, YES, YES, YES],
  ["Key presses and shortcuts", YES, YES, YES, PART],
  ["Trackpad and clicks", YES, YES, YES, YES],
  ["Scroll strip with momentum", YES, YES, YES, PART],
  ["Running-windows switcher", YES, YES, NO, YES],
  ["Media control (any MPRIS player)", YES, YES, YES, NO],
  ["Screen-lock awareness", YES, NO, NO, NO],
];
function platforms(root) {
  root.append(el(`<div class="dk-table-wrap"><table class="dk-table dk-platforms">
    <thead><tr><th></th><th>GNOME</th><th>KDE Plasma</th><th>X11</th><th>macOS</th></tr></thead>
    <tbody>${PLATFORMS.map(([f, ...c]) => `<tr><td>${f}</td>${c.map((v) => `<td>${v}</td>`).join("")}</tr>`).join("")}</tbody>
  </table></div>`));
  root.append(el(`<p class="dk-note">GNOME and KDE on Wayland; any X11 desktop. macOS is newer and less tested;
    on a Mac, now playing waits on <a href="${GH}/issues/56">#56</a>. Windows is planned.
    The full matrix is in <a href="${GH}/blob/main/docs/PLATFORM-PARITY.md">PLATFORM-PARITY.md</a>.</p>`));
}

const SECURITY = [
  ["Nothing leaves your network", "There's no account and no cloud service. Your phone talks directly to deckd on your computer."],
  ["Closed until you open it", "Out of the box only your own computer can reach it. You decide when to open it to your network, or to one interface such as your Tailscale address."],
  ["Password protected", "Each phone or tablet signs in once with a shared password."],
  ["Ignored while locked", "When your desktop is locked, deckd ignores button presses, typing and the trackpad. GNOME only, for now."],
];
function security(root) {
  root.append(el(`<dl class="dk-points">${SECURITY.map(([t, d]) => `<div><dt>${t}</dt><dd>${d}</dd></div>`).join("")}</dl>`));
}

const COMPARE = [
  ["Any phone, tablet or laptop as the controller", YES, NO, YES, YES],
  ["Buttons change with the focused app", YES, YES, NO, NO],
  ["Decks for websites", YES, NO, NO, NO],
  ["Trackpad and keyboard", YES, NO, YES, YES],
  ["Media controls", YES, YES, YES, NO],
  ["Open source", YES, PART, YES, YES],
];
function compare(root) {
  root.append(el(`<div class="dk-table-wrap"><table class="dk-table dk-compare">
    <thead><tr><th></th><th class="us">deckd</th><th>Stream Deck</th><th>KDE Connect</th><th>Remote Touchpad</th></tr></thead>
    <tbody>${COMPARE.map(([f, ...c]) => `<tr><td>${f}</td>${c.map((v, i) => `<td${i === 0 ? ' class="us"' : ""}>${v}</td>`).join("")}</tr>`).join("")}</tbody>
  </table></div>`));
  root.append(el(`<p class="dk-note">Stream Deck needs its own hardware; its open-source cousins
    (<a href="https://github.com/nekename/OpenDeck">OpenDeck</a>, Boatswain) drive the same devices.</p>`));
}

const TODAY = [
  "Decks that switch with the focused app",
  "Decks for websites: YouTube, Netflix, Google Meet, Gmail",
  "Buttons that press keys, run commands, open URLs and terminals, or call D-Bus",
  "Macros: several actions from one press",
  "Brand logos, icons and colours on every button",
  "A trackpad, a keyboard, and voice typing from your phone",
  "A scroll strip with momentum",
  "Media control for every player on Linux: a list of what's playing, plus a full-screen player with scrubbing, volume and speed",
  "Live CPU, memory, swap and disk readouts",
  "A switcher for every open window",
  "A deck editor in the app, with every screen updating as you save",
  "Per-device tuning: scroll speed, sizes, keep-awake",
  "Install to the home screen, full screen",
  "Password sign-in, network scope, lock awareness",
  "Keyboard, screen-reader, high-contrast and reduced-motion support",
  "Linux (GNOME, KDE, X11) and macOS, plus a Nix flake",
  "Downloads: an AppImage for Linux, a DMG for macOS",
];
const NEXT = [
  ["A browser extension for exact website matching", 90],
  ["Different decks on different devices", null],
  ["Pick between several computers", 25],
  ["Windows", null],
];
function roadmap(root) {
  root.append(el(`<div class="dk-roadmap">
    <div class="today"><h3>Works today</h3><ul>${TODAY.map((t) => `<li>${t}</li>`).join("")}</ul></div>
    <div class="next"><h3>Coming</h3><ul>${NEXT.map(([t, n]) => `<li>${n ? `<a href="${GH}/issues/${n}">${t}</a>` : t}</li>`).join("")}</ul></div>
  </div>`));
}

const FAQ = [
  ["Do I need to install an app on my phone?",
    "No. Open the address in any browser. Add it to your home screen and it runs full screen, and keeps the screen awake while you use it."],
  ["Which websites work?",
    "Any site with keyboard shortcuts. deckd ships decks for Gmail, YouTube, Netflix, Google Meet and a piano site you play from the deck; adding another is a few buttons in the editor. It goes by the browser's window title, so it's best effort. A browser extension for exact matching is planned."],
  ["Can more than one phone connect?",
    "Yes. Every connected screen shows the deck for the focused app, and edits reach all of them at once. Different decks per device is on the roadmap."],
  ["Does it work away from my Wi-Fi?",
    `Over a private network like Tailscale, yes: point deckd at that interface. With Tailscale's HTTPS certificates, Android will also install it to the home screen. The <a href="${GH}/blob/main/docs/GUIDE.md#pwa-install-over-https-tailscale">guide</a> explains how.`],
  ["How do I make my own decks?",
    `With the editor in the app: pick widgets, set icons and colours, drag to reorder, save. Every screen updates as you go. Decks are also plain YAML files, if you'd rather edit those. <a href="#make">Make your own</a> shows one.`],
  ["Does media control work on macOS?",
    `Not yet. On Linux deckd uses MPRIS, which nearly every player supports. macOS has no public way for one app to see what another is playing, so it needs a workaround that's still being tested (<a href="${GH}/issues/56">#56</a>).`],
  ["What can a button do?",
    "Press a key combination, run a command, open a URL, start a terminal or call D-Bus. You can also chain several into a macro."],
  ["On my Mac the decks switch, but buttons and the trackpad do nothing. Why?",
    `deckd is missing the Accessibility permission, or still has it from an older version: macOS treats every upgrade as a new app until deckd is properly signed (<a href="${GH}/issues/194">#194</a>). Re-add deckd under System Settings → Privacy &amp; Security → Accessibility and reopen it. The <a href="${GH}/blob/main/docs/GUIDE.md#grant-permissions">guide</a> has the steps.`],
];
function faq(root) {
  root.append(el(`<div class="dk-faq">${FAQ.map(([q, a]) => `<details><summary>${q}</summary><p>${a}</p></details>`).join("")}</div>`));
}

window.DK_CONTENT = { platforms, security, compare, roadmap, faq };
