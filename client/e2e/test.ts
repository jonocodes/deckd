import { test as base } from "@playwright/test";

import { daemonLogPath, daemonPort } from "./daemons.js";

export { expect } from "@playwright/test";
export type { Locator, Page } from "@playwright/test";

/** Points each worker at its own fixture daemon from playwright.config.ts. */
export const test = base.extend<{ daemonLog: string }>({
  baseURL: async ({}, use, testInfo) => {
    await use(`http://localhost:${daemonPort(testInfo.parallelIndex)}`);
  },
  daemonLog: async ({}, use, testInfo) => {
    await use(daemonLogPath(daemonPort(testInfo.parallelIndex)));
  },
});
