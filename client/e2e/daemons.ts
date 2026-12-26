import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const __dirname = dirname(fileURLToPath(import.meta.url));

// Each worker gets its own fixture daemon, since specs mutate daemon state
// (deck files, the fake MPRIS players, the key log). DECKD_E2E_PORT is worker
// 0's port; the 1000 stride clears every worktree's DECKD_E2E_PORT (+100 for
// auth.spec's daemon).
export const E2E_WORKERS = 4;
const basePort = Number(process.env.DECKD_E2E_PORT ?? 8975);

export function daemonPort(parallelIndex: number): number {
  if (parallelIndex >= E2E_WORKERS) {
    throw new Error(`no fixture daemon for worker ${parallelIndex}; playwright.config.ts boots ${E2E_WORKERS}`);
  }
  return basePort + 1000 * parallelIndex;
}

export function daemonLogPath(port: number): string {
  return join(__dirname, `.daemon-${port}.log`);
}

export function readDaemonLog(logPath: string): string {
  return existsSync(logPath) ? readFileSync(logPath, "utf8") : "";
}

const KEY_LOG_RE = /\[key log\] keycodes=\[([^\]]*)\]/g;

export function keyLogEntries(logPath: string, sinceOffset = 0): number[][] {
  const entries: number[][] = [];
  const log = readDaemonLog(logPath);
  const start = sinceOffset > 0 ? log.slice(sinceOffset) : log;
  let m: RegExpExecArray | null;
  while ((m = KEY_LOG_RE.exec(start)) !== null) {
    entries.push(
      m[1]
        .split(",")
        .map((s) => s.trim())
        .filter((s) => s.length > 0)
        .map((s) => Number(s)),
    );
  }
  return entries;
}

export async function waitForKeyLog(
  logPath: string,
  expected: readonly number[],
  baselineOffset: number,
  options: { timeoutMs?: number; pollMs?: number } = {},
): Promise<number[][]> {
  const timeout = options.timeoutMs ?? 5000;
  const poll = options.pollMs ?? 50;
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    const entries = keyLogEntries(logPath, baselineOffset);
    if (entries.some((e) => arraysEqual(e, expected))) return entries;
    await new Promise((r) => setTimeout(r, poll));
  }
  throw new Error(
    `Timed out waiting for [${expected.join(", ")}]; new entries since baseline: ${JSON.stringify(keyLogEntries(logPath, baselineOffset))}`,
  );
}

function arraysEqual(a: readonly number[], b: readonly number[]): boolean {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
  return true;
}