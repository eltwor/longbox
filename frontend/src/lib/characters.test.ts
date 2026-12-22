import { describe, expect, it } from "vitest";

import type { CharacterVolumeGroup } from "../api";
import {
  catalogLabel,
  characterSlug,
  comicVineUrl,
  coverageLine,
  defaultOpen,
  filterReadGroups,
  groupMeta,
  landingLine,
  openGroupFor,
  pairLine,
  pickerLabel,
  pillIssues,
  resultTitle,
  showMoreLabel,
  shownTotals,
} from "./characters";

const group = (over: Partial<CharacterVolumeGroup> = {}): CharacterVolumeGroup => ({
  series_id: 1,
  name: "Batman",
  year: 1940,
  cover_url: null,
  issue_count: 22,
  read_count: 22,
  on_shelf: true,
  issues: [],
  ...over,
});

describe("the pair header", () => {
  it("names both characters, or the one", () => {
    expect(resultTitle("Bruce Wayne", "Jason Todd")).toBe("Bruce Wayne + Jason Todd");
    expect(resultTitle("Bruce Wayne", null)).toBe("Bruce Wayne");
  });

  it("counts issues and volumes under it, both pluralised", () => {
    expect(pairLine(102, 25)).toBe("102 issues · 25 volumes");
    expect(pairLine(1, 1)).toBe("1 issue · 1 volume");
  });
});

describe("a volume row's mono line", () => {
  it("leads with the year, then what it holds and what of that is read", () => {
    expect(groupMeta(group())).toBe("1940 · 22 issues · 22 read");
    expect(groupMeta(group({ read_count: 0 }))).toBe("1940 · 22 issues");
    expect(groupMeta(group({ year: null }))).toBe("22 issues · 22 read");
  });

  it("never says '1 issues'", () => {
    expect(groupMeta(group({ issue_count: 1, read_count: 0 }))).toBe("1940 · 1 issue");
  });
});

describe("the page's one-line facts", () => {
  it("states coverage as a caveat, not a paragraph", () => {
    expect(coverageLine(1751, 4592)).toBe("1,751 of 4,592 shelf issues have a character");
  });

  it("counts characters read and characters owned", () => {
    expect(landingLine(2938, 4864)).toBe("2,938 read · 4,864 on shelf");
  });

  it("offers more characters only when there are more", () => {
    expect(showMoreLabel(2938, 24)).toBe("Show 2,914 more");
    expect(showMoreLabel(25, 24)).toBe("Show 1 more");
    expect(showMoreLabel(24, 24)).toBeNull();
  });

  it("counts the catalogue's own matches behind the picker", () => {
    expect(catalogLabel(15)).toBe("Catalog only · 15");
  });
});

describe("the grouped list", () => {
  it("opens the first row and nothing else", () => {
    expect(defaultOpen([group({ series_id: 7 }), group({ series_id: 9 })])).toBe(7);
    expect(defaultOpen([])).toBeNull();
  });

  it("turns the payload's fields into the pill list's state", () => {
    const pills = pillIssues([
      { number: "1", read: true, on_shelf: true },
      { number: "2", read: false, on_shelf: false },
    ]);
    expect(pills).toEqual([
      { number: "1", read: true, onShelf: true },
      { number: "2", read: false, onShelf: false },
    ]);
  });
});

