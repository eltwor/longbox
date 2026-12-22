import { describe, expect, it } from "vitest";

import {
  clampPage,
  filterIssues,
  matchesQuery,
  readLabel,
  resultMeta,
  searchMeta,
} from "./search";

type Row = { read: boolean; series_name: string; issue_number: string };

function issue(series: string, number: string, read = false): Row {
  return { read, series_name: series, issue_number: number };
}

describe("the search page's copy", () => {
  it("says one result, not one results", () => {
    expect(searchMeta(1, "robin")).toBe("1 result for “robin”");
    expect(searchMeta(0, "robin")).toBe("0 results for “robin”");
    expect(searchMeta(12, "batman")).toBe("12 results for “batman”");
  });

  it("writes a series row's two counts", () => {
    expect(resultMeta(26, 26)).toBe("26 issues · 26 read");
    expect(resultMeta(1, 0)).toBe("1 issue · 0 read");
  });

  it("writes a creator row's read count", () => {
    expect(readLabel(64)).toBe("64 read");
    expect(readLabel(0)).toBe("0 read");
  });
});

describe("the issue filter", () => {
  it("matches a series name, whatever the case", () => {
    expect(matchesQuery(issue("Batman", "1"), "batman")).toBe(true);
    expect(matchesQuery(issue("Batman", "1"), "ROBIN")).toBe(false);
  });

  it("matches an issue number, with or without the #", () => {
    expect(matchesQuery(issue("Batman", "23"), "#23")).toBe(true);
    expect(matchesQuery(issue("Batman", "23"), "23")).toBe(true);
    // A prefix is a number being typed, so it filters as it goes.
    expect(matchesQuery(issue("Batman", "23"), "#2")).toBe(true);
    expect(matchesQuery(issue("Batman", "23"), "#3")).toBe(false);
  });

  it("treats an empty query as no query", () => {
    expect(matchesQuery(issue("Batman", "1"), "")).toBe(true);
    expect(matchesQuery(issue("Batman", "1"), "   ")).toBe(true);
  });

  it("keeps only the rows the chip asks for", () => {
    const shelf = [
      issue("Batman", "1", true),
      issue("Batman", "2", false),
      issue("Robin", "3", true),
    ];
    expect(filterIssues(shelf, "all", "")).toHaveLength(3);
    expect(filterIssues(shelf, "read", "").map((row) => row.issue_number)).toEqual([
      "1",
      "3",
    ]);
    expect(
      filterIssues(shelf, "unread", "").map((row) => row.issue_number),
    ).toEqual(["2"]);
  });

  it("applies the chip and the box together", () => {
    const shelf = [
      issue("Batman", "1", true),
      issue("Batman", "2", false),
      issue("Robin", "3", true),
    ];
    expect(
      filterIssues(shelf, "read", "batman").map((row) => row.issue_number),
    ).toEqual(["1"]);
    expect(filterIssues(shelf, "unread", "batman")).toHaveLength(1);
    expect(filterIssues(shelf, "read", "#3")).toHaveLength(1);
  });

  it("never re-sorts: the shelf's order is the page's order", () => {
    const shelf = [
      issue("Zatanna", "1"),
      issue("Absolute Batman", "9"),
      issue("Batman", "2"),
    ];
    expect(filterIssues(shelf, "all", "").map((row) => row.series_name)).toEqual([
      "Zatanna",
      "Absolute Batman",
      "Batman",
    ]);
  });
});

describe("the page number", () => {
  it("stays inside the pages that exist", () => {
    expect(clampPage(1, 92)).toBe(1);
    expect(clampPage(5, 92)).toBe(5);
    expect(clampPage(200, 92)).toBe(92);
    expect(clampPage(0, 92)).toBe(1);
    expect(clampPage(-4, 92)).toBe(1);
    expect(clampPage(2.9, 92)).toBe(2);
  });

  it("still finds a page when the filter leaves nothing", () => {
    expect(clampPage(3, 1)).toBe(1);
  });
});
