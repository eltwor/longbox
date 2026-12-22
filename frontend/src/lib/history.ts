/**
 * History's pure rules, as functions.
 *
 * The page is five accordions of grouped issues, and three of its decisions are
 * easy to get subtly wrong in JSX: what a month is called, which months are
 * open, and how a month's groups and an edition's series blocks are ordered.
 * They live here, with unit tests and no React (DESIGN.md pattern 3, D2).
 */

import type { HistoryGroup, HistoryIssue, HistoryMonth } from "../api";
import { pluralise } from "./text";

/** `2026-11` → `November 2026`. Never `2026-11` on the page. */
export function monthTitle(month: string): string {
  const match = /^(\d{4})-(\d{2})$/.exec(month);
  if (!match) return month;
  const date = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, 1));
  return new Intl.DateTimeFormat("en-GB", {
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  }).format(date);
}

/**
 * The month that is open on load: the newest one, which is the first the API
 * sends. Nothing read means nothing to open.
 */
export function defaultMonth(months: { month: string }[]): string | null {
  return months[0]?.month ?? null;
}

/**
 * D22: the months the URL names — `month=2026-11,2026-10` is a bookmark of two
 * open accordions. Anything that is not `YYYY-MM` and anything repeated is
 * dropped, so a hand-edited address cannot open nothing, or one month twice.
 */
export function parseMonths(value: string | undefined): string[] {
  if (!value) return [];
  const seen = new Set<string>();
  const months: string[] = [];
  for (const part of value.split(",")) {
    const text = part.trim();
    if (!/^\d{4}-\d{2}$/.test(text) || seen.has(text)) continue;
    seen.add(text);
    months.push(text);
  }
  return months;
}

/**
 * The open months as the URL's comma list, in the page's order (newest first).
 *
 * Page order, not click order: the address of two open months is one string no
 * matter which of them was opened first, so two readers of the same screen share
 * a link. Empty means no parameter at all.
 */
export function monthParam(open: readonly string[], order: readonly string[]): string {
  const named = new Set(open);
  return order.filter((month) => named.has(month)).join(",");
}

/** Toggle one month, keeping the page's order. The other open months stay open. */
export function toggleMonth(
  open: readonly string[],
  month: string,
  order: readonly string[],
): string[] {
  const next = open.includes(month)
    ? open.filter((entry) => entry !== month)
    : [...open, month];
  const named = new Set(next);
  return order.filter((entry) => named.has(entry));
}

/**
 * D0c: a month's day strip — issues read on each day, the 1st first.
 *
 * One cell per day of that calendar month, so a 31-day month has 31 cells and
 * February has 28 or 29; a read dated outside the month it is grouped under cannot
 * happen, but a bad date is dropped rather than thrown, because a strip is not
 * worth an error page. This replaced `trackRatio`: the strip's steps are absolute,
 * so a month no longer needs to know how busy its neighbours are.
 */
export function monthDays(month: HistoryMonth): number[] {
  const match = /^(\d{4})-(\d{2})$/.exec(month.month);
  if (!match) return [];
  const year = Number(match[1]);
  const index = Number(match[2]);
  const length = new Date(Date.UTC(year, index, 0)).getUTCDate();
  const days = new Array<number>(length).fill(0);
  for (const group of month.groups) {
    for (const issue of group.issues) {
      // The day is only meaningful if the date belongs to this month: the strip is
      // the month's shape, not a tally of everything in the group.
      if (issue.read_at.slice(0, 7) !== month.month) continue;
      const day = Number(issue.read_at.slice(8, 10));
      if (Number.isInteger(day) && day >= 1 && day <= length) days[day - 1] += 1;
    }
  }
  return days;
}

/**
 * A month's groups: most issues first, then by name. The bulkiest book comes
 * first because a month exists to be looked through, not alphabetised.
 */
export function orderGroups(groups: HistoryGroup[]): HistoryGroup[] {
  return [...groups].sort(
    (a, b) => b.issue_count - a.issue_count || a.label.localeCompare(b.label),
  );
}

/** A group's issues in reading order: the API already sorts by number. */
export function readingOrder(issues: HistoryIssue[]): HistoryIssue[] {
  return issues;
}

