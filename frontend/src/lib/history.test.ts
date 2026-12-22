import { describe, expect, it } from "vitest";

import type { HistoryGroup, HistoryIssue } from "../api";
import {
  defaultMonth,
  groupHref,
  groupKey,
  groupKindLabel,
  monthParam,
  monthTitle,
  orderGroups,
  parseMonths,
  readViaMessage,
  runSummary,
  seriesBlocks,
  monthDays,
  toggleMonth,
} from "./history";

function issue(number: string, series = "52"): HistoryIssue {
  return {
    canonical_issue_id: Number(number) || 1,
    series_name: series,
    issue_number: number,
    read_at: "2026-11-06",
  };
}

function group(overrides: Partial<HistoryGroup>): HistoryGroup {
  return {
    kind: "volume",
    id: 1,
    label: "52",
    issue_count: 1,
    custom: false,
    issues: [],
    ...overrides,
  };
}

describe("monthTitle", () => {
  it("names the month the way a person does", () => {
    expect(monthTitle("2026-11")).toBe("November 2026");
    expect(monthTitle("2026-01")).toBe("January 2026");
    expect(monthTitle("2025-12")).toBe("December 2025");
  });

  it("never prints the ISO month, and survives junk", () => {
    expect(monthTitle("2026-11")).not.toContain("-");
    expect(monthTitle("not-a-month")).toBe("not-a-month");
  });
});

describe("defaultMonth", () => {
  it("opens the newest month and nothing else", () => {
    const months = [{ month: "2026-11" }, { month: "2026-10" }];
    expect(defaultMonth(months)).toBe("2026-11");
    expect(defaultMonth([])).toBeNull();
  });
});

describe("monthDays (D0c's day strip)", () => {
  it("gives one cell per day of the month, counting that day's reads", () => {
    const days = monthDays({
      month: "2026-11",
      issue_count: 3,
      group_count: 1,
      groups: [
        group({
          issues: [
            { ...issue("1"), read_at: "2026-11-04" },
            { ...issue("2"), read_at: "2026-11-04" },
            { ...issue("3"), read_at: "2026-11-19" },
          ],
        }),
      ],
    });
    expect(days).toHaveLength(30);
    expect(days[3]).toBe(2);
    expect(days[18]).toBe(1);
    expect(days.filter((count) => count > 0)).toHaveLength(2);
  });

  it("counts February short and drops a date outside the month", () => {
    const days = monthDays({
      month: "2025-02",
      issue_count: 2,
      group_count: 1,
      groups: [
        group({
          issues: [
            { ...issue("1"), read_at: "2025-02-28" },
            { ...issue("2"), read_at: "2025-03-02" },
          ],
        }),
      ],
    });
    expect(days).toHaveLength(28);
    expect(days[27]).toBe(1);
    expect(days.reduce((total, count) => total + count, 0)).toBe(1);
  });

  it("gives no cells for a month it cannot read", () => {
    expect(
      monthDays({ month: "not-a-month", issue_count: 0, group_count: 0, groups: [] }),
    ).toEqual([]);
  });
});

describe("orderGroups", () => {
  it("puts the biggest book first, then orders ties by name", () => {
    const ordered = orderGroups([
      group({ label: "Batman", issue_count: 6 }),
      group({ label: "52", issue_count: 52 }),
      group({ label: "Detective Comics", issue_count: 6 }),
    ]);
    expect(ordered.map((item) => item.label)).toEqual([
      "52",
      "Batman",
      "Detective Comics",
    ]);
  });
});

describe("seriesBlocks", () => {
  it("labels each volume inside an edition and leaves a volume row alone", () => {
    const edition = group({
      kind: "edition",
      issues: [issue("1", "52"), issue("2", "52"), issue("1", "Batman")],
    });
    expect(seriesBlocks(edition).map((block) => block.series)).toEqual([
      "52",
      "Batman",
    ]);
    expect(seriesBlocks(edition)[0]?.issues).toHaveLength(2);

    const volume = group({ issues: [issue("1"), issue("2")] });
    expect(seriesBlocks(volume)).toHaveLength(1);
  });
});

describe("groupKindLabel", () => {
  it("says whether the book is owned or only read through (D23)", () => {
    // A series group is the fallback: no book claimed these reads.
    expect(groupKindLabel(group({ kind: "volume" }))).toBe("Volume");
    expect(groupKindLabel(group({ kind: "edition", owned: true }))).toBe("Owned");
    expect(groupKindLabel(group({ kind: "edition", owned: false }))).toBe("Read via");
    // A custom book is owned the same way, and says the same word.
    expect(groupKindLabel(group({ kind: "edition", custom: true, owned: true }))).toBe(
      "Owned",
    );
    expect(
      groupKindLabel(group({ kind: "edition", custom: true, owned: false })),
    ).toBe("Read via");
  });

  it("never guesses when the flag is missing: not owned means read via", () => {
    expect(groupKindLabel(group({ kind: "edition" }))).toBe("Read via");
  });
});

