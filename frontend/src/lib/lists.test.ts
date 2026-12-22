import { describe, expect, it } from "vitest";

import type { ListIssue } from "../api";
import {
  appendNotice,
  blockMeta,
  bulkNotice,
  groupMeta,
  groupOptions,
  insertionAt,
  listMeta,
  listRowMeta,
  listRuns,
  moveRunTo,
  runLabel,
  volumeBlocks,
} from "./lists";

//: D214: the jacket a book's owner set, and the picture an issue carries under it. Two
//: different strings on purpose — a row that drew the wrong one would still pass if they
//: matched.
const JACKET = "https://example.invalid/d214-jacket.jpg";
const ISSUE_COVER = "https://example.invalid/d214-issue.jpg";

describe("appendNotice", () => {
  it("says where a new entry landed", () => {
    expect(appendNotice("Red Robin order", true, 7)).toBe(
      "Added to Red Robin order at 7",
    );
  });

  it("does not claim an add when the list already held the issue", () => {
    // The server answers 200 with the existing position; the notice must not
    // pretend an append happened at the end.
    const notice = appendNotice("Red Robin order", false, 3);
    expect(notice).toBe("Already in Red Robin order at position 3");
    expect(notice).not.toContain("at 3");
  });
});

describe("bulkNotice", () => {
  it("quotes both counts, including the zero", () => {
    expect(bulkNotice({ added: 12, skipped: 3 })).toBe("added 12, skipped 3");
    // A second "Add all" added nothing: the zero is the answer, not an absence.
    expect(bulkNotice({ added: 0, skipped: 12 })).toBe("added 0, skipped 12");
  });
});

/** D150: one list entry, as the detail payload states it. */
function entry(
  id: number,
  position: number,
  options: {
    series?: number | null;
    name?: string;
    number?: string;
    read?: boolean;
    groupId?: number | null;
    groupName?: string | null;
    groupEditionId?: number | null;
    cover?: string | null;
  } = {},
): ListIssue {
  return {
    canonical_issue_id: id,
    series_name: options.name ?? "Detective Comics",
    issue_number: options.number ?? String(position),
    read: options.read ?? false,
    position,
    series_id: options.series === undefined ? 87 : options.series,
    cover_url: options.cover ?? null,
    group_id: options.groupId ?? null,
    group_name: options.groupName ?? null,
    group_edition_id: options.groupEditionId ?? null,
  };
}

describe("D150: a list's run rows", () => {
  it("collapses consecutive entries of one volume, and keeps the order", () => {
    const runs = listRuns([
      entry(1, 1, { number: "1" }),
      entry(2, 2, { number: "2" }),
      entry(3, 3, { number: "3" }),
      entry(4, 4, { series: 60830, name: "Batman and Robin", number: "1" }),
      entry(5, 5, { number: "7" }),
    ]);
    expect(runs.map((run) => run.seriesName)).toEqual([
      "Detective Comics",
      "Batman and Robin",
      "Detective Comics",
    ]);
    // Three from one volume is one row, and the label spans it.
    expect(runs[0]?.entries.map((issue) => issue.canonical_issue_id)).toEqual([1, 2, 3]);
    expect(runs[0]?.label).toBe("#1–#3");
    // A run of one is #7, not #7–#7.
    expect(runs[2]?.label).toBe("#7");
  });

  it("never splits a run on read state, and counts the read half", () => {
    const runs = listRuns([
      entry(1, 1, { number: "1", read: true }),
      entry(2, 2, { number: "2" }),
      entry(3, 3, { number: "3", read: true }),
    ]);
    expect(runs).toHaveLength(1);
    expect(runs[0]?.readCount).toBe(2);
  });

  it("groups an entry with no volume by its printed name, never with a numbered run", () => {
    const runs = listRuns([
      entry(1, 1, { series: null, name: "Unknown series", number: "1" }),
      entry(2, 2, { series: null, name: "Unknown series", number: "2" }),
      entry(3, 3, { number: "3" }),
    ]);
    // The null-volume rows draw their own rows rather than borrowing the neighbour's
    // id: `series_id` null is "the dump does not know", not "the same volume".
    expect(runs.map((run) => run.seriesId)).toEqual([null, null, 87]);
  });

  it("labels a run, and states both counts", () => {
    expect(runLabel("1", "1")).toBe("#1");
    expect(runLabel("1", "6")).toBe("#1–#6");
    // D189: an unnumbered issue's end of a run prints `#1`; the run was grouped on `[nn]`.
    expect(runLabel("[nn]", "[nn]")).toBe("#1");
    expect(runLabel("1", "[nn]")).toBe("#1–#1");
    expect(listMeta(12, 3)).toBe("12 issues · 3 read");
    expect(listMeta(1, 0)).toBe("1 issue · 0 read");
    expect(listRowMeta(3, 12)).toBe("3 / 12 read");
  });
});

