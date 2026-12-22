/**
 * D8's pure rules: what a row says, what the pane says, and when Browse asks.
 *
 * The label itself comes from the server (`kind_label`), because GCD's `binding`
 * vocabulary is read there and one source of truth is enough. Everything here is
 * arithmetic and wording, so it is testable without a server and without jsdom.
 */

import type { OwnedEdition } from "../api";
import type { LibraryIssue } from "../types";

/**
 * D21: the eight words a kind usually is, with the label each one prints.
 *
 * The eight are migration 0024's derivation, kept in the order a picker reads them.
 * Since D38 the table accepts any word of 1-40 characters, so this is the suggestion
 * base and not the limit: `kindChoices` puts these first and appends the library's
 * own words after them. Collections first (single, trade, omnibus, compendium), then
 * the four bindings a single issue can carry.
 */
export const KIND_CHOICES: { word: string; label: string }[] = [
  { word: "single", label: "Single issue" },
  { word: "trade", label: "Trade" },
  { word: "omnibus", label: "Omnibus" },
  { word: "compendium", label: "Compendium" },
  { word: "hardcover", label: "Hardcover" },
  { word: "paperback", label: "Paperback" },
  { word: "squarebound", label: "Squarebound" },
  { word: "stapled", label: "Stapled" },
];

/**
 * The longest kind word the column holds (migration 0030's CHECK, 40 characters).
 *
 * The route's one 422 since D38, so the field stops the keystroke rather than sending
 * a word the server would have to refuse.
 */
export const KIND_MAX_LENGTH = 40;

/**
 * The label for a kind word. An unknown word is printed as itself, never hidden.
 *
 * D38: a word nobody enumerated is capitalised the way the server prints it ("compact"
 * reads "Compact"), so the picker's list and the badge beside it cannot spell the same
 * kind two ways.
 */
export function kindChoiceLabel(word: string): string {
  return (
    KIND_CHOICES.find((choice) => choice.word === word)?.label ??
    word
      .split(/\s+/)
      .filter(Boolean)
      .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
      .join(" ")
  );
}

/**
 * The picker's words, as the server answers them (D38).
 *
 * `GET /editions/kinds` already returns the eight in use first and the owner's own
 * words after them, alphabetically, so this only has to label them. An empty answer —
 * a failed fetch — falls back to the eight, because a picker with no words is worse
 * than one without the library's extras; free text is always allowed beside it.
 */
export function kindChoices(words: string[]): { word: string; label: string }[] {
  if (words.length === 0) return KIND_CHOICES;
  return words.map((word) => ({ word, label: kindChoiceLabel(word) }));
}

/** How far through a book the reader is, as the Progress track's width. */
export function progress(read: number, total: number): number {
  if (total <= 0) return 0;
  const ratio = (read / total) * 100;
  return Math.max(0, Math.min(100, Math.round(ratio)));
}

/** The mono count on a row: `8 / 8`. Never a percentage (DESIGN's ban). */
export function countLabel(read: number, total: number): string {
  return `${read} / ${total}`;
}

/**
 * The pane's own mono line: `hardcover · owned · 8 read · 8 total`.
 *
 * Plain words, no ids, no source names. A book that is not owned says so, because
 * the Own toggle beside it is the only place that fact can be changed.
 */
export function paneStats(
  kindLabel: string,
  owned: boolean,
  read: number,
  total: number,
): string {
  const parts = [kindLabel.toLowerCase()];
  parts.push(owned ? "owned" : "not owned");
  parts.push(`${read} read`);
  parts.push(`${total} total`);
  return parts.join(" · ");
}

/** The page header's line: `0 owned · 1,796 touching your shelf`. */
export function headerMeta(owned: number, shelf: number): string {
  return `${owned.toLocaleString("en-GB")} owned · ${shelf.toLocaleString(
    "en-GB",
  )} touching your shelf`;
}

/**
 * A selection in the URL, in the short form a shared link and a CSV use: a bare id
 * for a derived book (`?ed=2278`). Only a custom book spells its kind out, because
 * the two id spaces overlap and one number cannot say which — `parseSelection`
 * still reads the old `edition:<id>` form, so existing bookmarks keep working.
 */
export function selectionKey(kind: "edition" | "custom", id: number): string {
  return kind === "custom" ? `custom:${id}` : String(id);
}

/**
 * Read a `?ed=` back. Anything malformed is "nothing chosen", not a crash.
 *
 * D36: a bare number is a derived edition. The volume page's edition cards link
 * with `?ed=<id>` because the book they name is one, and the id spaces only
 * collide for the owner's own books — which a card never points at. The
 * `edition:`/`custom:` forms stay, so a bookmark and the page's own `syncParams`
 * still read back.
 */
export function parseSelection(
  value: string | undefined,
): { kind: "edition" | "custom"; id: number } | null {
  if (!value) return null;
  const [rawKind, rawId] = value.split(":");
  const bare = Number(rawKind);
  if (rawId === undefined && Number.isInteger(bare) && bare > 0) {
    return { kind: "edition", id: bare };
  }
  if (rawKind !== "edition" && rawKind !== "custom") return null;
  const id = Number(rawId);
  if (!Number.isInteger(id) || id <= 0) return null;
  return { kind: rawKind, id };
}

/**
 * The panel's filter, over the rows the server already sent.
 *
 * The Owned panel is tens of rows, not thousands, so this is a substring match in
 * the browser rather than a request per keystroke.
 */
export function filterOwned(
  items: OwnedEdition[],
  needle: string,
): OwnedEdition[] {
  const query = needle.trim().toLowerCase();
  if (!query) return items;
  return items.filter(
    (item) =>
      item.display_title.toLowerCase().includes(query) ||
      item.kind_label.toLowerCase().includes(query),
  );
}

/** Browse is search-first: it asks only once there is something to ask about. */
export function browseReady(query: string, kind: string): boolean {
  return query.trim().length > 0 || kind !== "collections";
}

/** `8 issues`, `1 issue` — the sidebar's and the pane's plural. */
export function issuesLabel(count: number): string {
  return `${count} ${count === 1 ? "issue" : "issues"}`;
}

/** The empty pane's sentence, which depends on whether there is anything to choose. */
export function emptyPaneCopy(hasRows: boolean): string {
  return hasRows
    ? "Choose a book on the left to see what is inside it."
    : "No owned editions yet. Browse the catalogue and press Own on a book you have.";
}

/**
 * D79: the picker's matches, folded into one group per volume.
 *
 * The picker offers whole runs — "add all 8 from this volume" is one click and one
 * request — so the matches are grouped by the series name the row already prints,
 * and the biggest run comes first: somebody searching "Batman" wants the volume with
 * a stack of issues at hand, not the annual he has to scroll past.
 */
export function pickGroups(
  issues: LibraryIssue[],
): { volume: string; issues: LibraryIssue[] }[] {
  const groups = new Map<string, LibraryIssue[]>();
  for (const issue of issues) {
    const found = groups.get(issue.series_name);
    if (found) found.push(issue);
    else groups.set(issue.series_name, [issue]);
  }
  return Array.from(groups, ([volume, found]) => ({ volume, issues: found })).sort(
    (a, b) =>
      b.issues.length - a.issues.length ||
      a.volume.localeCompare(b.volume, "en-GB"),
  );
}
