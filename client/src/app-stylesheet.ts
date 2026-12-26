import { readdirSync, readFileSync } from "node:fs";
import { resolve } from "node:path";

const IMPORT = /^@import "\.\/styles\/([\w-]+\.css)";$/;

/** The partials ``style.css`` imports, in cascade order. */
export function stylesheetPartials(): string[] {
  return readFileSync(resolve(__dirname, "style.css"), "utf8")
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .split("\n")
    .filter((line) => line.trim() !== "")
    .map((line) => {
      const match = line.match(IMPORT);
      if (!match) throw new Error(`style.css should only @import partials, found: ${line}`);
      return match[1];
    });
}

export function partialFiles(): string[] {
  return readdirSync(resolve(__dirname, "styles")).filter((name) => name.endsWith(".css"));
}

/** The whole app stylesheet as one string, for tests that assert on CSS text. */
export function appStylesheet(): string {
  return stylesheetPartials()
    .map((name) => readFileSync(resolve(__dirname, "styles", name), "utf8"))
    .join("\n");
}