describe("D210: a named group is one row across volumes", () => {
  it("folds a group's entries into one run whatever volume they come from", () => {
    // The owner's case: Green Lantern, its Rebirth, then Secret Files — three volumes,
    // one book, so one row titled by the group and not three rows titled by the series.
    const runs = listRuns([
      entry(1, 1, { series: 1, name: "Green Lantern", number: "1", groupId: 9, groupName: "Green Lantern Omnibus" }),
      entry(2, 2, { series: 2, name: "Green Lantern: Rebirth", number: "1", groupId: 9, groupName: "Green Lantern Omnibus" }),
      entry(3, 3, { series: 3, name: "Green Lantern: Secret Files", number: "1", groupId: 9, groupName: "Green Lantern Omnibus" }),
    ]);
    expect(runs).toHaveLength(1);
    expect(runs[0]?.groupId).toBe(9);
    expect(runs[0]?.groupName).toBe("Green Lantern Omnibus");
    expect(runs[0]?.entries.map((issue) => issue.canonical_issue_id)).toEqual([1, 2, 3]);
    // The row says the block spans volumes, which is what makes it a book and not a run.
    expect(runs[0]?.spansVolumes).toBe(true);
    expect(runs[0]?.label).toBe("#1");
  });

  it("never joins a group to a plain run of the same volume", () => {
    // An issue in another volume, then the same group again: two rows, honest about the
    // reorder that separated them, rather than one row with a gap in it.
    const runs = listRuns([
      entry(1, 1, { series: 1, number: "1", groupId: 9, groupName: "Omnibus" }),
      entry(2, 2, { series: 2, name: "Batman", number: "5" }),
      entry(3, 3, { series: 1, number: "2", groupId: 9, groupName: "Omnibus" }),
    ]);
    expect(runs.map((run) => run.groupId)).toEqual([9, null, 9]);
    expect(runs.map((run) => run.groupName)).toEqual(["Omnibus", null, "Omnibus"]);
  });

  it("keeps a group's entries together only when they are consecutive", () => {
    // Same group, two stretches: two rows with the same name. The order is the reader's.
    const runs = listRuns([
      entry(1, 1, { groupId: 4, groupName: "Batman: Murderer?" }),
      entry(2, 2, { series: 2, name: "Detective Comics", number: "9" }),
      entry(3, 3, { groupId: 4, groupName: "Batman: Murderer?" }),
    ]);
    expect(runs).toHaveLength(3);
    expect(runs.filter((run) => run.groupId === 4)).toHaveLength(2);
  });

  it("groups sorted names case-insensitively for the picker", () => {
    expect(
      groupOptions([
        { id: 1, name: "batman", issue_count: 2 },
        { id: 2, name: "Absolute Batman", issue_count: 1 },
      ]).map((group) => group.name),
    ).toEqual(["Absolute Batman", "batman"]);
    expect(groupMeta(5, "Green Lantern Omnibus")).toBe(
      "5 issues in Green Lantern Omnibus",
    );
    expect(groupMeta(1, "Rebirth")).toBe("1 issue in Rebirth");
  });
});

