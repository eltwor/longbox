import { describe, expect, it } from "vitest";

import type { VolumePageCreator, VolumePageHeader, VolumePageIssue } from "../api";
import {
  CHIP_CAP,
  capped,
  characterTitle,
  collectedLine,
  creditGroups,
  editionFooter,
  editionRange,
  editionSubtitle,
  deepFetchHint,
  fetchQueue,
  filterIssues,
  issueKey,
  hideLabel,
  characterIds,
  creatorIds,
  issueCounts,
  metaLine,
  ongoingToggleLabel,
  orderedNumbers,
  readLine,
  readSegments,
  runTotals,
  showsNextRelease,
  shortDate,
  showAllLabel,
  tablePage,
  tablePageCount,
  today,
} from "./volume";

const issue = (number: string, read = false, title: string | null = null): VolumePageIssue => ({
  cv_issue_id: Number(number.replace(/\D/g, "")) || 1,
  canonical_issue_id: null,
  number,
  title,
  cover_url: null,
  store_date: null,
  read,
});

const header = (over: Partial<VolumePageHeader> = {}): VolumePageHeader => ({
  cv_volume_id: 796,
  name: "Batman",
  start_year: 1940,
  cover_url: null,
  issue_total: 716,
  shelf_total: 716,
  read_total: 37,
  first_read: "2026-07-02",
  last_read: "2026-09-09",
  on_shelf: true,
  series_id: 1,
  reading: false,
  favourite: false,
  hidden: false,
  tags: [],
  tag_suggestions: [],
  ongoing: true,
  deck: null,
  prose: null,
  next_release: { date: null, source: "none" },
  ongoing_override: null,
  ...over,
});

describe("the issue filter", () => {
  const issues = [issue("1"), issue("7", true), issue("70"), issue("23.1", true, "The Owl")];

  it("keeps the state the chip names, both ways", () => {
    expect(filterIssues(issues, "all").length).toBe(4);
    expect(filterIssues(issues, "read").map((item) => item.number)).toEqual(["7", "23.1"]);
    expect(filterIssues(issues, "unread").map((item) => item.number)).toEqual(["1", "70"]);
  });

  it("counts the chips over the whole volume, not the filtered list", () => {
    expect(issueCounts(issues)).toEqual({ all: 4, unread: 2, read: 2 });
  });

  it("reads the chips in the volume's own order, not the payload's", () => {
    // D113 removed the "#…" box the search rule served; the chips are the rule now.
    expect(filterIssues(issues, "unread").map((item) => item.number)).toEqual(["1", "70"]);
    // The scroller's order: plain integers first, then every other number as sent.
    expect(orderedNumbers(issues).map((item) => item.number)).toEqual([
      "1",
      "7",
      "70",
      "23.1",
    ]);
  });
});

describe("D114: the volume page's links", () => {
  it("links a character name only when one page answers for it", () => {
    const ids = characterIds([
      { character_id: 3, name: "Batman", disambiguation: null, issue_count: 40, read_count: 1 },
      { character_id: 4, name: "Batman", disambiguation: "Terry McGinnis", issue_count: 1, read_count: 0 },
      { character_id: 5, name: "Robin", disambiguation: null, issue_count: 9, read_count: 0 },
    ]);
    // Two Batmen, two pages: a link would have to guess, so the name stays text.
    expect(ids.has("Batman")).toBe(false);
    expect(ids.get("Robin")).toBe(5);
  });

  it("links a credit only when the index names that person once", () => {
    const creators = [
      { name: "Judd Winick", group: "Writer", roles: "writer", issue_count: 10, canonical_creator_id: 42 },
      // Two rows, one person, one page: still a link.
      { name: "Jim Lee", group: "Artist", roles: "penciler", issue_count: 5, canonical_creator_id: 43 },
      { name: "Jim Lee", group: "Cover", roles: "cover", issue_count: 5, canonical_creator_id: 43 },
      // Two people, one name: text.
      { name: "Alex", group: "Other", roles: "letterer", issue_count: 1, canonical_creator_id: 44 },
      { name: "Alex", group: "Other", roles: "letterer", issue_count: 1, canonical_creator_id: 45 },
      // Nobody in the index: text.
      { name: "Unindexed", group: "Other", roles: "designer", issue_count: 1, canonical_creator_id: null },
    ];
    expect(creatorIds(creators).get("Judd Winick")).toBe(42);
    expect(creatorIds(creators).get("Jim Lee")).toBe(43);
    expect(creatorIds(creators).has("Alex")).toBe(false);
    expect(creatorIds(creators).has("Unindexed")).toBe(false);

    const groups = creditGroups(creators);
    const writer = groups.find((group) => group.role === "Writer")!;
    expect(writer.people[0].canonicalId).toBe(42);
    const other = groups.find((group) => group.role === "Other")!;
    expect(other.people.every((person) => person.canonicalId === undefined)).toBe(true);
  });
});

