import { describe, expect, it } from "vitest";

import type { GalleryVolume } from "../api";
import {
  PAGE_SIZE,
  TABS,
  cardFooter,
  deepFetchMessage,
  filterVolumes,
  inTab,
  newOnComicVine,
  nextReleasePill,
  normalize,
  orderForTab,
  orderVolumes,
  pageCount,
  pageSlice,
  queueFetchMessage,
  refreshMessage,
  splitQuery,
  statsLine,
  tabCounts,
  type Tab,
  volumeYear,
} from "./library";

function volume(over: Partial<GalleryVolume> & { name: string }): GalleryVolume {
  return {
    canonical_series_id: 1,
    cv_volume_id: 1000,
    start_year: 2000,
    cover_url: null,
    tint: null,
    issue_count: 10,
    read_count: 0,
    reading: false,
    in_reading: false,
    to_read: false,
    favourite: false,
    finished: false,
    caught_up: false,
    partial: false,
    ongoing: false,
    tags: [],
    last_read: null,
    next_release: { date: null, source: "none" },
    ...over,
  };
}

const shelf: GalleryVolume[] = [
  volume({
    name: "52",
    canonical_series_id: 20,
    issue_count: 52,
    read_count: 52,
    finished: true,
  }),
  volume({
    name: "Batman",
    canonical_series_id: 1,
    start_year: 1940,
    issue_count: 716,
    read_count: 37,
    partial: true,
    favourite: true,
    tags: ["main_run"],
  }),
  volume({
    name: "Batman",
    canonical_series_id: 43,
    start_year: 2016,
    issue_count: 57,
    read_count: 57,
    caught_up: true,
    ongoing: true,
    reading: true,
    tags: ["main_run", "rebirth"],
  }),
  volume({
    name: "Catwoman",
    canonical_series_id: 109,
    issue_count: 0,
    read_count: 0,
    // D20: To read is the Reading flag with nothing read, so the flag is on.
    reading: true,
    to_read: true,
  }),
  volume({
    name: "Detective Comics",
    canonical_series_id: 55,
    issue_count: 182,
    read_count: 10,
    // D20: the flag with something read and something left is the Reading pile.
    reading: true,
    in_reading: true,
  }),
];

describe("Library's tabs", () => {
  it("puts a volume in every tab whose flag it carries, and all of them in All", () => {
    const batmanRebirth = shelf[2]!;
    expect(TABS).toHaveLength(8);
    expect(inTab(batmanRebirth, "all")).toBe(true);
    // D20: read to the end, so Caught up — the flag on it does not put it in Reading.
    expect(inTab(batmanRebirth, "reading")).toBe(false);
    expect(inTab(batmanRebirth, "caught_up")).toBe(true);
    expect(inTab(batmanRebirth, "favourites")).toBe(false);
    expect(inTab(batmanRebirth, "partial")).toBe(false);
    // The Reading pile is the flag with progress.
    expect(inTab(shelf[4]!, "reading")).toBe(true);
    expect(inTab(shelf[4]!, "to_read")).toBe(false);
    // A stored mark and a derived state are different facts, and a volume can
    // hold both.
    const batman1940 = shelf[1]!;
    expect(inTab(batman1940, "favourites")).toBe(true);
    expect(inTab(batman1940, "reading")).toBe(false);
    expect(inTab(batman1940, "partial")).toBe(true);
  });

  it("counts each tab, under the current tag and search", () => {
    const counts = tabCounts(shelf, null, "");
    expect(counts.all).toBe(5);
    expect(counts.favourites).toBe(1);
    expect(counts.reading).toBe(1);
    expect(counts.to_read).toBe(1);
    expect(counts.caught_up).toBe(1);
    expect(counts.partial).toBe(1);
    expect(counts.finished).toBe(1);
    // Lists is not a volume tab: its count is the lists, not a slice of the shelf.
    expect(counts.lists).toBe(0);

    expect(tabCounts(shelf, "main_run", "").all).toBe(2);
    expect(tabCounts(shelf, null, "bat").all).toBe(2);
    expect(tabCounts(shelf, "rebirth", "catwoman").all).toBe(0);
  });

  it("filters by tab, tag and search together, and Lists shows no volumes", () => {
    const names = filterVolumes(shelf, { tab: "all", tag: null, query: "" }).map(
      (item) => item.canonical_series_id,
    );
    expect(names).toEqual([20, 1, 43, 109, 55]);
    expect(
      filterVolumes(shelf, { tab: "all", tag: "main_run", query: "" }).map(
        (item) => item.canonical_series_id,
      ),
    ).toEqual([1, 43]);
    expect(
      filterVolumes(shelf, { tab: "all", tag: null, query: " BAT " }).map(
        (item) => item.canonical_series_id,
      ),
    ).toEqual([1, 43]);
    expect(filterVolumes(shelf, { tab: "lists", tag: null, query: "" })).toEqual([]);
    expect(
      filterVolumes(shelf, { tab: "finished", tag: null, query: "" }).map(
        (item) => item.name,
      ),
    ).toEqual(["52"]);
  });
});