describe("readViaMessage (D23)", () => {
  it("names the book and counts what moved", () => {
    expect(readViaMessage("Green Lantern Omnibus", 20, 0)).toBe(
      "20 reads now under Green Lantern Omnibus",
    );
    expect(readViaMessage("Green Lantern Omnibus", 1, 0)).toBe(
      "1 read now under Green Lantern Omnibus",
    );
  });

  it("says how many stayed behind when the book holds only some", () => {
    expect(readViaMessage("Green Lantern Omnibus", 3, 2)).toBe(
      "3 reads now under Green Lantern Omnibus · 2 reads stayed",
    );
    expect(readViaMessage("Green Lantern Omnibus", 1, 1)).toBe(
      "1 read now under Green Lantern Omnibus · 1 read stayed",
    );
  });

  it("says the reads went back when cleared", () => {
    expect(readViaMessage(null, 20, 0)).toBe("20 reads back in their usual place");
    expect(readViaMessage(null, 1, 0)).toBe("1 read back in their usual place");
  });
});

describe("the open months (D22)", () => {
  const order = ["2026-11", "2026-10", "2026-09"];

  it("reads a comma list, dropping junk and repeats", () => {
    expect(parseMonths(undefined)).toEqual([]);
    expect(parseMonths("")).toEqual([]);
    expect(parseMonths("2026-11")).toEqual(["2026-11"]);
    expect(parseMonths("2026-11,2026-09")).toEqual(["2026-11", "2026-09"]);
    // A hand-edited address cannot open the same month twice, or a non-month.
    expect(parseMonths("2026-11, 2026-11 ,november,2026-9,2026-09")).toEqual([
      "2026-11",
      "2026-09",
    ]);
  });

  it("writes the list in page order, whichever month was opened first", () => {
    expect(monthParam(["2026-09", "2026-11"], order)).toBe("2026-11,2026-09");
    expect(monthParam([], order)).toBe("");
    // A month the page does not show is not a month the address should claim.
    expect(monthParam(["1999-01"], order)).toBe("");
  });

  it("toggles one month and leaves the others open (the whole point)", () => {
    const one = toggleMonth([], "2026-11", order);
    expect(one).toEqual(["2026-11"]);
    // Opening a second one keeps the first: multi-open.
    const two = toggleMonth(one, "2026-09", order);
    expect(two).toEqual(["2026-11", "2026-09"]);
    // Closing one leaves the other.
    expect(toggleMonth(two, "2026-11", order)).toEqual(["2026-09"]);
    // ... and closing the last one opens nothing, which is a reachable state.
    expect(toggleMonth(["2026-09"], "2026-09", order)).toEqual([]);
  });
});

describe("groupKey", () => {
  it("keeps the two id spaces apart", () => {
    expect(groupKey(group({ kind: "volume", id: 20 }))).toBe("volume-20");
    expect(groupKey(group({ kind: "edition", id: 7 }))).toBe("edition-7");
    expect(groupKey(group({ kind: "edition", id: 7, custom: true }))).toBe(
      "custom-7",
    );
  });
});

describe("groupHref (D39)", () => {
  it("opens a series group's volume by the ComicVine id the route carries", () => {
    // The group is keyed by its canonical series (20), the route by its volume
    // (18053): the row has to carry the second to build the first's page.
    expect(groupHref(group({ kind: "volume", id: 20, cv_volume_id: 18053 }))).toBe(
      "#/volumes/18053",
    );
  });

  it("has no page for a volume nothing answers for", () => {
    // D24's unlisted volume: a negative id and no catalogue row, so no link.
    expect(groupHref(group({ kind: "volume", id: -4563, cv_volume_id: null }))).toBe(
      null,
    );
    // A series nothing has linked to a volume has no page either.
    expect(groupHref(group({ kind: "volume", id: 20 }))).toBe(null);
  });

  it("opens a book group on the Editions page, in its own id space", () => {
    expect(groupHref(group({ kind: "edition", id: 7469 }))).toBe(
      "#/editions?ed=7469",
    );
    // A custom book shares the number space with canonical editions, so the bare
    // form would open a different book: the key has to say which space it means.
    expect(groupHref(group({ kind: "edition", id: 3, custom: true }))).toBe(
      "#/editions?ed=custom:3",
    );
  });
});

describe("runSummary", () => {
  it("reads like a pill", () => {
    expect(runSummary(["1", "2", "3"])).toBe("#1–#3");
    expect(runSummary(["52"])).toBe("#52");
    expect(runSummary([])).toBe("");
  });
});