describe("the header's two mono lines", () => {
  it("states the run and the year", () => {
    expect(metaLine(header())).toBe("716 issues · 1940");
    expect(metaLine(header({ issue_total: 1, start_year: null }))).toBe("1 issue");
  });

  it("states the reads with their dates", () => {
    expect(readLine(header())).toBe(
      "37 of 716 issues read · first read 2 Jul 2026 · last read 9 Sept 2026",
    );
  });

  it("says only the count when nothing is read", () => {
    expect(readLine(header({ read_total: 0, first_read: null, last_read: null }))).toBe(
      "0 of 716 issues read",
    );
  });

  it("hands the line over as segments, one fact each (D113)", () => {
    expect(readSegments(header())).toEqual([
      "37 of 716 issues read",
      "first read 2 Jul 2026",
      "last read 9 Sept 2026",
    ]);
    // An unread volume has one segment: the dates are its own read events.
    expect(readSegments(header({ read_total: 0 }))).toEqual(["0 of 716 issues read"]);
  });

  it("offers the date only for a run that is still going (D113)", () => {
    expect(showsNextRelease(header({ ongoing: true }))).toBe(true);
    expect(showsNextRelease(header({ ongoing: false }))).toBe(false);
    expect(showsNextRelease(header({ ongoing: null }))).toBe(false);
  });

  it("labels the toggle by the outcome, not the state (D113)", () => {
    expect(ongoingToggleLabel(header({ ongoing: true }))).toBe("Mark as finished");
    expect(ongoingToggleLabel(header({ ongoing: false }))).toBe("Mark as ongoing");
    expect(ongoingToggleLabel(header({ ongoing: null }))).toBe("Mark as ongoing");
  });

  it("formats a stored date as a reader says it", () => {
    expect(shortDate("2026-07-02")).toBe("2 Jul 2026");
    expect(shortDate(null)).toBe("");
    expect(shortDate("not-a-date")).toBe("not-a-date");
  });

  it("defaults the mark-all date to today", () => {
    expect(today(new Date("2026-11-25T23:30:00Z"))).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  });
});

describe("credits", () => {
  const creator = (name: string, group: string, issue_count: number): VolumePageCreator => ({
    name,
    group,
    roles: group.toLowerCase(),
    issue_count,
  });

  it("orders the four groups Writer, Artist, Cover, Other and drops the empty ones", () => {
    const groups = creditGroups([
      creator("Ann Artist", "Artist", 4),
      creator("Wes Writer", "Writer", 9),
      creator("Cal Cover", "Cover", 2),
    ]);
    expect(groups.map((group) => group.role)).toEqual(["Writer", "Artist", "Cover"]);
    expect(groups[0].people.map((person) => person.name)).toEqual(["Wes Writer"]);
  });

  it("puts the busiest person first inside a group", () => {
    const [writers] = creditGroups([
      creator("Quiet Writer", "Writer", 1),
      creator("Busy Writer", "Writer", 13),
    ]);
    expect(writers.people.map((person) => person.name)).toEqual([
      "Busy Writer",
      "Quiet Writer",
    ]);
  });
});

describe("pattern 8's cap", () => {
  it("shows twelve and counts the rest", () => {
    const { shown, hidden } = capped(Array.from({ length: 427 }, (_, index) => index));
    expect(shown).toHaveLength(CHIP_CAP);
    expect(hidden).toBe(415);
  });

  it("has no button for a list inside the cap", () => {
    expect(showAllLabel(12, false)).toBeNull();
    expect(showAllLabel(427, false)).toBe("Show all 427");
    expect(showAllLabel(427, true)).toBe("Show fewer");
  });

  it("counts a character's issues in this volume", () => {
    expect(
      characterTitle({
        character_id: 1,
        name: "Kathy Kane",
        disambiguation: null,
        issue_count: 146,
        read_count: 18,
      }),
    ).toBe("146 issues of this volume · 18 read");
  });
});

