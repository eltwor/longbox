import { describe, expect, it } from "vitest";

import {
  STORY_GROUP_AT,
  collapseRuns,
  displayNumber,
  runLabel,
  runTitle,
  sortNumbers,
  storyLabelMode,
  storyLineBreaks,
} from "./pills";

/**
 * The run rule from DESIGN.md pattern 2, tested where it is pure.
 *
 * The edge cases are the ones issue numbers actually produce: gaps, duplicates,
 * `23.1`, `616a`, and the two GCD placeholders for an unnumbered issue, `0` and
 * `[nn]`. None of them may join a run, because "consecutive" is not a property a
 * string can have.
 */
describe("collapseRuns", () => {
  it("returns nothing for no issues", () => {
    expect(collapseRuns([])).toEqual([]);
  });

  it("keeps a single issue as one chip", () => {
    expect(collapseRuns(["7"])).toEqual([{ numbers: ["7"], collapsed: false }]);
  });

  it("never collapses a run of two", () => {
    expect(collapseRuns(["1", "2"])).toEqual([
      { numbers: ["1", "2"], collapsed: false },
    ]);
  });

  it("collapses a run of three or more", () => {
    expect(collapseRuns(["1", "2", "3"])).toEqual([
      { numbers: ["1", "2", "3"], collapsed: true },
    ]);
    expect(collapseRuns(["4", "5", "6", "7", "8"])).toEqual([
      { numbers: ["4", "5", "6", "7", "8"], collapsed: true },
    ]);
  });

  it("starts a new run at a gap", () => {
    expect(collapseRuns(["1", "2", "3", "9", "10", "11"])).toEqual([
      { numbers: ["1", "2", "3"], collapsed: true },
      { numbers: ["9", "10", "11"], collapsed: true },
    ]);
  });

  it("sorts numerically, not lexically", () => {
    expect(sortNumbers(["10", "9", "100", "2"])).toEqual(["2", "9", "10", "100"]);
    expect(collapseRuns(["10", "9", "11"])).toEqual([
      { numbers: ["9", "10", "11"], collapsed: true },
    ]);
  });

  it("drops duplicates and keeps the first occurrence", () => {
    expect(sortNumbers(["3", "3", "1", "3"])).toEqual(["1", "3"]);
    expect(collapseRuns(["1", "2", "2", "3"])).toEqual([
      { numbers: ["1", "2", "3"], collapsed: true },
    ]);
  });

  it("never puts a non-numeric number in a run", () => {
    expect(collapseRuns(["23.1"])).toEqual([{ numbers: ["23.1"], collapsed: false }]);
    expect(collapseRuns(["616a"])).toEqual([{ numbers: ["616a"], collapsed: false }]);
    expect(collapseRuns(["[nn]"])).toEqual([{ numbers: ["[nn]"], collapsed: false }]);
    // 23.1 sorts after 3, so 2 and 3 are still consecutive: the point issue is
    // simply a separate chip at the end.
    expect(collapseRuns(["2", "23.1", "3"])).toEqual([
      { numbers: ["2", "3"], collapsed: false },
      { numbers: ["23.1"], collapsed: false },
    ]);
    // Where a point issue really does sit between two integers it breaks the
    // walk, and the pieces either side are too short to collapse on their own.
    expect(collapseRuns(["23", "24", "25", "23.1"])).toEqual([
      { numbers: ["23"], collapsed: false },
      { numbers: ["23.1"], collapsed: false },
      { numbers: ["24", "25"], collapsed: false },
    ]);
    expect(collapseRuns(["23", "23.1", "24", "25", "26"])).toEqual([
      { numbers: ["23"], collapsed: false },
      { numbers: ["23.1"], collapsed: false },
      { numbers: ["24", "25", "26"], collapsed: true },
    ]);
  });

  it("sorts a point issue where it belongs", () => {
    expect(sortNumbers(["24", "23.1", "25"])).toEqual(["23.1", "24", "25"]);
  });

  it("treats 0 as unnumbered, so 0 1 2 is not a run", () => {
    expect(collapseRuns(["0", "1", "2"])).toEqual([
      { numbers: ["1", "2"], collapsed: false },
      { numbers: ["0"], collapsed: false },
    ]);
  });

  it("puts unnumbered issues after the numbered ones", () => {
    expect(sortNumbers(["616a", "2", "0", "1", "[nn]"])).toEqual([
      "1",
      "2",
      "616a",
      "0",
      "[nn]",
    ]);
  });

  it("labels a run the way the design document writes it", () => {
    expect(runLabel([])).toBe("");
    expect(runLabel(["24"])).toBe("#24");
    expect(runLabel(["24", "25", "26", "27"])).toBe("#24–#27");
    expect(runTitle(27, true)).toBe("27 issues, read");
    expect(runTitle(1, false)).toBe("1 issue, unread");
  });
});

/**
 * The rule, as D190 revised it: the count is ONE STORY's, not the group's labelled
 * total. A story with three or more issues in the group groups them under a subheading;
 * a story with one or two shows no visible label at all — each of its pills carries a
 * small `+` instead. The "inline" mode D187 shipped (labels printed beside two chips) is
 * gone, and so is the group-level reading that made three one-issue stories into three
 * subheadings.
 */
