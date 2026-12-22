/**
 * The rules the volume page applies, as pure functions.
 *
 * The page itself fetches one payload and renders it; everything that decides
 * *what* it renders — which issues a filter keeps, what the header's two mono
 * lines say, which group a credit belongs to — lives here, where it can be tested
 * without a server.
 *
 * DESIGN.md is the reason several of these exist at all: counts are pluralised by
 * one helper (Layout), a list longer than twelve chips gets "Show all N" (pattern
 * 8), and a table never exceeds five columns (pattern 10).
 */

import type {
  VolumePageCharacter,
  VolumePageCreator,
  VolumePageEdition,
  VolumePageHeader,
  VolumePageIssue,
} from "../api";
import { displayNumber } from "./pills";
import { pluralise, thousands } from "./text";

export type IssueFilter = "all" | "unread" | "read";

export const ISSUE_FILTERS: readonly IssueFilter[] = ["all", "unread", "read"];

export const FILTER_LABELS: Record<IssueFilter, string> = {
  all: "All",
  unread: "Unread",
  read: "Read",
};

/** Table mode's page size, and pattern 8's cap on an unprompted chip list. */
export const TABLE_PAGE_SIZE = 50;
export const CHIP_CAP = 12;

/** Issue numbers are strings: "23.1" and "616a" are real, and never parsed. */
function numeric(value: string): number | null {
  return /^[1-9]\d*$/.test(value) ? Number(value) : null;
}

/**
 * The filter chips, in reading order.
 *
 * D113 removed the "#…" text box that used to sit beside them: the owner found it and
 * "Jump to #" redundant, and Jump is the one that takes him to an issue instead of
 * hiding the others. So this is the chips' rule alone, and the search rule went with
 * the box rather than staying here with no caller.
 */
export function filterIssues(
  issues: VolumePageIssue[],
  filter: IssueFilter,
): VolumePageIssue[] {
  return issues.filter((issue) => {
    if (filter === "read" && !issue.read) return false;
    if (filter === "unread" && issue.read) return false;
    return true;
  });
}

/** "716 issues, 37 read" in the two forms a tab count and a chip need. */
export function issueCounts(
  issues: VolumePageIssue[],
): Record<IssueFilter, number> {
  const read = issues.filter((issue) => issue.read).length;
  return { all: issues.length, unread: issues.length - read, read };
}

/** "716 issues · 1940" — the first mono line under the title. */
export function metaLine(header: VolumePageHeader): string {
  const parts = [pluralise(header.issue_total, "issue")];
  if (header.start_year !== null) parts.push(String(header.start_year));
  return parts.join(" · ");
}

/** A stored date as a reader says it: ISO in, "2 Jul 2026" out. */
export function shortDate(value: string | null): string {
  if (!value) return "";
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) return value;
  const date = new Date(
    Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3])),
  );
  return new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  }).format(date);
}

/**
 * D113: the read line as segments, because one run-on string is a paragraph.
 *
 * "37 of 716 issues read first read 2 Jul 2026 last read 9 Sep 2026" is what the owner
 * saw, and it reads as one sentence repeating "read" three times. Each fact is its own
 * segment now: a count, then the first mark, then the last one, and the page puts a dim
 * separator between them (`ReadLine` in the volume view). The words are unchanged —
 * the count still ends in "read", the dates still say "first read" / "last read" — so
 * every assertion that reads this line's text still means what it meant.
 *
 * An unread volume has one segment: the dates are its own read events, and "first
 * read —" would be a column of nothing.
 */
export function readSegments(header: VolumePageHeader): string[] {
  const segments = [
    `${thousands(header.read_total)} of ${pluralise(header.issue_total, "issue")} read`,
  ];
  if (header.read_total > 0) {
    segments.push(`first read ${shortDate(header.first_read)}`);
    segments.push(`last read ${shortDate(header.last_read)}`);
  }
  return segments;
}

/** The same segments as one string, for a `title` or a test that wants the sentence. */
export function readLine(header: VolumePageHeader): string {
  return readSegments(header).join(" · ");
}

/**
 * D160: the volume's mono line on a phone, where the desktop one wraps to four.
 *
 * "716 issues · 1940" and "37 of 716 issues read · first read … · last read …" are two
 * lines of small type in a ~230px column beside a cover; D160 folds the year in and
 * states the run's progress once, so the header's first row is the book and the second
 * is one sentence with both facts. The year segment is dropped when the volume has none
 * — a dangling separator reads as a missing word. Desktop keeps `metaLine` and
 * `readSegments` byte for byte; the page renders both and hides one by breakpoint.
 */