describe("the ComicVine marker (D123)", () => {
  it("counts what ComicVine has and we do not, and says nothing when it is zero", () => {
    expect(newOnComicVine(volume({ name: "one", new_issues: 1 }))).toBe("1 new on ComicVine");
    expect(newOnComicVine(volume({ name: "twelve", new_issues: 12 }))).toBe("12 new on ComicVine");
    // Nothing new, or no metadata at all: no marker, because a marker that says
    // "0 new" is a badge about the absence of news.
    expect(newOnComicVine(volume({ name: "none", new_issues: 0 }))).toBeNull();
    expect(newOnComicVine(volume({ name: "no metadata" }))).toBeNull();
  });

  it("never touches the status flags: a Caught-up volume can carry one", () => {
    // D123's rule, stated as a spec: the marker is CV metadata, the status is the
    // canonical rows, and a volume reads both at once until its list is pulled.
    const caughtUp = volume({ name: "Batman", caught_up: true, new_issues: 9 });
    expect(caughtUp.caught_up).toBe(true);
    expect(newOnComicVine(caughtUp)).toBe("9 new on ComicVine");
  });

  it("turns the drain's refusal into a sentence", () => {
    expect(
      queueFetchMessage({
        queued: false,
        volumes: 3,
        planned_calls: 4,
        reason: "rolling hour is full (200/200)",
      }),
    ).toBe("Queue not fetched: rolling hour is full (200/200)");
    expect(
      queueFetchMessage({ queued: true, volumes: 1, planned_calls: 1, reason: null }),
    ).toBe("Fetching 1 issue list");
    expect(queueFetchMessage({ queued: false, volumes: 0, planned_calls: 0, reason: null })).toBe(
      "Nothing is queued",
    );
  });
});

describe("Library's counts and cards", () => {
  it("adds the filter's volumes, reads and unread issues", () => {
    const all = statsLine(shelf);
    expect(all).toEqual({ volumes: 5, read: 156, unread: 851 });
    // 52 + 716 + 57 + 0 + 182 issues, 52 + 37 + 57 + 10 reads.
    expect(all.read + all.unread).toBe(1007);
    expect(statsLine(filterVolumes(shelf, { tab: "finished", tag: null, query: "" }))).toEqual({
      volumes: 1,
      read: 52,
      unread: 0,
    });
    expect(statsLine([])).toEqual({ volumes: 0, read: 0, unread: 0 });
  });

  it("writes a card's footer as read of issued", () => {
    expect(cardFooter(shelf[1]!)).toBe("37 of 716 read");
    expect(cardFooter(shelf[3]!)).toBe("0 of 0 read");
  });

  it("orders by name, then year, so three Batmans are three rows in order", () => {
    // D115: with no read mark anywhere, the wall falls back to the alphabet.
    expect(orderVolumes(shelf).map((item) => item.canonical_series_id)).toEqual([
      20, 1, 43, 109, 55,
    ]);
    expect(volumeYear(shelf[0]!)).toBe("2000");
    expect(volumeYear(volume({ name: "Unknown", start_year: null }))).toBeNull();
  });

  it("puts the last read first and the never-read volumes after them (D115)", () => {
    // Three read volumes, two of them on the same day: the date wins, the alphabet
    // breaks the tie, and the two nobody has opened sink to the bottom — "never read"
    // is not "read long ago".
    const wall = [
      volume({ name: "Zeta", canonical_series_id: 1, last_read: "2026-01-02" }),
      volume({ name: "Unread B", canonical_series_id: 2 }),
      volume({ name: "Alpha", canonical_series_id: 3, last_read: "2026-03-01" }),
      volume({ name: "Beta", canonical_series_id: 4, last_read: "2026-01-02" }),
      volume({ name: "Unread A", canonical_series_id: 5 }),
      volume({ name: "Oldest", canonical_series_id: 6, last_read: "2025-12-31" }),
    ];
    expect(orderVolumes(wall).map((item) => item.name)).toEqual([
      "Alpha",
      "Beta",
      "Zeta",
      "Oldest",
      "Unread A",
      "Unread B",
    ]);
  });
});