describe("D190: the story-label mode for one story's bucket", () => {
  it("groups a story past two issues and toggles at one or two", () => {
    expect(storyLabelMode(0)).toBe("none");
    expect(storyLabelMode(1)).toBe("toggle");
    expect(storyLabelMode(2)).toBe("toggle");
    expect(storyLabelMode(3)).toBe("groups");
    expect(storyLabelMode(9)).toBe("groups");
    expect(STORY_GROUP_AT).toBe(3);
  });

  it("has no inline mode any more", () => {
    const modes = [0, 1, 2, 3, 4, 9].map(storyLabelMode);
    expect(modes).not.toContain("inline");
  });
});

/**
 * A *labelled* pill starts a new line where its story differs from the previous pill's, so
 * a lone labelled #600 does not trail an unbroken #1–#599 row as if it belonged to it.
 * D193: an unlabelled pill never starts a line — the run of plain pills after a labelled one
 * keeps flowing on its line, which is what stops the 52 group drawing one pill per line.
 * The map is keyed by issue number; the first pill starts the line and never breaks.
 */
describe("D188/D193/D195: which pills start a new line", () => {
  it("breaks nothing when no pill carries a story", () => {
    expect(storyLineBreaks([
      { number: "1" },
      { number: "2" },
      { number: "3" },
    ]).size).toBe(0);
  });

  it("never breaks for a story that is only a + toggle", () => {
    // The owner's 52 record, measured: every story there is one issue, so every label is a
    // `+` popover and none of them is visible — the row must not break at all.
    const breaks = storyLineBreaks([
      { number: "6" },
      { number: "8", storyTitle: "History of the DCU: Part 7" },
      { number: "10", storyTitle: "History of the DCU: Part 9" },
      { number: "30", storyTitle: "Dark Knight Down" },
      { number: "50" },
    ]);
    expect(breaks.size).toBe(0);
  });

  it("never breaks for a two-issue story either", () => {
    expect(
      storyLineBreaks([
        { number: "7" },
        { number: "8", storyTitle: "Thief" },
        { number: "9", storyTitle: "Thief" },
      ]).size,
    ).toBe(0);
  });

  it("breaks where the story is rendered as a visible subheading", () => {
    // Wonder Woman's "Meanwhile" runs #131-#134 — four issues, the D190 subheading shape.
    // That bucket is visible, so the pill that opens it starts a line.
    const breaks = storyLineBreaks([
      { number: "130", storyTitle: "Unfamiliar Friends" },
      { number: "131", storyTitle: "Meanwhile" },
      { number: "132", storyTitle: "Meanwhile" },
      { number: "133", storyTitle: "Meanwhile" },
      { number: "134", storyTitle: "Meanwhile" },
    ]);
    expect(Array.from(breaks.keys())).toEqual(["131"]);
  });

  it("keeps a whole story on one line however many pills it has", () => {
    expect(
      storyLineBreaks([
        { number: "131", storyTitle: "Meanwhile" },
        { number: "132", storyTitle: "Meanwhile" },
        { number: "133", storyTitle: "Meanwhile" },
        { number: "134", storyTitle: "Meanwhile" },
      ]).size,
    ).toBe(0);
  });

  it("never starts a line at an unlabelled pill", () => {
    const breaks = storyLineBreaks([
      { number: "30", storyTitle: "Dark Knight Down" },
      { number: "50" },
    ]);
    expect(breaks.size).toBe(0);
    // and the same at scale: a plain run after a labelled pill stays on its line
    expect(
      Array.from(
        storyLineBreaks([
          { number: "8", storyTitle: "History of the DCU: Part 7" },
          { number: "9" },
          { number: "10" },
          { number: "11" },
        ]).keys(),
      ),
    ).toEqual([]);
  });
});

/**
 * D189: an unnumbered issue prints as `#1`, and only its label changes.
 *
 * The stored `[nn]` is what everything else keys on — the run rule, the chip's data
 * attribute, its title — so the display swap cannot make a one-shot a member of a
 * real #1's run, and a list holding both still shows two chips.
 */
describe("displayNumber", () => {
  it("prints GCD's unnumbered placeholder as 1", () => {
    expect(displayNumber("[nn]")).toBe("1");
  });

  it("passes every number it did not invent", () => {
    for (const number of ["1", "23.1", "616a", "0", "1000000"]) {
      expect(displayNumber(number)).toBe(number);
    }
  });

  it("labels a run's ends through the same helper", () => {
    expect(runLabel(["[nn]"])).toBe("#1");
    expect(runLabel(["1", "2"])).toBe("#1–#2");
    expect(runLabel(["24", "25", "26", "27"])).toBe("#24–#27");
  });

  it("never lets the displayed #1 join a real #1's run", () => {
    // Two chips, and neither is collapsed: `[nn]` is not a position on the shelf.
    expect(collapseRuns(["1", "[nn]"])).toEqual([
      { numbers: ["1"], collapsed: false },
      { numbers: ["[nn]"], collapsed: false },
    ]);
    // Three real numbers still collapse, and `[nn]` still stands alone beside them.
    expect(collapseRuns(["1", "2", "3", "[nn]"])).toEqual([
      { numbers: ["1", "2", "3"], collapsed: true },
      { numbers: ["[nn]"], collapsed: false },
    ]);
  });
});