export function compactMetaLine(header: VolumePageHeader): string {
  const progress = `${thousands(header.read_total)} of ${pluralise(header.issue_total, "issue")} read`;
  return header.start_year === null
    ? progress
    : `${header.start_year} · ${progress}`;
}

/**
 * D160: the two dates alone, because the compact line above already said "read".
 *
 * `readSegments` says "first read" and "last read" because it sits beside a count that
 * repeats the word; here the words would be the third and fourth "read" on one screen.
 * A volume with no read marks has no line at all, which is the rule the segments follow.
 */
export function compactReadLine(header: VolumePageHeader): string | null {
  if (header.read_total === 0) return null;
  return `First ${shortDate(header.first_read)} · Last ${shortDate(header.last_read)}`;
}

/**
 * D113: whether the page offers the next-release date at all.
 *
 * "Set date" is a statement about a run that is still going; on a finished volume it
 * was an affordance that could only write a date nothing would print. The owner's
 * override counts as ongoing here — that is what the override is for.
 */
export function showsNextRelease(header: VolumePageHeader): boolean {
  return header.ongoing === true;
}

/**
 * D113: the label and value of the ongoing toggle, from the effective flag.
 *
 * The menu writes the *opposite* of what the page shows, so the label states the
 * outcome rather than the state: a running volume offers "Mark as finished".
 */
export function ongoingToggleLabel(header: VolumePageHeader): string {
  return header.ongoing === true ? "Mark as finished" : "Mark as ongoing";
}

/**
 * "Next release 2 Dec 2026" — or "… (est.)" when nothing but the calendar says so.
 *
 * Only for a run that is still going: `ongoing` is tri-state, and `null` means the
 * series has no link and nothing states whether it continues, so promising a date
 * for it would be a guess printed in the same type as a fact. A run with no dated
 * issue yet says nothing at all, which is why `date: null` returns null.
 */
export function nextReleaseLine(header: VolumePageHeader): string | null {
  if (header.ongoing !== true) return null;
  const { date, source } = header.next_release;
  if (!date) return null;
  const suffix = source === "estimate" ? " (est.)" : "";
  return `Next release ${shortDate(date)}${suffix}`;
}

/** Today, as a date input wants it, in the reader's own time zone. */export function today(now: Date = new Date()): string {
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60_000);
  return local.toISOString().slice(0, 10);
}

/** DESIGN.md pattern 7's fixed order. Anything else groups as Other. */
export const CREDIT_GROUPS = ["Writer", "Artist", "Cover", "Other"] as const;

export type CreditGroup = {
  role: string;
  people: {
    name: string;
    roles: string;
    issueCount: number;
    /** D114: the creator page, when the index names this person uniquely. */
    canonicalId?: number;
  }[];
};

/**
 * D114: the volume page's two link rules, both D95's.
 *
 * A name becomes a link only when every row under it resolved to one and the same
 * canonical id. Two people can share a name on a volume of 716 issues — a "Jim Lee"
 * pencilling one issue and an assistant on another — and a link that guessed between
 * them would open the wrong page; a name that maps to no id, or to more than one,
 * stays text.
 */
function uniqueIds(rows: { name: string; id: number | null | undefined }[]): Map<string, number> {
  const seen = new Map<string, Set<number | null>>();
  for (const row of rows) {
    const ids = seen.get(row.name) ?? new Set<number | null>();
    ids.add(row.id ?? null);
    seen.set(row.name, ids);
  }
  const resolved = new Map<string, number>();
  for (const [name, ids] of seen) {
    const only = [...ids];
    if (only.length === 1 && only[0] !== null) resolved.set(name, only[0] as number);
  }
  return resolved;
}

/** The volume's characters, with a page only where the name is unambiguous. */
export function characterIds(chars: VolumePageCharacter[]): Map<string, number> {
  return uniqueIds(
    chars.map((character) => ({ name: character.name, id: character.character_id })),
  );
}

/** The volume's creators, with a page only where the name is unambiguous. */
export function creatorIds(creators: VolumePageCreator[]): Map<string, number> {
  return uniqueIds(
    creators.map((creator) => ({
      name: creator.name,
      id: creator.canonical_creator_id ?? null,
    })),
  );
}

/**
 * The page's credit lines, grouped for `CreditsBlock`.
 *
 * The server already decided each person's group; this only orders the groups and
 * sorts each one by how much of the volume the person worked on, so the writer of
 * thirteen issues comes before the one who wrote a single issue.
 */