describe("Library's pages", () => {
  it("splits 110 volumes into five pages, the last one short", () => {
    const volumes = Array.from({ length: 110 }, (_, index) =>
      volume({ name: `V${index}`, canonical_series_id: index + 1 }),
    );
    expect(PAGE_SIZE).toBe(24);
    expect(pageCount(110)).toBe(5);
    expect(pageSlice(volumes, 1)).toHaveLength(24);
    expect(pageSlice(volumes, 5)).toHaveLength(14);
    // Every volume appears exactly once across the pages.
    const seen = [1, 2, 3, 4, 5].flatMap((page) =>
      pageSlice(volumes, page).map((item) => item.canonical_series_id),
    );
    expect(new Set(seen).size).toBe(110);
    expect(seen).toHaveLength(110);
  });

  it("clamps a page that no longer exists, and gives one page for nothing", () => {
    const volumes = [volume({ name: "only" })];
    expect(pageCount(0)).toBe(1);
    expect(pageSlice(volumes, 9)).toHaveLength(1);
    expect(pageSlice(volumes, 0)).toHaveLength(1);
    expect(pageSlice([], 3)).toEqual([]);
  });
});

describe("D229: the next release on a caught-up card", () => {
  const dated = (date: string | null, source: "none" | "estimate" | "override") =>
    volume({ name: "Superman", caught_up: true, next_release: { date, source } });

  it("says the day and the short month, in the card's own words", () => {
    expect(nextReleasePill(dated("2026-12-23", "estimate"))).toBe("next 23 Dec");
    // Short English month, no leading zero, and the ends of the year read as well.
    expect(nextReleasePill(dated("2027-01-06", "override"))).toBe("next 6 Jan");
    expect(nextReleasePill(dated("2027-09-09", "estimate"))).toBe("next 9 Sep");
  });

  it("is silent when the volume is not caught up, or nothing dates the run", () => {
    // The pill is a fact about a volume the shelf has finished and the series has
    // not: a volume still being read is not waiting for anything.
    expect(nextReleasePill({ ...dated("2026-12-23", "estimate"), caught_up: false })).toBeNull();
    // `source: none` is what an undated run answers — no override, no dated issue.
    expect(nextReleasePill(dated(null, "none"))).toBeNull();
    // Neither a finished run nor an unknown one carries the pill.
    expect(
      nextReleasePill({
        ...dated("2026-12-23", "estimate"),
        caught_up: false,
        finished: true,
        ongoing: false,
      }),
    ).toBeNull();
  });

  it("reads a caught_up flag and a date, and nothing else", () => {
    // D123: the card's flag is the server's, so a date in the payload cannot make a
    // volume caught up here — it only decides whether the pill is drawn.
    const notCaughtUp = volume({
      name: "Batman",
      caught_up: false,
      read_count: 3,
      issue_count: 716,
      next_release: { date: "2026-12-23", source: "override" },
    });
    expect(notCaughtUp.caught_up).toBe(false);
    expect(nextReleasePill(notCaughtUp)).toBeNull();
  });
});