/**
 * An edition can hold several volumes, so its body is one block per series,
 * each labelled with the volume it came from. A volume group is one block and
 * needs no label — it is the row's own title.
 *
 * D188 corrects the split: it used to keep *consecutive* same-series runs, so an
 * omnibus whose issues interleave — the Green Lantern by Geoff Johns Omnibus, GL Rebirth
 * #1 next to GL #7, and so on — printed GL Rebirth as a dozen one-pill blocks, "all
 * separated". A block is a series, so the grouping is by series name across the whole
 * group: one block, one row of pills, ordered by number. Each block carries the volume
 * its series is addressed by, which is what the label links to.
 */
export type SeriesBlock = {
  series: string;
  cvVolumeId: number | null;
  issues: HistoryIssue[];
};

export function seriesBlocks(group: HistoryGroup): SeriesBlock[] {
  const blocks: SeriesBlock[] = [];
  const bySeries = new Map<string, SeriesBlock>();
  for (const issue of group.issues) {
    let block = bySeries.get(issue.series_name);
    if (!block) {
      block = {
        series: issue.series_name,
        cvVolumeId: issue.cv_volume_id ?? null,
        issues: [],
      };
      bySeries.set(issue.series_name, block);
      blocks.push(block);
    }
    // The API already orders a group's issues by number; the first block's volume is
    // the series' own, and an issue that knows a volume fills a block that does not.
    if (block.cvVolumeId === null && issue.cv_volume_id != null) {
      block.cvVolumeId = issue.cv_volume_id;
    }
    block.issues.push(issue);
  }
  return blocks;
}

/** D188: the volume page a series block's label opens, or null when nobody knows one. */
export function seriesBlockHref(block: SeriesBlock): string | null {
  return block.cvVolumeId === null ? null : `#/volumes/${block.cvVolumeId}`;
}

/**
 * The word above a row's title (D23).
 *
 * For a book group it is the owner's own distinction: `Owned` is a book they said
 * they have, `Read via` is a book they read through but never marked owned — an
 * omnibus borrowed, a library copy. A read grouped under a book that is not owned
 * can only be there because somebody said so, which is exactly what `Read via`
 * states. A series group is `Volume`, because it is the fallback: no book claimed
 * these reads.
 */
export function groupKindLabel(group: HistoryGroup): string {
  if (group.kind !== "edition") return "Volume";
  return group.owned === true ? "Owned" : "Read via";
}

/**
 * What the read-via write says when it comes back (D23).
 *
 * A book that holds some of the group's reads moves those and leaves the rest, so
 * the sentence says both numbers: pretending ten moved when three did would make
 * the next look at the page a surprise.
 */
export function readViaMessage(book: string | null, moved: number, kept: number): string {
  if (book === null) {
    return `${pluralise(moved, "read")} back in their usual place`;
  }
  const head = `${pluralise(moved, "read")} now under ${book}`;
  return kept > 0 ? `${head} · ${pluralise(kept, "read")} stayed` : head;
}

/** A pill's hover text: the day it was read, not a column (D2). */
export function readTitle(readAt: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(readAt);
  if (!match) return `Read ${readAt}`;
  const date = new Date(
    Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3])),
  );
  const day = new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  }).format(date);
  return `Read ${day}`;
}

/** `data-history-group`: stable across a refetch, and how a test finds the row. */
export function groupKey(group: HistoryGroup): string {
  return group.custom ? `custom-${group.id}` : `${group.kind}-${group.id}`;
}

/**
 * D39: the page a History group's row opens, as the `href` a browser gets.
 *
 * A series group goes to its volume page (`#/volumes/<id>`) — and that route is
 * addressed by the ComicVine volume, not by the canonical series the group is
 * keyed on, which is why the row carries `cv_volume_id`. D24's unlisted volume has
 * a page too: its group is keyed by the volume it came from, and the route wants
 * exactly that id (D71 corrected D39, which had read the negative key as "no
 * page"). A series whose volume the catalogue never named, and a book group, take
 * the branches below.
 *
 * A book group goes to the Editions page with the book selected, the param D36
 * made. A custom book lives in the other id space, so its key is prefixed —
 * `?ed=3` would open canonical edition 3, a different book.
 */
export function groupHref(group: HistoryGroup): string | null {
  if (group.kind === "volume") {
    return group.cv_volume_id == null ? null : `#/volumes/${group.cv_volume_id}`;
  }
  return `#/editions?ed=${group.custom ? `custom:${group.id}` : group.id}`;
}

/** `#1–#52` for the 52 series: the pill the month is famous for. */
export function runSummary(numbers: string[]): string {
  if (numbers.length === 0) return "";
  if (numbers.length === 1) return `#${numbers[0]}`;
  return `#${numbers[0]}–#${numbers[numbers.length - 1]}`;
}