describe("C5: the read-only issue filter", () => {
  const issues = (numbers: [string, boolean][]) =>
    numbers.map(([number, read]) => ({ number, read, on_shelf: true }));

  const shelf = (): CharacterVolumeGroup[] => [
    group({
      series_id: 1,
      name: "Batman",
      issue_count: 3,
      read_count: 2,
      issues: issues([
        ["1", true],
        ["2", true],
        ["3", false],
      ]),
    }),
    group({
      series_id: 2,
      name: "Detective Comics",
      issue_count: 2,
      read_count: 0,
      issues: issues([
        ["27", false],
        ["28", false],
      ]),
    }),
    group({
      series_id: 3,
      name: "Superman",
      issue_count: 1,
      read_count: 1,
      issues: issues([["650", true]]),
    }),
  ];

  it("passes the payload through untouched while the filter is off", () => {
    const groups = shelf();
    expect(filterReadGroups(groups, false)).toBe(groups);
    expect(filterReadGroups(groups, false)[1].issues).toHaveLength(2);
  });

  it("keeps only read pills and omits groups with none", () => {
    const filtered = filterReadGroups(shelf(), true);
    expect(filtered.map((g) => g.series_id)).toEqual([1, 3]);
    expect(filtered[0].issues.map((i) => i.number)).toEqual(["1", "2"]);
    // The counts are rewritten to the rows that remain, so the row's meta and
    // the result line cannot disagree with the pills on screen.
    expect(filtered[0].issue_count).toBe(2);
    expect(filtered[0].read_count).toBe(2);
    expect(groupMeta(filtered[0])).toBe("1940 · 2 issues · 2 read");
    expect(filtered[1].issue_count).toBe(1);
  });

  it("does not mutate the payload's groups", () => {
    const groups = shelf();
    filterReadGroups(groups, true);
    expect(groups[0].issue_count).toBe(3);
    expect(groups[0].issues).toHaveLength(3);
    expect(groups[1].issues).toHaveLength(2);
  });

  it("counts the rows on screen for the result line", () => {
    expect(shownTotals(filterReadGroups(shelf(), true))).toEqual({ issues: 3, volumes: 2 });
    expect(shownTotals(shelf())).toEqual({ issues: 6, volumes: 3 });
    expect(shownTotals([])).toEqual({ issues: 0, volumes: 0 });
  });

  it("moves the default open row when the filter omits the open one", () => {
    const groups = shelf();
    // The open row survives the filter: it stays open.
    expect(openGroupFor(filterReadGroups(groups, true), 1, true)).toBe(1);
    // The open row is omitted: the first row that remains takes the default.
    expect(openGroupFor(filterReadGroups(groups, true), 2, true)).toBe(1);
    // Nothing open stays nothing open — the reader's collapse is respected.
    expect(openGroupFor(filterReadGroups(groups, true), null, true)).toBeNull();
    // With the filter off the state passes through exactly.
    expect(openGroupFor(groups, 2, false)).toBe(2);
    expect(openGroupFor(groups, null, false)).toBeNull();
    // An empty filtered list opens nothing.
    expect(openGroupFor([], 2, true)).toBeNull();
  });
});

describe("the detail page's links", () => {
  it("links a character with the character resource type, name-slugged", () => {
    // D108: the owner's example — ComicVine's Batwoman is cv 9052, and the link
    // that opens her is `<slug>/4005-<id>/`. 4005 is the character type; 4050 is a
    // volume, which is why these links used to resolve to gibberish.
    expect(comicVineUrl(9052, "Batwoman")).toBe(
      "https://comicvine.gamespot.com/batwoman/4005-9052/",
    );
    expect(comicVineUrl(1691, "Wonder Woman")).toBe(
      "https://comicvine.gamespot.com/wonder-woman/4005-1691/",
    );
    expect(comicVineUrl(1691, "Alfred Pennyworth")).toBe(
      "https://comicvine.gamespot.com/alfred-pennyworth/4005-1691/",
    );
    // Punctuation is a dash, never a doubled or trailing one.
    expect(characterSlug("Kathy Kane (Batwoman)")).toBe("kathy-kane-batwoman");
    expect(characterSlug(" Clark  Kent. ")).toBe("clark-kent");
  });

  it("falls back to `character` when there is no name to slug", () => {
    const fallback = "https://comicvine.gamespot.com/character/4005-1691/";
    expect(comicVineUrl(1691)).toBe(fallback);
    expect(comicVineUrl(1691, null)).toBe(fallback);
    expect(comicVineUrl(1691, "  —  ")).toBe(fallback);
    expect(characterSlug("")).toBe("character");
  });

  it("disambiguates a picker row by the parenthetical, never an id", () => {
    expect(pickerLabel({ name: "Robin", disambiguation: "Dick Grayson" })).toBe(
      "Robin [Dick Grayson]",
    );
    expect(pickerLabel({ name: "Robin", disambiguation: null })).toBe("Robin");
  });
});
