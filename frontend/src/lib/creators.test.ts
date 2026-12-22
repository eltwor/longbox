import { describe, expect, it } from "vitest";

import type { CreatorVolumeGroup } from "../api";
import {
  ALIAS_CAP,
  CREATOR_TABS,
  TAB_LABELS,
  aliasesLine,
  countsLine,
  emptyCopy,
  panelCount,
  readLabel,
  roleLetters,
  roleLine,
  runLabel,
  volumeMeta,
} from "./creators";

const volume = (overrides: Partial<CreatorVolumeGroup> = {}): CreatorVolumeGroup => ({
  series_id: 1,
  name: "Batman/Superman: World's Finest",
  year: 2022,
  cover_url: null,
  issue_count: 56,
  read_count: 56,
  on_shelf: true,
  runs: [],
  ...overrides,
});

describe("the Creators page's pure rules", () => {
  it("prints four role letters at most, in pattern 7's order", () => {
    expect(roleLetters(["Cover", "Writer"]).map((entry) => entry.letter)).toEqual([
      "W",
      "C",
    ]);
    expect(
      roleLetters(["Other", "Artist", "Cover", "Writer"]).map((entry) => entry.letter),
    ).toEqual(["W", "A", "C", "O"]);
    // A letter is a word to a screen reader, not a mystery.
    expect(roleLetters(["Artist"])[0]?.title).toContain("Artist");
    expect(roleLetters([])).toEqual([]);
    expect(roleLetters(undefined)).toEqual([]);
  });

  it("counts the read issues in mono and says how many people are listed", () => {
    expect(readLabel(162)).toBe("162");
    expect(readLabel(1200)).toBe("1,200");
    expect(panelCount(866)).toBe("866 people");
    expect(panelCount(1)).toBe("1 person");
    expect(panelCount(0)).toBe("0 people");
  });

  it("states the detail's two numbers on one line", () => {
    expect(countsLine(162, 12)).toBe("162 read · 12 volumes");
    expect(countsLine(1, 1)).toBe("1 read · 1 volume");
    expect(countsLine(0, 0)).toBe("0 read · 0 volumes");
    // Until the grouped issues answer, the line states only what is known.
    expect(countsLine(162, null)).toBe("162 read");
  });

  it("caps the aliases at three names and counts the rest", () => {
    expect(aliasesLine(["Mark Waid"])).toBe("Also credited as Mark Waid");
    expect(aliasesLine(["A", "B", "C"])).toBe("Also credited as A · B · C");
    expect(aliasesLine(["A", "B", "C", "D", "E"])).toBe(
      "Also credited as A · B · C · +2 more",
    );
    expect(aliasesLine([])).toBe("");
    expect(aliasesLine(["A", "B", "C", "D"], ALIAS_CAP)).toContain("+1 more");
  });

  it("hides the editing credits until the reader asks for them", () => {
    const roles = [
      { role: "writer" },
      { role: "editing" },
      { role: "cover" },
    ];
    expect(roleLine(roles, true)).toBe("cover, writer");
    expect(roleLine(roles, false)).toBe("cover, editing, writer");
    expect(roleLine([], true)).toBe("");
  });

  it("labels a grouped volume row with its count and year", () => {
    expect(volumeMeta(volume())).toBe("56 issues · 2022");
    expect(volumeMeta(volume({ issue_count: 1, year: null }))).toBe("1 issue");
  });

  it("names the run's role in the uppercase label", () => {
    expect(runLabel({ role: "Writer", issues: [] })).toBe("Writer");
    expect(runLabel({ role: "Other", issues: [] })).toBe("Other");
    // An unknown group is still a label rather than an empty cell.
    expect(runLabel({ role: "Editor", issues: [] })).toBe("Other");
  });

  it("says which tab's empty state it is showing", () => {
    expect(emptyCopy("all")).toContain("No issue");
    expect(emptyCopy("writer")).toContain("as a writer");
    expect(emptyCopy("artist")).toContain("as an artist");
    expect(emptyCopy("cover")).toContain("as a cover artist");
  });

  it("keeps the four tabs and their labels in one place", () => {
    expect(CREATOR_TABS).toEqual(["all", "writer", "artist", "cover"]);
    expect(CREATOR_TABS.map((tab) => TAB_LABELS[tab])).toEqual([
      "All",
      "Writers",
      "Artists",
      "Cover",
    ]);
  });
});