describe("D210c: a group's body is one block per volume", () => {
  it("folds the book's pills by series, in the order the list is in", () => {
    // The owner's Green Lantern block: three series, one book. Each names its own volume.
    const blocks = volumeBlocks([
      entry(1, 1, { series: 11, name: "Green Lantern: Rebirth", number: "1" }),
      entry(2, 2, { series: 12, name: "Green Lantern Corps: Recharge", number: "1" }),
      entry(3, 3, { series: 11, name: "Green Lantern: Rebirth", number: "2", read: true }),
      entry(4, 4, { series: 13, name: "Green Lantern", number: "1" }),
    ]);
    expect(blocks.map((block) => block.name)).toEqual([
      "Green Lantern: Rebirth",
      "Green Lantern Corps: Recharge",
      "Green Lantern",
    ]);
    expect(blocks[0]?.issues.map((issue) => issue.canonical_issue_id)).toEqual([1, 3]);
    // A block states its own count, which is what the row's mono line prints.
    expect(blocks[0]?.readCount).toBe(1);
    expect(blockMeta(blocks[0]!.issues.length, blocks[0]!.readCount)).toBe(
      "2 issues · 1 read",
    );
    expect(blockMeta(1, 0)).toBe("1 issue · 0 read");
  });

  it("keeps two same-named volumes apart when the catalogue knows their ids", () => {
    // DOMAIN: several volumes are called "Batman". `series_id` is the identity; a
    // name-only key would merge two runs into one block and lie about the book.
    const blocks = volumeBlocks([
      entry(1, 1, { series: 41, name: "Batman", number: "1" }),
      entry(2, 2, { series: 42, name: "Batman", number: "1" }),
    ]);
    expect(blocks).toHaveLength(2);
    expect(blocks.map((block) => block.key)).toEqual(["series:41", "series:42"]);
  });

  it("falls back to the printed name when a row has no volume", () => {
    const blocks = volumeBlocks([
      entry(1, 1, { series: null, name: "Unknown series", number: "1" }),
      entry(2, 2, { series: null, name: "Unknown series", number: "2" }),
    ]);
    expect(blocks).toHaveLength(1);
    expect(blocks[0]?.key).toBe("name:Unknown series");
    expect(blocks[0]?.seriesId).toBeNull();
  });

  it("does not let an entry without a cover erase the block's", () => {
    const blocks = volumeBlocks([
      { ...entry(1, 1, { series: 11, name: "GL" }), cover_url: "https://x/1.jpg" },
      { ...entry(2, 2, { series: 11, name: "GL" }), cover_url: null },
    ]);
    expect(blocks[0]?.coverUrl).toBe("https://x/1.jpg");
  });
});

describe("D214: a group made from a book carries the book", () => {
  it("hands the run the edition it was created from, and the jacket its entries wear", () => {
    // The picture is the server's decision, not the fold's: a grouped entry reads the
    // book's stored jacket, or its own cover when the book has none (History's and the
    // Editions page's precedence). Every entry of a linked group carries the same one,
    // so the row's first entry is the jacket.
    const runs = listRuns([
      entry(1, 1, {
        series: 11,
        name: "Green Lantern: Rebirth",
        number: "1",
        groupId: 9,
        groupName: "Green Lantern Omnibus",
        groupEditionId: 6426,
        cover: JACKET,
      }),
      entry(2, 2, {
        series: 12,
        name: "Green Lantern",
        number: "1",
        groupId: 9,
        groupName: "Green Lantern Omnibus",
        groupEditionId: 6426,
        cover: JACKET,
      }),
    ]);
    expect(runs).toHaveLength(1);
    expect(runs[0]?.groupEditionId).toBe(6426);
    expect(runs[0]?.coverUrl).toBe(JACKET);
  });

  it("leaves a block the reader named by hand unlinked, wearing its own covers", () => {
    const runs = listRuns([
      entry(1, 1, {
        series: 11,
        name: "Green Lantern",
        number: "1",
        groupId: 7,
        groupName: "Second pass",
        cover: ISSUE_COVER,
      }),
      entry(2, 2, {
        series: 12,
        name: "Detective Comics",
        number: "9",
        cover: ISSUE_COVER,
      }),
    ]);
    expect(runs[0]?.groupId).toBe(7);
    expect(runs[0]?.groupEditionId).toBeNull();
    expect(runs[0]?.coverUrl).toBe(ISSUE_COVER);
    // An ordinary run is a row of its own and is unlinked by the same rule.
    expect(runs[1]?.groupEditionId).toBeNull();
  });
});

