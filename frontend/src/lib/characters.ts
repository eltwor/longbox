/**
 * The rules the Characters pages apply, as pure functions.
 *
 * The pages fetch one payload each and render it; everything that decides *what*
 * they render — the pair's title, a volume row's mono line, whether "Show more"
 * exists, which row starts open — lives here, where it can be tested without a
 * server.
 *
 * DESIGN.md is the reason several of these exist at all: every count is pluralised
 * by the Layout helper (pattern 14's `128 issues · 29 volumes`), a coverage caveat
 * is one dim mono line (pattern 12), and a chip list over twelve gets "Show all N"
 * (pattern 8).
 */

import type { CharacterVolumeGroup, CharacterVolumeIssue } from "../api";
import type { LinkTo } from "../components/ui/EntityLink";
import { countPair, pluralise, thousands } from "./text";

/** DESIGN pattern 14: the result header, "Batman + Jason Todd" or one name. */
export function resultTitle(a: string, b: string | null): string {
  return b === null ? a : `${a} + ${b}`;
}

/** A volume row's mono line: `1940 · 22 issues · 22 read`. */
export function groupMeta(group: CharacterVolumeGroup): string {
  const parts: string[] = [];
  if (group.year !== null) parts.push(String(group.year));
  parts.push(pluralise(group.issue_count, "issue"));
  if (group.read_count > 0) parts.push(`${thousands(group.read_count)} read`);
  return parts.join(" · ");
}

/** The pair header's line, both halves pluralised: `102 issues · 25 volumes`. */
export function pairLine(issues: number, volumes: number): string {
  return countPair(issues, volumes);
}

/** D5's coverage caveat: one dim mono line, never a paragraph. */
export function coverageLine(indexed: number, total: number): string {
  return `${thousands(indexed)} of ${thousands(total)} shelf issues have a character`;
}

/** The landing's header line: characters you have read, and characters you own. */
export function landingLine(read: number, onShelf: number): string {
  return `${thousands(read)} read · ${thousands(onShelf)} on shelf`;
}

/** "Show more" only when there is more than what is on screen. */
export function showMoreLabel(total: number, shown: number): string | null {
  if (shown >= total) return null;
  return total - shown === 1 ? "Show 1 more" : `Show ${thousands(total - shown)} more`;
}

/** The typeahead's overflow row: `Catalog only · 12`. */
export function catalogLabel(count: number): string {
  return `Catalog only · ${thousands(count)}`;
}

/**
 * The pill list needs the chip state, not the payload's field order.
 *
 * D19: a chip is a link to its issue, so each one carries a `LinkTo` when the
 * payload knows which shelf issue it is. A catalogue-only appearance has no
 * canonical row, and its chip stays text rather than opening the wrong page.
 */
export function pillIssues(
  issues: CharacterVolumeIssue[],
  linkFor?: (canonicalIssueId: number) => LinkTo | null,
): {
  number: string;
  read: boolean;
  onShelf: boolean;
  link?: LinkTo;
  storyTitle?: string;
}[] {
  return issues.map((issue) => {
    const id = issue.canonical_issue_id ?? null;
    const link = id === null ? null : (linkFor?.(id) ?? null);
    const storyTitle = issue.story_title ?? null;
    return {
      number: issue.number,
      read: issue.read,
      onShelf: issue.on_shelf,
      ...(link ? { link } : {}),
      // D187: the story travels with the chip, and only where the issue's own stories
      // make it worth saying — the API has already applied that rule.
      ...(storyTitle ? { storyTitle } : {}),
    };
  });
}

/**
 * The row that opens with the page: the first volume in the list, which is the
 * one the server sorted first (by name). A page that opens every row renders 716
 * chips for a character you have read a lot of.
 */
export function defaultOpen(groups: CharacterVolumeGroup[]): number | null {
  return groups.length > 0 ? groups[0].series_id : null;
}

/**
 * C5: the read-only issue filter, applied to the payload the server already
 * sent — no second request, and the scope tabs keep their own meaning. A group
 * keeps its row only while it holds a read issue, and its counts are rewritten
 * to the rows that remain, so every number the page prints (the row's meta, the
 * result line, the row's collapse count) matches the pills on screen. With the
 * filter off the payload's own groups pass through untouched.
 */
export function filterReadGroups(
  groups: CharacterVolumeGroup[],
  readOnly: boolean,
): CharacterVolumeGroup[] {
  if (!readOnly) return groups;
  return groups
    .map((group) => {
      const issues = group.issues.filter((issue) => issue.read);
      return { ...group, issues, issue_count: issues.length, read_count: issues.length };
    })
    .filter((group) => group.issue_count > 0);
}

/** C5: the result line's counts for the rows actually on screen. */
export function shownTotals(groups: CharacterVolumeGroup[]): { issues: number; volumes: number } {
  return {
    issues: groups.reduce((total, group) => total + group.issue_count, 0),
    volumes: groups.length,
  };
}

/**
 * C5: which row stands open. The payload's default is its first group; when the
 * read filter omits the open group, the first group that remains takes the
 * default instead. This is computed at render time and never written back to
 * state, so toggling the filter off restores the row the reader had open.
 */
export function openGroupFor(
  groups: CharacterVolumeGroup[],
  openGroup: number | null,
  readOnly: boolean,
): number | null {
  if (!readOnly || openGroup === null) return openGroup;
  return groups.some((group) => group.series_id === openGroup)
    ? openGroup
    : defaultOpen(groups);
}

/**
 * The name as ComicVine's slugs are built: lowercased, everything that is not a
 * letter or a digit collapsed to one dash, no leading or trailing dash.
 */
export function characterSlug(name: string | null | undefined): string {
  const slug = (name ?? "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return slug || "character";
}

/**
 * The ComicVine page for a character, when the catalogue gave us its id.
 *
 * D108: the resource type is 4005 for a character — 4050 is a *volume*, so every
 * one of these links used to open a page about something else. ComicVine resolves
 * the id and redirects on a wrong slug, but the owner's expected shape carries the
 * name too, so it is built here from the character's own name and falls back to
 * `character` when there is none to use.
 */
export function comicVineUrl(
  cvCharacterId: number,
  name?: string | null,
): string {
  return `https://comicvine.gamespot.com/${characterSlug(name)}/4005-${cvCharacterId}/`;
}

/** What a picker row prints: the name, and the parenthetical that tells people apart. */
export function pickerLabel(choice: { name: string; disambiguation?: string | null }): string {
  return choice.disambiguation ? `${choice.name} [${choice.disambiguation}]` : choice.name;
}