describe("collected in", () => {
  const edition = {
    edition_id: 1,
    name: "Batman: Cover to Cover",
    number: "[nn]",
    year: 2005,
    is_collection: true,
    owned: false,
    issue_count: 79,
    kind_label: "Trade",
    first_number: "1",
    last_number: "52",
    cover_url: null,
  };

  it("states an edition's year and how much of this volume it holds", () => {
    expect(editionSubtitle(edition)).toBe("2005");
    expect(editionFooter(edition)).toBe("79 of these issues");
    // D189: the fixture's number is GCD's `[nn]`, which prints as `#1`.
    expect(editionSubtitle({ ...edition, year: null })).toBe("#1");
  });

  // D36: the run the card prints, from the two ends the server sorted.
  it("prints the run a book reprints, and says nothing when it cannot", () => {
    expect(editionRange(edition)).toBe("#1–#52");
    expect(editionRange({ ...edition, last_number: "1" })).toBe("#1");
    expect(editionRange({ ...edition, last_number: null })).toBe("#1");
    expect(editionRange({ ...edition, first_number: null })).toBe("");
    // D189: display only — the ends print through the shared number helper.
    expect(editionRange({ ...edition, first_number: "[nn]", last_number: "[nn]" })).toBe(
      "#1",
    );
  });

  it("pluralises the line under the row", () => {
    expect(collectedLine(2818)).toBe("2,818 editions collect some of these issues");
    expect(collectedLine(1)).toBe("1 edition collect some of these issues");
  });
});

describe("table mode", () => {
  const issues = Array.from({ length: 716 }, (_, index) => issue(String(index + 1)));

  it("pages fifty at a time", () => {
    expect(tablePageCount(716)).toBe(15);
    expect(tablePage(issues, 1)).toHaveLength(50);
    expect(tablePage(issues, 15)).toHaveLength(16);
    expect(tablePage(issues, 2)[0].number).toBe("51");
  });

  it("keeps 23.1 next to its siblings, never parsed as a number", () => {
    const numbers = orderedNumbers([issue("10"), issue("23.1"), issue("9")]).map(
      (item) => item.number,
    );
    expect(numbers).toEqual(["9", "10", "23.1"]);
  });
});

describe("removing a volume from the library", () => {
  it("offers the way back once the volume is hidden", () => {
    expect(hideLabel(false)).toBe("Remove from library");
    expect(hideLabel(true)).toBe("Restore to library");
  });
});

describe("D118: the run, not the fetched pages", () => {
  // The owner's case in miniature: three issues the dump knows, one cv-only row, one
  // page on file, one fetched issue with no page, and one ComicVine row with no
  // canonical row yet. Every row is listed; only two can be fetched.
  const row = (
    canonical: number | null,
    cv: number | null,
    over: { page_stored?: boolean; fetchable?: boolean } = {},
  ): VolumePageIssue => ({
    cv_issue_id: cv,
    canonical_issue_id: canonical,
    number: String(canonical ?? cv),
    title: null,
    cover_url: null,
    store_date: null,
    read: false,
    ...over,
  });

  const run: VolumePageIssue[] = [
    row(1, 101),
    row(2, 102),
    row(3, 103),
    row(4, 104),
    row(5, 105, { page_stored: true, fetchable: true }),
    row(6, 106, { fetchable: true }),
    row(null, 107, { fetchable: true }),
  ];

  it("keys a row on its canonical id first, and on the ComicVine id after", () => {
    expect(issueKey(row(42, 7))).toBe("c42");
    // A row with no canonical id is a fetched issue the crosswalk has not reached.
    expect(issueKey(row(null, 7))).toBe("v7");
  });

  it("counts the run, the pages on file, and the only rows a pass can act on", () => {
    // Seven listed, one of them already on file, and three the deep fetch can ask
    // for — one of those is the fetched-but-pageless issue's canonical row, which is
    // why `plan` is not `fetchable - onFile` written by hand.
    expect(runTotals(run)).toEqual({ run: 7, onFile: 1, plan: 2 });
    expect(fetchQueue(run).map((issue) => issue.cv_issue_id)).toEqual([106, 107]);
  });

  it("says what a deep fetch would do, in the header's own denominator", () => {
    expect(deepFetchHint(runTotals(run))).toBe("1 of 7 issues on file");
    // Nothing fetchable left is not the same sentence as "every issue fetched": the
    // run can be nine tenths unlisted on ComicVine and still have no page to ask for.
    expect(deepFetchHint({ run: 227, onFile: 4, plan: 0 })).toBe(
      "no fetchable issue left",
    );
  });
});
