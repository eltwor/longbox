import { describe, expect, it } from "vitest";

import type { OwnedEdition } from "../api";
import {
  browseReady,
  countLabel,
  emptyPaneCopy,
  filterOwned,
  headerMeta,
  issuesLabel,
  KIND_CHOICES,
  kindChoiceLabel,
  kindChoices,
  paneStats,
  parseSelection,
  pickGroups,
  progress,
  selectionKey,
} from "./editions";

function row(overrides: Partial<OwnedEdition>): OwnedEdition {
  return {
    kind: "edition",
    edition_id: 1,
    display_title: "The 52 Omnibus",
    subtitle: "Collection · 1224 pp · DC · 2016",
    kind_label: "Hardcover",
    issue_count: 52,
    read_issues: 52,
    cover: null,
    owned: true,
    ...overrides,
  };
}

describe("the row's numbers", () => {
  it("draws a rate as a percentage of the track, never as text", () => {
    expect(progress(0, 52)).toBe(0);
    expect(progress(26, 52)).toBe(50);
    expect(progress(52, 52)).toBe(100);
    // A read mark outside the shelf cannot push the track past its end.
    expect(progress(9, 8)).toBe(100);
    // Nothing to read is not a division by zero.
    expect(progress(0, 0)).toBe(0);
  });

  it("writes the count the row prints", () => {
    expect(countLabel(8, 8)).toBe("8 / 8");
    expect(countLabel(0, 26)).toBe("0 / 26");
  });

  it("writes the pane's line in plain words", () => {
    expect(paneStats("Hardcover", true, 8, 8)).toBe(
      "hardcover · owned · 8 read · 8 total",
    );
    expect(paneStats("Custom", false, 0, 3)).toBe(
      "custom · not owned · 0 read · 3 total",
    );
  });

  it("writes the header's line with grouped numbers", () => {
    expect(headerMeta(0, 1796)).toBe("0 owned · 1,796 touching your shelf");
    expect(headerMeta(12, 1796)).toBe("12 owned · 1,796 touching your shelf");
  });

  it("pluralises an issue count", () => {
    expect(issuesLabel(1)).toBe("1 issue");
    expect(issuesLabel(52)).toBe("52 issues");
  });
});

describe("the selection in the URL", () => {
  it("round-trips a kind and an id", () => {
    expect(selectionKey("edition", 4854)).toBe("4854");
    expect(selectionKey("custom", 7)).toBe("custom:7");
    expect(parseSelection("4854")).toEqual({ kind: "edition", id: 4854 });
    expect(parseSelection("edition:4854")).toEqual({
      kind: "edition",
      id: 4854,
    });
    expect(parseSelection("custom:7")).toEqual({ kind: "custom", id: 7 });
  });

  // D36: a volume card links with the bare id, so the param has to read one.
  it("reads a bare id as a derived edition", () => {
    expect(parseSelection("4854")).toEqual({ kind: "edition", id: 4854 });
    expect(parseSelection("0")).toBeNull();
    expect(parseSelection("4.5")).toBeNull();
    expect(parseSelection("-3")).toBeNull();
    expect(parseSelection("nearest")).toBeNull();
  });

  it("treats anything else as nothing chosen", () => {
    expect(parseSelection(undefined)).toBeNull();
    expect(parseSelection("")).toBeNull();
    expect(parseSelection("volume:4")).toBeNull();
    expect(parseSelection("edition:")).toBeNull();
    expect(parseSelection("edition:0")).toBeNull();
    expect(parseSelection("edition:-3")).toBeNull();
    expect(parseSelection("edition:4.5")).toBeNull();
  });
});

describe("the Owned panel's filter", () => {
  const rows = [
    row({ edition_id: 1, display_title: "The 52 Omnibus" }),
    row({ edition_id: 2, display_title: "Batman: Knightfall", kind_label: "Trade" }),
    row({
      kind: "custom",
      edition_id: 3,
      display_title: "My reading order",
      kind_label: "Custom",
    }),
  ];

  it("returns everything for an empty needle", () => {
    expect(filterOwned(rows, "").length).toBe(3);
    expect(filterOwned(rows, "   ").length).toBe(3);
  });

  it("matches a title, whatever its case", () => {
    expect(filterOwned(rows, "knight").map((item) => item.edition_id)).toEqual([2]);
    expect(filterOwned(rows, "READING").map((item) => item.edition_id)).toEqual([3]);
  });

  it("matches the kind badge too", () => {
    expect(filterOwned(rows, "trade").map((item) => item.edition_id)).toEqual([2]);
    expect(filterOwned(rows, "custom").map((item) => item.edition_id)).toEqual([3]);
  });

  it("returns nothing when nothing matches", () => {
    expect(filterOwned(rows, "zzz")).toEqual([]);
  });
});

