/** deckd can't see the tab's URL, and a whole-title match would only ever fit
 *  one page, so each part of the title is offered as a ``title:*part*``
 *  pattern. Sites usually put their name last, so parts come last-first. */

export interface SiteOption {
  match: string;
  displayName: string;
}

/** Separators sites put between page and site name. Hyphens only count
 *  with spaces either side, so "Spider-Man" stays whole. */
const SEPARATOR = /\s+[-–—|·•]\s+|:\s+/;

/** Names browsers append to the window title ("… — Mozilla Firefox"). */
const BROWSER_NAME =
  /^(mozilla firefox|firefox|google chrome|chrome|chromium|brave|microsoft edge|edge|vivaldi|opera|safari|librewolf|zen browser|waterfox|floorp|epiphany|web)$/i;

/** Invisible direction marks some sites (Apple) put in titles. */
const BIDI_MARKS = /[‎‏‪-‮⁦-⁩]/g;

function escapeGlob(text: string): string {
  return text.replace(/[*?[]/g, "[$&]");
}

export function siteOptions(title: string): SiteOption[] {
  const clean = title.replace(BIDI_MARKS, "").replace(/\s+/g, " ").trim();
  const parts = clean.split(SEPARATOR).map((p) => p.trim()).filter(Boolean);
  if (parts.length > 1 && BROWSER_NAME.test(parts[parts.length - 1])) parts.pop();
  const seen = new Set<string>();
  const options: SiteOption[] = [];
  for (const part of parts.reverse()) {
    const key = part.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    options.push({ match: `title:*${escapeGlob(part)}*`, displayName: part });
  }
  return options;
}