export function creditGroups(creators: VolumePageCreator[]): CreditGroup[] {
  const ids = creatorIds(creators);
  return CREDIT_GROUPS.map((role) => ({
    role,
    people: creators
      .filter((creator) => creator.group === role)
      .sort(
        (a, b) => b.issue_count - a.issue_count || a.name.localeCompare(b.name),
      )
      .map((creator) => {
        // D114: `canonicalId` is present only when this name has one page, so the
        // block prints a link for the people the index knows and text for the rest.
        const canonicalId = ids.get(creator.name);
        return canonicalId === undefined
          ? { name: creator.name, roles: creator.roles, issueCount: creator.issue_count }
          : {
              name: creator.name,
              roles: creator.roles,
              issueCount: creator.issue_count,
              canonicalId,
            };
      }),
  })).filter((group) => group.people.length > 0);
}

/** The first `cap` of a list, and whether anyone is hidden. */
export function capped<T>(items: T[], cap = CHIP_CAP): { shown: T[]; hidden: number } {
  return { shown: items.slice(0, cap), hidden: Math.max(0, items.length - cap) };
}

/** "Show all 427" / "Show fewer": pattern 8's affordance, and its wording. */
export function showAllLabel(total: number, expanded: boolean): string | null {
  if (total <= CHIP_CAP && !expanded) return null;
  return expanded ? "Show fewer" : `Show all ${thousands(total)}`;
}

/** The uppercase label above a character chip's hover text. */
export function characterTitle(character: VolumePageCharacter): string {
  const read = character.read_count > 0 ? ` · ${thousands(character.read_count)} read` : "";
  return `${pluralise(character.issue_count, "issue")} of this volume${read}`;
}

/** An edition's mono subtitle: its year, or its number when the year is unknown. */
export function editionSubtitle(edition: VolumePageEdition): string {
  if (edition.year !== null) return String(edition.year);
  // D189: an unnumbered edition prints `#1` like every other number on the page.
  if (edition.number) return `#${displayNumber(edition.number)}`;
  return edition.is_collection ? "Collection" : "Edition";
}

/**
 * D36: the run a book reprints, as its card prints it — `#1–#52` for a full run,
 * `#7` for a one-issue reprint, and nothing at all when neither end is known.
 *
 * Both ends are the server's, sorted by the same numeric-aware order the issue
 * list below uses (so `#2` precedes `#10`), which is why this is a pair of
 * strings and not arithmetic.
 */
export function editionRange(edition: VolumePageEdition): string {
  const first = edition.first_number;
  if (!first) return "";
  const last = edition.last_number;
  // D189: display only, through the shared number helper — `[nn]` reads `#1`.
  if (!last || last === first) return `#${displayNumber(first)}`;
  return `#${displayNumber(first)}–#${displayNumber(last)}`;
}

/** "79 of these issues" on an edition card's scrim. */
export function editionFooter(edition: VolumePageEdition): string {
  return `${thousands(edition.issue_count)} of these issues`;
}

/** "2,818 editions collect some of these issues" — the one line under the row. */
export function collectedLine(total: number): string {
  return `${pluralise(total, "edition")} collect some of these issues`;
}

/** Table mode: page 1 of 15 for a volume of 716 issues. */
export function tablePageCount(issues: number): number {
  return Math.max(1, Math.ceil(issues / TABLE_PAGE_SIZE));
}

export function tablePage(issues: VolumePageIssue[], page: number): VolumePageIssue[] {
  const start = (Math.max(1, page) - 1) * TABLE_PAGE_SIZE;
  return issues.slice(start, start + TABLE_PAGE_SIZE);
}

/**
 * The overflow menu's hide item. Removing a volume from the Library is a stored
 * flag, not a delete, so a hidden volume offers the way back.
 */
export function hideLabel(hidden: boolean): string {
  return hidden ? "Restore to library" : "Remove from library";
}

/**
 * D218: the menu's ignore item, which is the volume-level flag rather than the
 * Library's. `hidden` is the label's own state, so "stop ignoring" always appears
 * once it is set — a wrong pull is dismissed and put back from the same place.
 */
export function ignoreLabel(hidden: boolean): string {
  return hidden ? "Stop ignoring this volume" : "Ignore this volume";
}

