/** Site-name suggestions for the editor's "deck for this site" option.
 *
 *  The browser branch of the creation form used to offer the *whole* tab
 *  title as the match (``title:*Watch Dark Matter - Apple TV*``), which only
 *  ever matches that one page. These pin the replacement: split the title
 *  into its parts and offer each as a pattern, site name first.
 *  Titles are the real ones from the streaming decks' tests. */
import { describe, expect, it } from "vitest";
import { siteOptions } from "./siteTitle";

const names = (title: string) => siteOptions(title).map((o) => o.displayName);

describe("siteOptions", () => {
  it("puts a trailing site name first", () => {
    expect(names("Watch Dark Matter - Apple TV")).toEqual(["Apple TV", "Watch Dark Matter"]);
  });

  it("drops the browser's own name from the end of the title", () => {
    expect(names("Some Video - YouTube — Mozilla Firefox")).toEqual(["YouTube", "Some Video"]);
    expect(names("Inbox | Fastmail - Google Chrome")).toEqual(["Fastmail", "Inbox"]);
  });

  it("splits on colons and pipes too", () => {
    expect(names("Prime Video: Wildwood")).toEqual(["Wildwood", "Prime Video"]);
    expect(names("Frozen | Watch on Disney+")).toEqual(["Watch on Disney+", "Frozen"]);
  });

  it("treats non-breaking spaces and invisible direction marks as plain text", () => {
    // Apple's real title: leading U+200E, NBSP inside "Apple TV".
    expect(names("‎Watch Severance - Apple TV")).toEqual(["Apple TV", "Watch Severance"]);
  });

  it("offers a single-part title as-is", () => {
    expect(names("Netflix")).toEqual(["Netflix"]);
  });

  it("does not split hyphenated words", () => {
    expect(names("Spider-Man - Disney+")).toEqual(["Disney+", "Spider-Man"]);
  });

  it("drops duplicates and empty parts", () => {
    expect(names("YouTube - YouTube")).toEqual(["YouTube"]);
    expect(names("   ")).toEqual([]);
    expect(names("")).toEqual([]);
  });

  it("builds a contains-pattern for each part", () => {
    expect(siteOptions("Watch Dark Matter - Apple TV")[0]).toEqual({
      match: "title:*Apple TV*",
      displayName: "Apple TV",
    });
  });

  it("escapes glob characters so they match literally", () => {
    expect(siteOptions("[LIVE] News? - Site*")[0].match).toBe("title:*Site[*]*");
    expect(siteOptions("[LIVE] News? - Site*")[1].match).toBe("title:*[[]LIVE] News[?]*");
  });
});