describe("the Refresh ongoing message (D11, re-worded by D123)", () => {
  it("states the volumes, the calls and the issue lists that differ", () => {
    expect(
      refreshMessage({
        queued: true,
        planned_calls: 1,
        volumes: 12,
        queued_volumes: 3,
        reason: null,
      }),
    ).toBe("Checked 12 volumes in 1 call · 3 issue lists differ on ComicVine");
    // Every count is pluralised, so a plan of one says so.
    expect(
      refreshMessage({
        queued: true,
        planned_calls: 2,
        volumes: 1,
        queued_volumes: 1,
        reason: null,
      }),
    ).toBe("Checked 1 volume in 2 calls · 1 issue list differs on ComicVine");
    expect(
      refreshMessage({
        queued: true,
        planned_calls: 1,
        volumes: 12,
        queued_volumes: 0,
        reason: null,
      }),
    ).toBe("Checked 12 volumes in 1 call · 0 issue lists differ on ComicVine");
  });

  it("says a list differs, never that it changed (D123)", () => {
    // The refresh reads ComicVine's counts and fetches nothing, so the only true
    // claim about a queued list is that it differs. "changed" was a claim about work
    // that had not happened — the owner read it, saw no badge move, and reported it.
    const message = refreshMessage({
      queued: true,
      planned_calls: 1,
      volumes: 12,
      queued_volumes: 3,
      reason: null,
    });
    expect(message).toContain("differ");
    expect(message).not.toContain("changed");
  });

  it("turns a refusal into a sentence, not an error", () => {
    expect(
      refreshMessage({
        queued: false,
        planned_calls: 1,
        volumes: 12,
        queued_volumes: 0,
        reason: "rolling hour is full (200/200)",
      }),
    ).toBe("Refresh refused: rolling hour is full (200/200)");
    expect(
      refreshMessage({
        queued: false,
        planned_calls: 0,
        volumes: 0,
        queued_volumes: 0,
        reason: "no ongoing volumes",
      }),
    ).toBe("Refresh refused: no ongoing volumes");
    expect(
      refreshMessage({
        queued: false,
        planned_calls: 0,
        volumes: 0,
        queued_volumes: 0,
        reason: null,
      }),
    ).toBe("Nothing to refresh");
  });
});

describe("the Deep fetch reads message (D25)", () => {
  it("says how much of the queue this click took, and how much is left", () => {
    expect(
      deepFetchMessage({ queued: true, planned_calls: 30, fetched: 25, reason: null }),
    ).toBe("Fetched 25 read issues · 5 read issues still queued");
    // A single read is a single read: every count goes through the shared helper.
    expect(
      deepFetchMessage({ queued: true, planned_calls: 1, fetched: 1, reason: null }),
    ).toBe("Fetched 1 read issue");
    // The last pass leaves nothing behind, so no second clause.
    expect(
      deepFetchMessage({ queued: true, planned_calls: 4, fetched: 4, reason: null }),
    ).toBe("Fetched 4 read issues");
  });

  it("calls the empty queue finished, not refused", () => {
    expect(
      deepFetchMessage({ queued: false, planned_calls: 0, fetched: 0, reason: null }),
    ).toBe("Every read issue has its own page");
  });

  it("turns a refusal into a sentence, not an error", () => {
    expect(
      deepFetchMessage({
        queued: false,
        planned_calls: 40,
        fetched: 0,
        reason: "rolling hour cannot hold this pass (190/200 used, 25 needed)",
      }),
    ).toBe(
      "Deep fetch refused: rolling hour cannot hold this pass (190/200 used, 25 needed)",
    );
    expect(
      deepFetchMessage({ queued: false, planned_calls: 7, fetched: 0, reason: null }),
    ).toBe("Nothing to fetch");
  });
});

/**
 * D228: the Library's box gets Discover's two behaviours.
 *
 * The gallery arrives in the wall's order (last read first, D115), so a search must
 * not throw it away: `Nightwing` lists the volumes *named* Nightwing first, then the
 * ones whose name starts with it, then the ones that merely mention it — and inside
 * each of the three tiers the incoming order holds. A year typed after the name
 * narrows to that year, parsed the way D227's `split_query` parses it.
 */
const nightwings: GalleryVolume[] = [
  // The server's order, deliberately not the answer's: a contains-match first, the
  // exact name third, the same exact name again thirteen years later, and one
  // prefix-match with no start year at all.
  volume({
    name: "Batman/Nightwing: Bloodborne",
    canonical_series_id: 1,
    start_year: 2018,
  }),
  volume({
    name: "Nightwing: A Darker Shade of Justice",
    canonical_series_id: 2,
    start_year: 2000,
  }),
  volume({ name: "Nightwing", canonical_series_id: 3, start_year: 1996, favourite: true }),
  volume({ name: "Nightwing", canonical_series_id: 4, start_year: 2011, favourite: true }),
  volume({
    name: "Nightwing: Year One",
    canonical_series_id: 5,
    start_year: 2011,
    caught_up: true,
  }),
  volume({ name: "Grayson", canonical_series_id: 6, start_year: 2014 }),
  volume({ name: "Nightwing: The New Order", canonical_series_id: 7, start_year: null }),
  // A name that carries a year the volume did not start in: under the old plain
  // `includes` the box `2011` found this row, and it never should have.
  volume({ name: "Batman 2011 Special", canonical_series_id: 8, start_year: null }),
];

function shelfIds(volumes: GalleryVolume[]): number[] {
  return volumes.map((item) => item.canonical_series_id);
}

