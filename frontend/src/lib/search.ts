/**
 * D10's pure rules: what a search row says, and how the issue filter narrows.
 *
 * Search is local — one request per settled query — and the volume page's issues
 * are already in memory (D146 dropped the shelf-wide wall these rules were first
 * written for; the filter stayed, because the volume page asks the same question),
 * so the rules that decide what is shown live here, where they can be tested
 * without a server or a DOM.
 */

import { pluralise } from "./text";

/** The issue filter's three states, one of which is always pressed. */
export type GalleryFilter = "all" | "unread" | "read";

/** The mono line under the Search title: "1 result for “robin”". */
export function searchMeta(total: number, query: string): string {
  return `${pluralise(total, "result")} for “${query}”`;
}

/** A series row's meta: "26 issues · 26 read". Read is a count, not a rate. */
export function resultMeta(issues: number, read: number): string {
  return `${pluralise(issues, "issue")} · ${read} read`;
}

/** A creator row's meta: "64 read", and "0 read" when nothing is read. */
export function readLabel(read: number): string {
  return `${read} read`;
}

/**
 * The wall's own filter, now the volume page's: a volume name or an issue number.
 *
 * `#23` and `23` are the same question, because a reader who types one of them
 * means the number they see under the cover.
 */
export function matchesQuery(
  issue: { series_name: string; issue_number: string },
  query: string,
): boolean {
  const needle = query.trim().toLowerCase();
  if (!needle) return true;
  const number = needle.replace(/^#/, "");
  if (number && issue.issue_number.toLowerCase() === number) return true;
  if (number && issue.issue_number.toLowerCase().startsWith(number)) return true;
  return issue.series_name.toLowerCase().includes(needle);
}

/**
 * The issues the grid shows: the chip first, then the box.
 *
 * The order is the shelf's, which is the order the payload arrived in — this
 * function only removes rows, it never re-sorts them.
 */
export function filterIssues<T extends {
  read: boolean;
  series_name: string;
  issue_number: string;
}>(issues: T[], filter: GalleryFilter, query: string): T[] {
  return issues.filter((issue) => {
    if (filter === "read" && !issue.read) return false;
    if (filter === "unread" && issue.read) return false;
    return matchesQuery(issue, query);
  });
}

/** A page number that exists, whatever the filter did to the count. */
export function clampPage(page: number, pageCount: number): number {
  if (!Number.isFinite(page) || page < 1) return 1;
  return Math.min(Math.floor(page), Math.max(1, pageCount));
}

