/**
 * Library's pure rules, as functions (D3).
 *
 * The page is a header, eight tabs, a tag row, a count line and a grid of cards.
 * Five decisions in that are easy to get subtly wrong inside JSX — which tab a
 * volume belongs to, what a tab's count is, what the count line says for the
 * current filter, which page of a filtered list you are looking at, and what a
 * card's mono line reads — so they live here, with unit tests and no React.
 *
 * Nothing here derives a status. `in_reading`, `to_read`, `finished`, `caught_up`
 * and `partial` arrive decided by the SQL that produced the row; this module only
 * reads the flags.
 */

import type { GalleryVolume } from "../api";
import { pluralise } from "./text";

/** The eight tabs, in the order the recipe names them. */
export const TABS = [
  "all",
  "favourites",
  "reading",
  "to_read",
  "caught_up",
  "partial",
  "finished",
  "lists",
] as const;

export type Tab = (typeof TABS)[number];

export const TAB_LABELS: Record<Tab, string> = {
  all: "All",
  favourites: "Favourites",
  reading: "Reading",
  to_read: "To read",
  caught_up: "Caught up",
  partial: "Partial",
  finished: "Finished",
  lists: "Lists",
};

export type Filter = {
  tab: Tab;
  /** `null` is the tag row's "All" — no tag filter. */
  tag: string | null;
  /**
   * The "Search volumes…" box: a name, optionally with a year (`Nightwing 2011`).
   * `splitQuery` says which part is which.
   */
  query: string;
};

/** D227's year range, mirrored: nothing outside it is a year. */
const YEAR_FIRST = 1900;
const YEAR_LAST = 2099;

/** That one word as a year, or `null` when it is a word of a title. */
function asYear(word: string): number | null {
  if (!/^[0-9]{4}$/.test(word)) return null;
  const year = Number(word);
  return year >= YEAR_FIRST && year <= YEAR_LAST ? year : null;
}

/**
 * D228: one box for the name and the year, parsed exactly as D227's `split_query`
 * parses it — the same rule, written twice because this search is client-side and
 * that one is SQL.
 *
 * A word is a year only when it is nothing but four digits in range, and only the
 * first one wins: `Batman 2099` narrows and keeps `Batman` as the name, `2099` on
 * its own is a year with an empty name — every volume of that year and no name
 * filter — and in `2099 1899` the second word is part of the title. The pattern is
 * the remaining words single-spaced, so what reaches the match is what the reader
 * sees.
 *
 * D227 accepted an asymmetry here — `%` and `_` were ordinary characters in this box
 * and wildcards in Discover's. D230 supersedes that: the pattern goes through
 * `normalize`, where every non-alphanumeric character is a separator, so `%` and `_`
 * are spaces in both boxes and neither is syntax.
 */
export function splitQuery(query: string): { pattern: string; year: number | null } {
  let year: number | null = null;
  const kept: string[] = [];
  for (const word of query.split(/\s+/)) {
    if (word === "") continue;
    const found: number | null = year === null ? asYear(word) : null;
    if (found === null) kept.push(word);
    else year = found;
  }
  return { pattern: kept.join(" "), year };
}

/**
 * D230: the words a name or a box reduces to — lowercase, apostrophes elided, every
 * other run of non-alphanumeric characters a single space.
 *
 * The apostrophe is elided rather than separated, so `World's` is the word `worlds`:
 * that is what lets `worlds` find "Batman/Superman: World's Finest", and not typing
 * the punctuation is the whole point of the block. `\p{L}\p{N}` is the Unicode-aware
 * class, so an accented letter stays inside its word (`androïde` is one word, not
 * `andro` and `de`); `backend/longbox/api/discovery.py` states the same rule in SQL,
 * and the two are pinned against each other by the discovery and Library specs.
 */