describe("the Library's search box (D228)", () => {
  it("puts the volumes named exactly that first, then the prefixes, then the rest", () => {
    const shown = filterVolumes(nightwings, { tab: "all", tag: null, query: "Nightwing" });
    expect(shelfIds(shown)).toEqual([3, 4, 2, 5, 7, 1]);
    // The tiers are the claim, not just the ids: two exact names, three prefixes,
    // one name that merely contains the word, and Grayson nowhere.
    expect(shown.slice(0, 2).map((item) => item.name)).toEqual(["Nightwing", "Nightwing"]);
    expect(
      shown.slice(2).map((item) => (item.name.toLowerCase().startsWith("nightwing") ? "p" : "c")),
    ).toEqual(["p", "p", "p", "c"]);
  });

  it("keeps the gallery's own order inside each tier, and leaves an empty box alone", () => {
    // The two exact names swap the whole alphabet: the earlier row stays earlier.
    expect(shelfIds(filterVolumes(nightwings, { tab: "all", tag: null, query: "Nightwing" }))).toEqual(
      [3, 4, 2, 5, 7, 1],
    );
    // Empty, or only spaces: today's order, untouched — no sort, no filter.
    expect(filterVolumes(nightwings, { tab: "all", tag: null, query: "" })).toEqual(nightwings);
    expect(shelfIds(filterVolumes(nightwings, { tab: "all", tag: null, query: "   " }))).toEqual([
      1, 2, 3, 4, 5, 6, 7, 8,
    ]);
  });

  it("ranks and filters whatever case the reader typed", () => {
    expect(
      shelfIds(filterVolumes(nightwings, { tab: "all", tag: null, query: "nIgHtWiNg" })),
    ).toEqual([3, 4, 2, 5, 7, 1]);
    expect(
      shelfIds(filterVolumes(nightwings, { tab: "all", tag: null, query: "NIGHTWING" })),
    ).toEqual([3, 4, 2, 5, 7, 1]);
  });

  it("reads a year typed into the same box and narrows to that year", () => {
    expect(
      shelfIds(filterVolumes(nightwings, { tab: "all", tag: null, query: "Nightwing 2011" })),
    ).toEqual([4, 5]);
    // Still ranked inside the year: the exact name leads the prefix.
    expect(
      shelfIds(filterVolumes(nightwings, { tab: "all", tag: null, query: "Nightwing 1996" })),
    ).toEqual([3]);
    expect(
      filterVolumes(nightwings, { tab: "all", tag: null, query: "Nightwing 2012" }),
    ).toEqual([]);
  });

  it("narrows by a year on its own, and never matches a volume with no start year", () => {
    // The accepted edge from D227: the year is taken out, the name pattern is empty,
    // so the box is a year search — and the row whose *name* holds 2011 is not one.
    expect(shelfIds(filterVolumes(nightwings, { tab: "all", tag: null, query: "2011" }))).toEqual([
      4, 5,
    ]);
    expect(
      filterVolumes(nightwings, { tab: "all", tag: null, query: "2011" }).map((item) => item.name),
    ).not.toContain("Batman 2011 Special");
  });

  it("parses the box the way D227's split_query does", () => {
    expect(splitQuery("Nightwing 2011")).toEqual({ pattern: "Nightwing", year: 2011 });
    // The remaining words are single-spaced, so what reaches the match is what the
    // reader sees.
    expect(splitQuery("  Nightwing   2011 ")).toEqual({ pattern: "Nightwing", year: 2011 });
    expect(splitQuery("Batman, Inc. 2011")).toEqual({ pattern: "Batman, Inc.", year: 2011 });
    // Only a standalone four-digit word in 1900-2099 is a year.
    expect(splitQuery("Batman 2100")).toEqual({ pattern: "Batman 2100", year: null });
    expect(splitQuery("Batman 11")).toEqual({ pattern: "Batman 11", year: null });
    expect(splitQuery("Batman 1900")).toEqual({ pattern: "Batman", year: 1900 });
    expect(splitQuery("Batman 2099")).toEqual({ pattern: "Batman", year: 2099 });
    // A year on its own is a year with an empty name, exactly as D227 accepts.
    expect(splitQuery("2099")).toEqual({ pattern: "", year: 2099 });
    // One year per box: the second four-digit word is a word of the title.
    expect(splitQuery("2099 1899")).toEqual({ pattern: "1899", year: 2099 });
    expect(splitQuery("")).toEqual({ pattern: "", year: null });
    expect(splitQuery("   ")).toEqual({ pattern: "", year: null });
  });

  it("counts the tabs on the same set the grid shows", () => {
    const query = "Nightwing 2011";
    const counts = tabCounts(nightwings, null, query);
    for (const tab of TABS) {
      expect(counts[tab]).toBe(filterVolumes(nightwings, { tab, tag: null, query }).length);
    }
    expect(counts.all).toBe(2);
    expect(counts.favourites).toBe(1);
    expect(counts.caught_up).toBe(1);
    // And the count line counts the same rows the grid is drawing.
    expect(statsLine(filterVolumes(nightwings, { tab: "all", tag: null, query })).volumes).toBe(
      counts.all,
    );
  });
});

