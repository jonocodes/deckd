import { execFileSync } from "node:child_process";
import { existsSync, globSync, readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";

const STORE_GLOB = "/nix/store/*-playwright-chromium/*/chrome";

function parseVersion(text) {
  const m = /(\d+)\.(\d+)\.(\d+)\.(\d+)/.exec(text ?? "");
  return m ? m.slice(1).map(Number) : null;
}

// Closeness to `want`: how many leading components agree, then the gap at the
// first one that differs. Lower sorts first.
function distance(have, want) {
  let i = 0;
  while (i < want.length && have[i] === want[i]) i++;
  return [want.length - i, i < want.length ? Math.abs(have[i] - want[i]) : 0];
}

function compareTuples(a, b) {
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    const d = (a[i] ?? 0) - (b[i] ?? 0);
    if (d) return d;
  }
  return 0;
}

/**
 * Pick the store Chromium closest to the one Playwright expects: the copy
 * sharing the longest version prefix (ties go to the newer build, then the
 * path), else a copy of unknown version. Warns unless the pick is on the
 * expected Chromium branch.
 * `copies` are `{path, version}` (version may be null); returns `{path,
 * warning?}`, or undefined when there are no copies.
 */
export function pickChromium(copies, expected) {
  if (copies.length === 0) return undefined;
  const want = parseVersion(expected);
  const key = ({ tuple }) =>
    tuple
      ? [0, ...(want ? distance(tuple, want) : [0, 0]), ...tuple.map((n) => -n)]
      : [1];
  const ranked = copies
    .map((c) => ({ ...c, tuple: parseVersion(c.version) }))
    .sort(
      (a, b) =>
        compareTuples(key(a), key(b)) ||
        (a.path < b.path ? -1 : a.path > b.path ? 1 : 0),
    );
  const best = ranked[0];
  // Same branch (major.minor.build) counts as a match: Playwright's linux-arm64
  // build of a revision reports patch 0, not the Chrome for Testing patch.
  if (want && best.tuple && distance(best.tuple, want)[0] <= 1) {
    return { path: best.path };
  }
  const chosen = best.tuple ? best.tuple.join(".") : "unknown version";
  return {
    path: best.path,
    warning:
      `find-chromium: Playwright expects Chromium ${expected ?? "(unknown)"}, ` +
      `no nix store copy matches; using ${chosen} at ${best.path}`,
  };
}

function expectedChromiumVersion() {
  try {
    const require = createRequire(import.meta.url);
    const pkg = require.resolve("playwright-core/package.json");
    const { browsers } = JSON.parse(
      readFileSync(join(dirname(pkg), "browsers.json"), "utf8"),
    );
    return browsers.find((b) => b.name === "chromium")?.browserVersion ?? null;
  } catch {
    return null;
  }
}

function chromiumVersion(exe) {
  try {
    return execFileSync(exe, ["--version"], {
      encoding: "utf8",
      timeout: 10_000,
      stdio: ["ignore", "pipe", "ignore"],
    });
  } catch {
    return null;
  }
}

export function findChromiumExe() {
  const override = process.env.CHROMIUM_PATH;
  if (override && existsSync(override)) return override;
  const copies = globSync(STORE_GLOB).map((path) => ({
    path,
    version: parseVersion(chromiumVersion(path))?.join(".") ?? null,
  }));
  // No nix store (macOS, CI): undefined lets Playwright use its managed
  // browser from `npx playwright install chromium`.
  const pick = pickChromium(copies, expectedChromiumVersion());
  if (pick?.warning) console.warn(pick.warning);
  return pick?.path;
}