export function normalize(text: string): string {
  return text
    .toLowerCase()
    .replace(/['\u2019]/g, "")
    .split(/[^\p{L}\p{N}]+/u)
    .filter((word) => word !== "")
    .join(" ");
}

/**
 * Does this volume belong to this tab? A volume can be in several at once: a
 * favourite you are reading is both, and that is the point of flags over a status
 * column. `lists` is not a volume tab at all — it shows the reading lists — so it
 * matches nothing here.
 */
export function inTab(volume: GalleryVolume, tab: Tab): boolean {
  switch (tab) {
    case "all":
      return true;
    case "favourites":
      return volume.favourite;
    case "reading":
      return volume.in_reading;
    case "to_read":
      return volume.to_read;
    case "caught_up":
      return volume.caught_up;
    case "partial":
      return volume.partial;
    case "finished":
      return volume.finished;
    case "lists":
      return false;
  }
}

/**
 * The volumes a filter shows: tab, then tag, then the search box.
 *
 * D228: the box ranks as well as filters. D230: the box matches words, not raw
 * text — a volume matches when EVERY word of the box starts a word of its name, so
 * `nightwing rough ju` finds "Nightwing: Rough Justice" and `batman superman worlds`
 * finds "Batman/Superman: World's Finest", in any order. A box with no words at all
 * — empty, symbols only, or only a year — filters nothing, exactly as the empty box
 * always has.
 *
 * The rank is on the same normalized strings: the name equal to the box leads, then
 * the names that start with it, then the rest — with the gallery's own order kept
 * inside each tier, so what the wall put first stays first. The sort is stable by
 * construction (the incoming index breaks a rank tie), because the incoming order is
 * the point.
 */
export function filterVolumes(
  volumes: GalleryVolume[],
  filter: Filter,
): GalleryVolume[] {
  const { pattern, year } = splitQuery(filter.query);
  const wanted = normalize(pattern);
  const tokens = wanted === "" ? [] : wanted.split(" ");
  const shown = volumes.filter((volume) => {
    if (filter.tab === "lists") return false;
    if (!inTab(volume, filter.tab)) return false;
    if (filter.tag !== null && !volume.tags.includes(filter.tag)) return false;
    if (year !== null && volume.start_year !== year) return false;
    if (tokens.length === 0) return true;
    const words = normalize(volume.name)
      .split(" ")
      .filter((word) => word !== "");
    return tokens.every((token) => words.some((word) => word.startsWith(token)));
  });
  if (tokens.length === 0) return shown;
  const rank = (volume: GalleryVolume): number => {
    const name = normalize(volume.name);
    if (name === wanted) return 0;
    return name.startsWith(wanted) ? 1 : 2;
  };
  return shown
    .map((volume, index) => ({ volume, index, rank: rank(volume) }))
    .sort((left, right) => left.rank - right.rank || left.index - right.index)
    .map((entry) => entry.volume);
}

/** A tab's count: what it would show with the current tag and search applied. */
export function tabCounts(
  volumes: GalleryVolume[],
  tag: string | null,
  query: string,
): Record<Tab, number> {
  const counts = {} as Record<Tab, number>;
  for (const tab of TABS) {
    counts[tab] = filterVolumes(volumes, { tab, tag, query }).length;
  }
  return counts;
}

/**
 * The mono line under the tag row: `8 volumes · 190 read · 131 unread`. The
 * unread counts the issues *not* read, so the two add up to the volume's issues
 * and never to the shelf's — the header's totals are the All tab's.
 */
export function statsLine(showing: GalleryVolume[]): {
  volumes: number;
  read: number;
  unread: number;
} {
  let read = 0;
  let issues = 0;
  for (const volume of showing) {
    read += volume.read_count;
    issues += volume.issue_count;
  }
  return { volumes: showing.length, read, unread: issues - read };
}

/** A card's mono footer: `50 of 163 read`. */
export function cardFooter(volume: GalleryVolume): string {
  return `${volume.read_count} of ${volume.issue_count} read`;
}

/**
 * The wall's order: what you read last, newest first, then the unread ones.
 *
 * D115: the owner reads by picking up where he left off, so a wall sorted A–Z made
 * him hunt for the volume he was in the middle of. Volumes with no read mark sink
 * below every read one — never read is not "read long ago" — and within a group the
 * order is alphabetical, then by year, so three "Batman" volumes read in order.
 * The server states the same order (`library.py`'s `last_read desc nulls last`);
 * this repeats it so a filter or a page slice cannot re-shuffle the wall.
 */
export function orderVolumes(volumes: GalleryVolume[]): GalleryVolume[] {
  const lastRead = (volume: GalleryVolume): string | null => volume.last_read ?? null;
  return [...volumes].sort((a, b) => {
    const left = lastRead(a);
    const right = lastRead(b);
    if (left !== right) {
      if (left === null) return 1;
      if (right === null) return -1;
      return right.localeCompare(left);
    }
    return (
      a.name.localeCompare(b.name) ||
      (a.start_year ?? 0) - (b.start_year ?? 0) ||
      a.canonical_series_id - b.canonical_series_id
    );
  });
}

/**
 * D231: the order a tab shows its volumes in — the wall's, except on Caught up.
 *
 * The owner's words: "can the caught up tab sort the comics by the nearest possible
 * results? the comics that gonna come out this week first." A caught-up volume is one
 * that has finished its run and is waiting for the next issue, so the tab's useful order
 * is when that issue lands — the date D229 already draws on the card (`next_release`:
 * the owner's override, else the estimate from the book's own dates, else nothing).
 *
 * Two rules and one fallback. Soonest first; a volume nothing dates goes after every
 * dated one, because "no date" is not "releasing in a year"; and inside a date — and
 * among the undated cards — the wall's own order holds (D115), which is the order the
 * page already hands in. Only `caught_up` is reordered: a volume still being read is not
 * waiting for anything, so a date it happens to carry moves nothing on the Reading tab.
 * The box's rank tiers (D228/D230) are applied on top of this by `filterVolumes`, so a
 * query still sorts the tab it is typed in and keeps this order inside a tier.
 */
export function orderForTab(volumes: GalleryVolume[], tab: Tab): GalleryVolume[] {
  const wall = orderVolumes(volumes);
  if (tab !== "caught_up") return wall;
  const day = (volume: GalleryVolume): string | null => {
    const date = volume.next_release?.date ?? "";
    return /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(date) ? date : null;
  };
  // The index is the wall's place, so a date tie — and every undated card — falls back to
  // it, and the sort is stable by construction rather than by the engine's promise.
  return wall
    .map((volume, index) => ({ volume, index, day: day(volume) }))
    .sort((left, right) => {
      if (left.day !== right.day) {
        if (left.day === null) return 1;
        if (right.day === null) return -1;
        // An ISO date orders as a string, which is the whole reason to store one.
        return left.day < right.day ? -1 : 1;
      }
      return left.index - right.index;
    })
    .map((entry) => entry.volume);
}

/** 24 cards a page: five pages of a 110-volume library, and a short last one. */
export const PAGE_SIZE = 24;

export function pageCount(total: number, pageSize = PAGE_SIZE): number {
  return Math.max(1, Math.ceil(total / pageSize));
}

/** The slice a page number shows, clamped so a stale page cannot empty the grid. */
export function pageSlice<T>(items: T[], page: number, pageSize = PAGE_SIZE): T[] {
  const last = pageCount(items.length, pageSize);
  const current = Math.min(Math.max(1, Math.trunc(page) || 1), last);
  const start = (current - 1) * pageSize;
  return items.slice(start, start + pageSize);
}

/**
 * What "Refresh ongoing" says when it comes back (D11, re-worded by D123).
 *
 * A refusal is the ordinary outcome when the rolling hour is full, so it gets a
 * sentence rather than an error: the reader is told what happened and can press
 * again later. The counts are the plan's own — volumes covered, calls planned, and
 * how many issue lists *differ*, which is not the same claim as "changed": the
 * refresh reads ComicVine's counts and fetches nothing, so a list can only differ
 * here. The old wording said "changed", in the past tense, about nothing that had
 * happened — which is how a reader came to expect a Caught-up volume to move.
 */
export function refreshMessage(plan: {
  queued: boolean;
  planned_calls: number;
  volumes: number;
  queued_volumes: number;
  reason: string | null;
}): string {
  if (!plan.queued) {
    return plan.reason === null || plan.reason === ""
      ? "Nothing to refresh"
      : `Refresh refused: ${plan.reason}`;
  }
  const calls = plan.planned_calls === 1 ? "1 call" : `${plan.planned_calls} calls`;
  const volumes =
    plan.volumes === 1 ? "1 volume" : `${plan.volumes} volumes`;
  const differ =
    plan.queued_volumes === 1
      ? "1 issue list differs on ComicVine"
      : `${plan.queued_volumes} issue lists differ on ComicVine`;
  return `Checked ${volumes} in ${calls} · ${differ}`;
}

/**
 * D123: what "Fetch queued issue lists" says when it refuses.
 *
 * A refusal is the ordinary outcome — no key, a full rolling hour, a pass already
 * running — and each one is a sentence, not an error. Success has its own toast
 * ("Fetching 3 issue lists"), because there the count is the answer.
 */
export function queueFetchMessage(plan: {
  queued: boolean;
  volumes: number;
  planned_calls: number;
  reason: string | null;
}): string {
  if (plan.queued) {
    return plan.volumes === 1
      ? "Fetching 1 issue list"
      : `Fetching ${plan.volumes} issue lists`;
  }
  return plan.reason === null || plan.reason === ""
    ? "Nothing is queued"
    : `Queue not fetched: ${plan.reason}`;
}

/**
 * D123: a card's "N new on ComicVine" marker, or null when there is nothing new.
 *
 * The only number on the shelf that comes from ComicVine's metadata rather than the
 * canonical rows: the refresh stores CV's count, and the difference against the
 * issues we hold is what a drain would add. Deliberately not a status — the
 * Caught-up badge stays derived from the canonical rows, so a volume reads
 * "12 new on ComicVine" *and* still says Caught up until the lists are pulled.
 */
export function newOnComicVine(volume: GalleryVolume): string | null {
  const fresh = volume.new_issues ?? 0;
  if (fresh <= 0) return null;
  return fresh === 1 ? "1 new on ComicVine" : `${fresh} new on ComicVine`;
}

/**
 * What "Deep fetch reads" says when it comes back (D25).
 *
 * Two numbers matter and they are not the same one: how many pages this click
 * stored, and how many reads are still waiting. "Every read issue has its own
 * page" is the finished state, not a refusal — it is the answer after the queue
 * drains — so it gets its own sentence rather than the refusal wording.
 */
export function deepFetchMessage(plan: {
  queued: boolean;
  planned_calls: number;
  fetched: number;
  reason: string | null;
}): string {
  if (!plan.queued) {
    if (plan.planned_calls === 0) return "Every read issue has its own page";
    return plan.reason === null || plan.reason === ""
      ? "Nothing to fetch"
      : `Deep fetch refused: ${plan.reason}`;
  }
  const remaining = Math.max(0, plan.planned_calls - plan.fetched);
  const stored = `Fetched ${pluralise(plan.fetched, "read issue")}`;
  return remaining > 0
    ? `${stored} · ${pluralise(remaining, "read issue")} still queued`
    : stored;
}

/** A card's subtitle: the year it started, or nothing when no issue says. */
export function volumeYear(volume: GalleryVolume): string | null {
  return volume.start_year === null ? null : String(volume.start_year);
}

/**
 * D229: the pill beside a caught-up card's year — `next 23 Dec` — or null when there is
 * no pill to draw.
 *
 * Two facts, both the server's: the card's `caught_up` (canonical-derived, D123, and
 * never moved by this) and the date `next_release` carries, which is the volume page's
 * own answer. A caught-up volume whose run nothing dates says nothing at all: a guess
 * printed beside a year would read as a fact.
 *
 * Day and short month only — "next" says the rest. The months are a written-out table
 * rather than `Intl`: the app's copy is English everywhere, `Intl`'s en-GB short month
 * for September is `Sept`, and a four-letter month is the one that overflows a 134px
 * card's subtitle line.
 */
const SHORT_MONTHS = [
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "Jun",
  "Jul",
  "Aug",
  "Sep",
  "Oct",
  "Nov",
  "Dec",
] as const;

export function nextReleasePill(volume: GalleryVolume): string | null {
  if (!volume.caught_up) return null;
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(volume.next_release?.date ?? "");
  if (!match) return null;
  const month = SHORT_MONTHS[Number(match[2]) - 1];
  if (month === undefined) return null;
  return `next ${Number(match[3])} ${month}`;
}