/**
 * D230: both boxes ignore symbols and match word by word.
 *
 * D228 compared the raw strings, so a colon, a slash or an apostrophe in the title
 * broke every query that left one out or reordered the words: "nightwing rough ju"
 * found nothing. Now the name and the box are reduced to the same words — lowercase,
 * every run of non-alphanumeric characters a space — and a volume matches when every
 * word of the box starts a word of its name. Discover applies the same rule in SQL
 * (`backend/longbox/api/discovery.py`); the two are written twice, pinned once, and
 * `tests/test_discovery.py` seeds the same names so the two sides are compared
 * against one another rather than each against itself.
 */
const wordy: GalleryVolume[] = [
  volume({ name: "Nightwing: Rough Justice", canonical_series_id: 11, start_year: 2011 }),
  volume({ name: "Batman/Superman: World's Finest", canonical_series_id: 12, start_year: 2011 }),
  volume({ name: "La Ligue androïde", canonical_series_id: 13, start_year: 1998 }),
  volume({ name: "Nightwing", canonical_series_id: 14, start_year: 1995 }),
  volume({ name: "Grayson", canonical_series_id: 15, start_year: 2014 }),
];

function wordIds(query: string): number[] {
  return shelfIds(filterVolumes(wordy, { tab: "all", tag: null, query }));
}

describe("the search boxes ignore symbols and match word by word (D230)", () => {
  it("reduces a name and a box to the same words", () => {
    // The apostrophe is elided rather than separated, so "World's" is the word
    // "worlds" — which is what lets `worlds` find it.
    expect(normalize("Batman/Superman: World's Finest")).toBe("batman superman worlds finest");
    expect(normalize("Nightwing: Rough Justice")).toBe("nightwing rough justice");
    // An accented letter is a letter, not a separator, and lowering keeps it.
    expect(normalize("La Ligue androïde")).toBe("la ligue androïde");
    expect(normalize("  Batman, Inc.  ")).toBe("batman inc");
    // A box of nothing but symbols has no words at all: the empty box, not a search.
    expect(normalize("!!!")).toBe("");
  });

  it("matches on word prefixes, whatever order the reader types them in", () => {
    // `ju` starts `justice`, so the row the owner was looking for comes back.
    expect(wordIds("nightwing rough ju")).toEqual([11]);
    // The same three words in any other order are the same search.
    expect(wordIds("ju rough nightwing")).toEqual([11]);
    expect(wordIds("rough nightwing")).toEqual([11]);
    // The apostrophe and the slash are not words to type: `worlds` is `worlds`.
    expect(wordIds("batman superman worlds")).toEqual([12]);
    expect(wordIds("batman worlds")).toEqual([12]);
    // A fragment of a word is not a word prefix, so `wing` is not `Nightwing`.
    expect(wordIds("wing")).toEqual([]);
    // An accented letter is significant: `androide` is not `androïde`.
    expect(wordIds("androïde")).toEqual([13]);
    expect(wordIds("androide")).toEqual([]);
  });

  it("ranks the exact title first on the normalized name", () => {
    // `Nightwing` leads `Nightwing: Rough Justice`: tier 0 on the normalized name,
    // the prefix at tier 1, exactly as D228 ranked the raw strings.
    expect(wordIds("nightwing")).toEqual([14, 11]);
    expect(wordIds("nIgHtWiNg")).toEqual([14, 11]);
  });

  it("reads a year out first, then the words, and keeps both", () => {
    // `2011` narrows, and `rough` is still a word of the title.
    expect(wordIds("nightwing 2011 rough")).toEqual([11]);
    // The year wins over the same words in another year: the volume has no 2011.
    expect(wordIds("nightwing 1998 rough")).toEqual([]);
    // A year on its own is a year search: no words, so nothing to match.
    expect(shelfIds(filterVolumes(wordy, { tab: "all", tag: null, query: "2011" }))).toEqual([
      11, 12,
    ]);
  });

  it("treats a symbols-only box as the empty box, and % and _ as separators", () => {
    const all = [11, 12, 13, 14, 15];
    expect(wordIds("")).toEqual(all);
    expect(wordIds("   ")).toEqual(all);
    expect(wordIds("!!!")).toEqual(all);
    // D227's LIKE wildcards are words' separators now, not syntax: `%` and `_` are
    // no more than spaces, so a box that is only one of them is an empty box and a
    // box that trails one is the word before it.
    expect(wordIds("%")).toEqual(all);
    expect(wordIds("_")).toEqual(all);
    expect(wordIds("%_ ,;")).toEqual(all);
    expect(wordIds("nightwing%")).toEqual([14, 11]);
    expect(wordIds("world_s")).toEqual([12]);
  });
});

