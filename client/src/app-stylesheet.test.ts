import { describe, expect, it } from "vitest";
import { partialFiles, stylesheetPartials } from "./app-stylesheet";

describe("style.css index", () => {
  it("imports every partial in styles/ exactly once", () => {
    expect([...stylesheetPartials()].sort()).toEqual([...partialFiles()].sort());
  });
});