/** Numeric issues sort as numbers; "#0", "23.1" and "616a" keep their place. */
export function orderedNumbers(issues: VolumePageIssue[]): VolumePageIssue[] {
  return [...issues].sort((a, b) => {
    const left = numeric(a.number);
    const right = numeric(b.number);
    if (left !== null && right !== null) return left - right;
    if (left !== null) return -1;
    if (right !== null) return 1;
    return a.number.localeCompare(b.number);
  });
}

/**
 * D118: the run a volume page lists, and the three numbers the two fetch controls
 * argue from.
 *
 * The page lists the whole run — every canonical issue of the series, plus any fetched
 * issue with no canonical row — so a row can be one of three things:
 *
 * - `read`/`shelf`, which come from the canonical row;
 * - `page_stored`, its own ComicVine page is on file;
 * - `fetchable`, `cv.issue` holds it, so the deep fetch can ask for that page.
 *
 * A row can be listed and not fetchable — the dump knows the issue and ComicVine was
 * never asked for the volume's issue list — which is why the picker lists it and
 * refuses to tick it. `plan` is the only number a pass can act on: listed, minus what
 * is already stored, minus what cannot be asked for.
 */
export type RunRow = {
  cv_issue_id: number | null;
  canonical_issue_id: number | null;
  page_stored?: boolean;
  fetchable?: boolean;
};

/** The key a row is drawn and looked up by: the canonical row first (D118). */
export function issueKey(issue: RunRow): string {
  if (issue.canonical_issue_id != null) return `c${issue.canonical_issue_id}`;
  return `v${issue.cv_issue_id ?? 0}`;
}

export type RunTotals = {
  /** The run's length: what the header counts and the list draws. */
  run: number;
  /** Issues whose own page is stored. */
  onFile: number;
  /** Issues the deep fetch can ask for and has not: the pass's whole job. */
  plan: number;
};

export function runTotals(issues: RunRow[]): RunTotals {
  let onFile = 0;
  let plan = 0;
  for (const issue of issues) {
    if (issue.page_stored) onFile += 1;
    else if (issue.fetchable) plan += 1;
  }
  return { run: issues.length, onFile, plan };
}

/** The rows a pass may ask for: fetchable, and not already on file. */
export function fetchQueue<T extends RunRow>(issues: T[]): (T & { cv_issue_id: number })[] {
  return issues.filter(
    (issue): issue is T & { cv_issue_id: number } =>
      Boolean(issue.fetchable) && !issue.page_stored && issue.cv_issue_id != null,
  );
}

/**
 * What the menu's Deep fetch item says before it is clicked.
 *
 * Two states, both true to the list: with a job to do it states the pages on file out
 * of the run the page is drawing — the same denominator the header uses — and with
 * nothing fetchable left it says so, which is a different sentence from "all issues
 * fetched": a volume can list 227 issues, hold 4 pages, and have none left to ask for.
 */
export function deepFetchHint(totals: RunTotals): string {
  if (totals.plan === 0) return "no fetchable issue left";
  return `${thousands(totals.onFile)} of ${thousands(totals.run)} issues on file`;
}

/**
 * D88: the issues a "from #" / "to #" pair chooses.
 *
 * Both ends are the volume's own numbers, and those are text — `0`, `23.1`, `616a`,
 * and one marker numbered `1000000` in a run that ends at 713. So the ends are read
 * as decimals where they are decimals, and the band is closed: `#1` to `#3` is three
 * issues, not two. `numeric` above is the *ordering* rule and refuses `0` and `23.1`
 * on purpose; a band is a different question, which is why this reads its own. An
 * end that is neither (`616a`) matches only that exact number, because "between 616a
 * and 700" has no meaning this file could invent; a blank or unreadable end selects
 * nothing rather than everything, so a half-typed range cannot queue a volume.
 */
function decimal(value: string): number | null {
  return /^\d+(\.\d+)?$/.test(value) ? Number(value) : null;
}

export function rangePicked(
  issues: { cv_issue_id: number; number: string }[],
  from: string,
  to: string,
): number[] {
  const literal = [from.trim().replace(/^#/, ""), to.trim().replace(/^#/, "")];
  const low = decimal(literal[0]);
  const high = decimal(literal[1]);
  if (low === null || high === null) {
    if (!literal[0] || !literal[1]) return [];
    return issues
      .filter((issue) => issue.number === literal[0] || issue.number === literal[1])
      .map((issue) => issue.cv_issue_id);
  }
  const [start, end] = low <= high ? [low, high] : [high, low];
  return issues
    .filter((issue) => {
      const value = decimal(issue.number);
      return value !== null && value >= start && value <= end;
    })
    .map((issue) => issue.cv_issue_id);
}