/**
 * D231: the Caught up tab leads with the nearest next release.
 *
 * The owner's words: "can the caught up tab sort the comics by the nearest possible
 * results? the comics that gonna come out this week first." A tab of volumes that are
 * all waiting for their next issue is ordered by when that issue lands — the date D229
 * already puts on the card — and the wall's own order (D115) is what holds inside one
 * date and behind the undated cards. Every other tab is the wall, untouched: a volume
 * still being read is not waiting for anything, whatever date it carries.
 *
 * The data is the shelf's own shape, with the wall's order deliberately the inverse of
 * the answer everywhere it can be: the one card nothing dates was read most recently,
 * the earliest release was read fourth, and the volume still being read carries the
 * soonest date of all.
 */
const releases: GalleryVolume[] = [
  volume({
    name: "Dark Knights of Steel II",
    canonical_series_id: 31,
    start_year: 2026,
    issue_count: 12,
    read_count: 12,
    ongoing: true,
    caught_up: true,
    last_read: "2026-11-26",
  }),
  volume({
    name: "Superman",
    canonical_series_id: 32,
    start_year: 2023,
    issue_count: 40,
    read_count: 40,
    ongoing: true,
    caught_up: true,
    last_read: "2026-11-24",
    next_release: { date: "2026-12-23", source: "estimate" },
  }),
  volume({
    name: "Absolute Batman",
    canonical_series_id: 36,
    start_year: 2024,
    issue_count: 12,
    read_count: 3,
    in_reading: true,
    last_read: "2026-11-20",
    next_release: { date: "2026-12-09", source: "estimate" },
  }),
  volume({
    name: "Batman/Superman: World's Finest",
    canonical_series_id: 33,
    start_year: 2022,
    issue_count: 30,
    read_count: 30,
    ongoing: true,
    caught_up: true,
    last_read: "2026-11-18",
    next_release: { date: "2026-12-16", source: "estimate" },
  }),
  volume({
    name: "Batman and Robin: Year One - Dynamic Duos",
    canonical_series_id: 34,
    start_year: 2026,
    issue_count: 6,
    read_count: 6,
    ongoing: true,
    caught_up: true,
    last_read: "2026-11-11",
    next_release: { date: "2027-01-06", source: "estimate" },
  }),
  volume({
    name: "Teen Titans",
    canonical_series_id: 35,
    start_year: 2026,
    issue_count: 6,
    read_count: 6,
    ongoing: true,
    caught_up: true,
    last_read: "2026-11-11",
    next_release: { date: "2027-01-06", source: "estimate" },
  }),
  volume({
    name: "Batman",
    canonical_series_id: 39,
    start_year: 2025,
    issue_count: 20,
    read_count: 20,
    ongoing: true,
    caught_up: true,
    last_read: "2026-11-08",
    next_release: { date: "2026-12-30", source: "override" },
  }),
  volume({
    name: "Wonder Woman",
    canonical_series_id: 37,
    start_year: 2023,
    issue_count: 20,
    read_count: 2,
    in_reading: true,
    last_read: "2026-11-05",
  }),
  volume({
    name: "Nightwing",
    canonical_series_id: 38,
    start_year: 2016,
    issue_count: 30,
    read_count: 30,
    ongoing: true,
    caught_up: true,
    last_read: "2026-10-30",
  }),
];

