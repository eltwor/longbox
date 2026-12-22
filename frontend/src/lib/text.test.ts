import { describe, expect, it } from "vitest";

import { countPair, pluralise, pluraliseVerb, thousands } from "./text";

/**
 * The pluralise rule DESIGN.md added in D0b: one helper, and "1 issues" is a
 * defect rather than a typo. Four cases cover what a page actually prints, and
 * the thousands case is here because the catalogue's 9,735 volumes are read aloud
 * either as "9,735" or as a run-on number.
 */
describe("pluralise", () => {
  it("keeps one singular", () => {
    expect(pluralise(1, "issue")).toBe("1 issue");
    expect(pluralise(1, "volume")).toBe("1 volume");
  });

  it("pluralises everything else, including zero", () => {
    expect(pluralise(2, "issue")).toBe("2 issues");
    expect(pluralise(0, "issue")).toBe("0 issues");
    expect(pluralise(9735, "volume")).toBe("9,735 volumes");
  });

  it("takes an irregular plural", () => {
    expect(pluralise(1, "entry", "entries")).toBe("1 entry");
    expect(pluralise(3, "entry", "entries")).toBe("3 entries");
  });

  it("agrees the verb too", () => {
    expect(pluraliseVerb(1, "volume")).toBe("1 volume has");
    expect(pluraliseVerb(2, "volume")).toBe("2 volumes have");
  });

  it("joins two counts the way a header does", () => {
    expect(countPair(128, 29)).toBe("128 issues · 29 volumes");
    expect(countPair(1, 1)).toBe("1 issue · 1 volume");
  });

  it("formats thousands the same way everywhere", () => {
    expect(thousands(4592)).toBe("4,592");
    expect(thousands(0)).toBe("0");
  });
});
