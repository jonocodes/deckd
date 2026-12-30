import { test, expect, type Page } from "@playwright/test";
import { spawn, type ChildProcess } from "node:child_process";
import { copyFileSync, existsSync, mkdirSync, openSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

// The shared fixture daemon runs with --no-auth, so this spec owns a second
// daemon with a password: the gate and the reconnect re-auth are only real
// across the actual client/daemon boundary, and restarting it needs a process
// this spec controls.

const repoRoot = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
const port = Number(process.env.DECKD_E2E_PORT ?? 8975) + 100;
const baseURL = `http://localhost:${port}`;
const workDir = `/tmp/deckd-e2e-auth-${port}`;
const PASSWORD = "e2e-correct-horse";

let daemon: ChildProcess | undefined;

function deckdBin(): string {
  const venv = join(repoRoot, ".venv", "bin", "deckd");
  return existsSync(venv) ? venv : "deckd";
}

async function waitForHealth(up: boolean): Promise<void> {
  const deadline = Date.now() + 20_000;
  while (Date.now() < deadline) {
    const ok = await fetch(`${baseURL}/health`).then((r) => r.ok, () => false);
    if (ok === up) return;
    await new Promise((r) => setTimeout(r, 100));
  }
  throw new Error(`auth daemon on :${port} never became ${up ? "healthy" : "unreachable"}; see ${workDir}/daemon.log`);
}

async function startDaemon(): Promise<void> {
  const log = openSync(join(workDir, "daemon.log"), "a");
  daemon = spawn(
    deckdBin(),
    [
      "--decks-dir", join(workDir, "decks"),
      "--client-dist", join(repoRoot, "client", "dist"),
      "--password-file", join(workDir, "password"),
      "--no-focus",
      "--port", String(port),
    ],
    {
      cwd: repoRoot,
      env: { ...process.env, PYTHONPATH: "scripts/no-evdev", DECKD_FAKE_INPUT: "1", PYTHONUNBUFFERED: "1" },
      stdio: ["ignore", log, log],
    },
  );
  await waitForHealth(true);
}

async function stopDaemon(): Promise<void> {
  if (!daemon || daemon.exitCode !== null) return;
  const exited = new Promise((r) => daemon!.once("exit", r));
  daemon.kill("SIGTERM");
  await exited;
  await waitForHealth(false);
}

async function expectConnected(page: Page, timeout?: number) {
  await expect(page.locator(".grid .cell .label").first()).toBeVisible({ timeout });
  await expect(page.locator(".conn-overlay")).toHaveCount(0, { timeout });
}

async function signIn(page: Page, password: string) {
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Connect" }).click();
}

test.describe("password auth against a daemon with auth on", () => {
  test.beforeAll(async () => {
    rmSync(workDir, { recursive: true, force: true });
    mkdirSync(join(workDir, "decks"), { recursive: true });
    copyFileSync(join(repoRoot, "decks", "default.yaml"), join(workDir, "decks", "default.yaml"));
    writeFileSync(join(workDir, "password"), `${PASSWORD}\n`, { mode: 0o600 });
    await startDaemon();
  });

  test.afterAll(async () => {
    await stopDaemon();
  });

  test("a new client is gated, a wrong password is refused, the right one connects", async ({ page }) => {
    await page.goto(`${baseURL}/index.html`);
    await expect(page.getByText("Enter the password to connect.")).toBeVisible();
    await expect(page.locator(".grid")).toHaveCount(0);

    const input = page.getByLabel("Password", { exact: true });
    await input.fill("not-the-password");
    const toggle = page.locator(".password-gate-toggle");
    await page.keyboard.press("Tab");
    await expect(toggle).toBeFocused();
    for (const key of ["Space", "Enter"]) {
      for (const type of ["text", "password"]) {
        await page.keyboard.press(key);
        await expect(toggle).toBeFocused();
        await expect(input).toHaveAttribute("type", type);
        await expect(input).toHaveValue("not-the-password");
        await expect(page.getByText("Enter the password to connect.")).toBeVisible();
      }
    }
    await input.fill("hunter");
    for (const char of ["2", "3"]) {
      await toggle.click();
      await expect(input).toBeFocused();
      await page.keyboard.type(char);
      await expect(input).toHaveValue(char === "2" ? "hunter2" : "hunter23");
      await expect(page.getByText("Enter the password to connect.")).toBeVisible();
    }
    await signIn(page, "not-the-password");
    await expect(page.getByText("Incorrect password. Try again.")).toBeVisible();

    await signIn(page, PASSWORD);
    await expectConnected(page);

    await page.reload();
    await expectConnected(page);
  });

  test("a stale stored password lands on the gate, not a reconnect loop", async ({ page }) => {
    await page.addInitScript(() => window.localStorage.setItem("deckd.password", "stale"));
    await page.goto(`${baseURL}/index.html`);
    await expect(page.getByText("Incorrect password. Try again.")).toBeVisible();
    await expect(page.locator(".conn-overlay")).toHaveCount(0);
    await expect(page.locator(".grid")).toHaveCount(0);
  });

  test("after a daemon restart the client reconnects with its stored password", async ({ page }) => {
    await page.addInitScript((pw) => window.localStorage.setItem("deckd.password", pw), PASSWORD);
    await page.goto(`${baseURL}/index.html`);
    await expectConnected(page);

    await stopDaemon();
    await expect(page.locator(".conn-overlay")).toBeVisible();

    await startDaemon();
    // The client's reconnect backoff caps at 8 s.
    await expectConnected(page, 15_000);
    await expect(page.getByLabel("Password", { exact: true })).toHaveCount(0);
  });

  test("the HTTP API needs the password header", async ({ request }) => {
    expect((await request.post(`${baseURL}/reload`)).status()).toBe(401);
    const wrong = await request.post(`${baseURL}/reload`, { headers: { "X-Deckd-Password": "nope" } });
    expect(wrong.status()).toBe(401);
    const ok = await request.post(`${baseURL}/reload`, { headers: { "X-Deckd-Password": PASSWORD } });
    expect(ok.status()).toBe(200);
  });
});