describe("Browse asks only when there is a question", () => {
  it("stays put on arrival", () => {
    expect(browseReady("", "collections")).toBe(false);
  });

  it("asks once there is text", () => {
    expect(browseReady("bat", "collections")).toBe(true);
    expect(browseReady("  bat  ", "collections")).toBe(true);
  });

  it("asks once the kind is no longer the default", () => {
    expect(browseReady("", "all")).toBe(true);
    expect(browseReady("", "singles")).toBe(true);
  });
});

describe("the kind picker's words (D21)", () => {
  it("offers the eight words the table accepts, in label form", () => {
    expect(KIND_CHOICES.map((choice) => choice.word)).toEqual([
      "single",
      "trade",
      "omnibus",
      "compendium",
      "hardcover",
      "paperback",
      "squarebound",
      "stapled",
    ]);
    expect(KIND_CHOICES.map((choice) => choice.label)).toEqual([
      "Single issue",
      "Trade",
      "Omnibus",
      "Compendium",
      "Hardcover",
      "Paperback",
      "Squarebound",
      "Stapled",
    ]);
  });

  it("prints a word it does not know as itself, capitalised like the badge", () => {
    expect(kindChoiceLabel("omnibus")).toBe("Omnibus");
    // D38: an unknown word is a kind too, and the server prints it as a name, so the
    // picker must not spell it "manga" beside a badge that says "Manga".
    expect(kindChoiceLabel("manga")).toBe("Manga");
    expect(kindChoiceLabel("compact comics")).toBe("Compact Comics");
  });

  it("draws the picker's words from the server, labelling each one (D38)", () => {
    const words = ["single", "trade", "compact", "manga"];
    expect(kindChoices(words).map((choice) => choice.word)).toEqual(words);
    expect(kindChoices(words).map((choice) => choice.label)).toEqual([
      "Single issue",
      "Trade",
      "Compact",
      "Manga",
    ]);
    // A failed fetch is not an empty picker: the eight still stand, free text beside.
    expect(kindChoices([]).map((choice) => choice.word)).toEqual(
      KIND_CHOICES.map((choice) => choice.word),
    );
  });
});

describe("the empty pane's sentence", () => {
  it("says which problem it is", () => {
    expect(emptyPaneCopy(true)).toContain("Choose a book");
    expect(emptyPaneCopy(false)).toContain("No owned editions yet");
  });
});

describe("the picker's runs (D79)", () => {
  const issue = (id: number, series: string) =>
    ({
      canonical_issue_id: id,
      canonical_series_id: 1,
      series_name: series,
      issue_number: String(id),
      title: "",
      cover_date: null,
      store_date: null,
      cover_url: null,
      read: false,
      read_at: null,
    }) as const;

  it("groups by volume and puts the longest run first", () => {
    const groups = pickGroups([
      issue(1, "Batman"),
      issue(2, "Detective Comics"),
      issue(3, "Detective Comics"),
      issue(4, "Batman"),
      issue(5, "Detective Comics"),
    ]);
    expect(groups.map((group) => group.volume)).toEqual([
      "Detective Comics",
      "Batman",
    ]);
    expect(groups[0]!.issues.map((item) => item.canonical_issue_id)).toEqual([
      2, 3, 5,
    ]);
    expect(groups[1]!.issues).toHaveLength(2);
  });

  it("is empty for no matches, and names the run the button would add", () => {
    expect(pickGroups([])).toEqual([]);
    const [only] = pickGroups([issue(7, "Robin"), issue(8, "Robin")]);
    expect(only!.volume).toBe("Robin");
    expect(only!.issues).toHaveLength(2);
  });
});