/** One tab's cards, ordered the way the page builds that tab's list. */
function tabVolumes(tab: Tab, query = ""): GalleryVolume[] {
  return filterVolumes(orderForTab(releases, tab), { tab, tag: null, query });
}

function tabIds(tab: Tab, query = ""): number[] {
  return shelfIds(tabVolumes(tab, query));
}

describe("D231: the Caught up tab sorts by the nearest next release", () => {
  it("puts a 15 Dec card in front of a 23 Dec one, and both in front of a card nothing dates", () => {
    const trio = [
      volume({
        name: "B",
        canonical_series_id: 2,
        caught_up: true,
        last_read: "2026-11-21",
        next_release: { date: "2026-12-23", source: "estimate" },
      }),
      volume({
        name: "A",
        canonical_series_id: 1,
        caught_up: true,
        last_read: "2026-11-20",
        next_release: { date: "2026-12-15", source: "override" },
      }),
      volume({ name: "C", canonical_series_id: 3, caught_up: true, last_read: "2026-11-19" }),
    ];
    // The wall leads with B; the tab leads with A, because 15 Dec comes before 23 Dec
    // and neither comes before the card no date can be drawn for.
    expect(shelfIds(orderVolumes(trio))).toEqual([2, 1, 3]);
    expect(shelfIds(orderForTab(trio, "caught_up"))).toEqual([1, 2, 3]);
  });

  it("orders the caught-up cards by their next release, soonest first", () => {
    expect(tabIds("caught_up")).toEqual([33, 32, 39, 34, 35, 31, 38]);
    // Said as dates, so the pin reads the way the request was made: the soonest first,
    // then the two cards nothing dates.
    expect(tabVolumes("caught_up").map((item) => item.next_release.date)).toEqual([
      "2026-12-16",
      "2026-12-23",
      "2026-12-30",
      "2027-01-06",
      "2027-01-06",
      null,
      null,
    ]);
  });

  it("keeps the wall order among equal dates, and among the undated cards", () => {
    // 34 and 35 release on the same day and were read on the same day: the wall had
    // them alphabetically, and the new order does not overrule that.
    expect(tabVolumes("caught_up").slice(3, 5).map((item) => item.name)).toEqual([
      "Batman and Robin: Year One - Dynamic Duos",
      "Teen Titans",
    ]);
    // 31 before 38 is the wall's order (read 26 Nov, then 30 Oct), not the alphabet's.
    expect(tabVolumes("caught_up").slice(5).map((item) => item.name)).toEqual([
      "Dark Knights of Steel II",
      "Nightwing",
    ]);
  });

  it("leaves every other tab in the wall order, whichever date a card carries", () => {
    expect(tabIds("all")).toEqual([31, 32, 36, 33, 34, 35, 39, 37, 38]);
    // Reading: the two volumes still being read, in the wall's order — Absolute Batman
    // carries the soonest date on the shelf and does not move for it.
    expect(tabIds("reading")).toEqual([36, 37]);
    expect(tabIds("finished")).toEqual([]);
    // And the wall's caught-up order is exactly what the new one overruled: the tab is
    // the only thing that changed.
    expect(shelfIds(filterVolumes(releases, { tab: "caught_up", tag: null, query: "" }))).toEqual([
      31, 32, 33, 34, 35, 39, 38,
    ]);
  });

  it("still ranks the box's tiers on top of the next-release order", () => {
    // `batman` in the Caught up tab: three cards match, and the one *named* Batman
    // leads even though its next issue is the last of the three to land.
    expect(tabIds("caught_up", "batman")).toEqual([39, 33, 34]);
    // Inside the one tier, the next-release order is the incoming order it preserves:
    // 16 Dec still leads 6 Jan.
    expect(tabIds("caught_up", "batman").slice(1)).toEqual([33, 34]);
    // A box that narrows nothing leaves the tab's own order alone.
    expect(tabIds("caught_up", "!!!")).toEqual([33, 32, 39, 34, 35, 31, 38]);
  });

  it("counts the tabs off the same set, so the new order moves no number", () => {
    expect(tabCounts(orderForTab(releases, "caught_up"), null, "")).toEqual(
      tabCounts(releases, null, ""),
    );
    expect(tabCounts(orderForTab(releases, "caught_up"), null, "").caught_up).toBe(7);
    expect(tabCounts(orderForTab(releases, "caught_up"), "main_run", "batman")).toEqual(
      tabCounts(releases, "main_run", "batman"),
    );
  });
});