/**
 * D215: one order, whether a row was dragged or arrowed.
 *
 * The owner asked to drag a row instead of clicking the arrows several times, and the
 * two gestures must not be two implementations: both land in `moveRunTo`, so the array a
 * drop sends is the array two clicks would have sent. These pins are the whole-list
 * arrays themselves, in ids, because that is what `PUT /lists/{id}/order` receives.
 */
describe("D215: moving a run to a given row", () => {
  // Runs: [Detective #1–#2] [Batman and Robin #9] [Detective #3] — a reading list's
  // actual shape, which is two rows of one volume with another in between.
  const issues = [
    entry(1, 1, { number: "1" }),
    entry(2, 2, { number: "2" }),
    entry(3, 3, { series: 60830, name: "Batman and Robin", number: "9" }),
    entry(4, 4, { number: "3" }),
  ];
  const runs = listRuns(issues);
  const ids = (next: ListIssue[] | null) =>
    next === null ? null : next.map((issue) => issue.canonical_issue_id);

  it("drops a block before or after the row it landed on", () => {
    // "before" puts the block where the target started; "after" puts it past the whole
    // target, and a target is a block too.
    expect(ids(moveRunTo(issues, runs, 0, 2, "before"))).toEqual([3, 1, 2, 4]);
    expect(ids(moveRunTo(issues, runs, 0, 2, "after"))).toEqual([3, 4, 1, 2]);
    // Backwards from the end, so a drag is not only a downward gesture.
    expect(ids(moveRunTo(issues, runs, 2, 0, "before"))).toEqual([4, 1, 2, 3]);
  });

  it("builds the array the arrows build, byte for byte", () => {
    // One step down is "drop after the row below"; one step up is "drop before the row
    // above". If these ever differ, a drag and a click disagree about what the list is.
    expect(ids(moveRunTo(issues, runs, 0, 1, "after"))).toEqual([3, 1, 2, 4]);
    expect(ids(moveRunTo(issues, runs, 1, 0, "before"))).toEqual([3, 1, 2, 4]);
  });

  it("moves a group across volumes as one block, keeping its inner order", () => {
    // The owner's pain point: the edition block. Two volumes filed under one group are
    // one row, so they travel together and 1 stays ahead of 2.
    const grouped = [
      entry(1, 1, { series: 11, name: "Green Lantern", number: "1", groupId: 9, groupName: "Green Lantern Omnibus" }),
      entry(2, 2, { series: 12, name: "Green Lantern: Rebirth", number: "1", groupId: 9, groupName: "Green Lantern Omnibus" }),
      entry(3, 3, { series: 13, name: "Batman", number: "5" }),
    ];
    const groupRuns = listRuns(grouped);
    expect(groupRuns).toHaveLength(2);
    expect(ids(moveRunTo(grouped, groupRuns, 0, 1, "after"))).toEqual([3, 1, 2]);
    expect(ids(moveRunTo(grouped, groupRuns, 1, 0, "before"))).toEqual([3, 1, 2]);
  });

  it("answers nothing when the drop would not change the order", () => {
    // A drop on the row it came from, a drop in the direction it already sits, and a
    // target that is not a row: all three are "no request", never a rewrite.
    expect(moveRunTo(issues, runs, 1, 1, "before")).toBeNull();
    expect(moveRunTo(issues, runs, 1, 1, "after")).toBeNull();
    expect(moveRunTo(issues, runs, 1, 0, "after")).toBeNull();
    expect(moveRunTo(issues, runs, 1, 2, "before")).toBeNull();
    expect(moveRunTo(issues, runs, 0, 9, "before")).toBeNull();
    expect(moveRunTo(issues, runs, -1, 0, "before")).toBeNull();
  });

  it("reads the pointer's half of a row as before or after", () => {
    // jsdom has no layout, so this is the only half of the decision a unit test can own:
    // the pane hands it the pointer and the row's box.
    const box = { top: 100, height: 40 };
    expect(insertionAt(99, box)).toBe("before");
    expect(insertionAt(119, box)).toBe("before");
    // The middle belongs to the row below it: the line never sits under the pointer.
    expect(insertionAt(120, box)).toBe("after");
    expect(insertionAt(160, box)).toBe("after");
  });
});
