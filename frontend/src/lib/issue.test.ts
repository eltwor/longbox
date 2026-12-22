import { describe, expect, it } from "vitest";

import type { IssueCreator, IssueCreditLine, IssueDetail, IssueEdition } from "../api";
import {
  EDITION_ROWS,
  characterChips,
  characterIds,
  creditGroups,
  creditLine,
  editionPages,
  editionRows,
  editionTitle,
  editingLabel,
  datesLine,
  fetchControl,
  moreEditionsLabel,
  neighbourLabel,
  showAllCharacters,
} from "./issue";

const edition = (overrides: Partial<IssueEdition> = {}): IssueEdition => ({
  canonical_edition_id: 1,
  cover_url: null,
  name: "52",
  number: "1",
  year: 2016,
  page_count: 588,
  is_collection: true,
  owned: false,
  shelf_issue_count: 26,
  display_title: null,
  subtitle: null,
  ...overrides,
});

const detail = (overrides: Partial<IssueDetail> = {}): IssueDetail => ({
  canonical_issue_id: 8,
  canonical_series_id: 3,
  series_name: "52",
  issue_number: "1",
  title: "Golden Lads & Lasses Must...",
  cover_date: "2006-07-00",
  store_date: "2006-05-10",
  cover_url: null,
  read: false,
  read_at: null,
  on_shelf: true,
  characters: [],
  creators: [],
  editions: [],
  ...overrides,
});

const line = (name: string, group: string, roles: string): IssueCreditLine => ({
  name,
  group,
  roles,
});

const creator = (name: string, canonical: number | null): IssueCreator => ({
  cv_person_id: 1,
  name,
  role: "writer",
  canonical_creator_id: canonical,
});

describe("the issue page's pure rules", () => {
  it("links a character name only when one page answers for it (D114)", () => {
    // D95's rule, on the cast: a name is a link when every row under it resolved to
    // the same canonical id, and text otherwise.
    const ids = characterIds([
      { name: "Batman", canonical_character_id: 7 },
      { name: "Batman", canonical_character_id: 7 },
      { name: "Robin", canonical_character_id: 9 },
      // Two people who share a name: a link would have to guess.
      { name: "Jim", canonical_character_id: 11 },
      { name: "Jim", canonical_character_id: 12 },
      // And one the index cannot resolve at all.
      { name: "Scott Snyder", canonical_character_id: null },
    ]);
    expect(ids.get("Batman")).toBe(7);
    expect(ids.get("Robin")).toBe(9);
    expect(ids.has("Jim")).toBe(false);
    expect(ids.has("Scott Snyder")).toBe(false);
    expect(ids.size).toBe(2);
  });

  it("D170: prints the one bare date the hero shows — store, else cover, else unknown", () => {
    expect(datesLine(detail())).toBe("2006-05-10");
    expect(datesLine(detail({ store_date: null }))).toBe("2006-07-00");
    // A missing pair is said once, not left as an empty pair of separators.
    expect(datesLine(detail({ cover_date: null, store_date: null }))).toBe(
      "unknown",
    );
    // No labels, no second date, no separator: the line is the date alone.
    expect(datesLine(detail())).not.toContain("Published");
    expect(datesLine(detail())).not.toContain("·");
  });

  it("keeps a disambiguation off the chip and in its hover text", () => {
    const chips = characterChips([
      { name: "Aquaman", disambiguation: "DC, unspecified" },
      { name: "Batman", disambiguation: null },
    ]);
    expect(chips[0]).toEqual({ name: "Aquaman", title: "Aquaman · DC, unspecified" });
    expect(chips[1]).toEqual({ name: "Batman", title: "Batman" });
    // The chip's own text is the name: the disambiguation is never a second line.
    expect(chips[0]?.name).not.toContain("·");
  });

  it("groups credits in pattern 7's order and drops nothing", () => {
    const groups = creditGroups([
      line("J.G. Jones", "Cover", "cover"),
      line("Geoff Johns", "Writer", "writer"),
      line("Nick J. Napolitano", "Other", "letterer"),
      line("Joe Bennett", "Artist", "penciler"),
    ]);
    expect(groups.map((group) => group.role)).toEqual([
      "Writer",
      "Artist",
      "Cover",
      "Other",
    ]);
    expect(groups[0]?.people).toEqual([{ name: "Geoff Johns", roles: "writer" }]);
    expect(creditLine({ name: "Brian Bolland", roles: "penciler, inker, cover" })).toBe(
      "Brian Bolland · penciler, inker, cover",
    );
  });

  it("leaves an empty group out rather than printing a heading with nothing under it", () => {
    const groups = creditGroups([line("Geoff Johns", "Writer", "writer")]);
    expect(groups).toHaveLength(1);
    expect(groups[0]?.role).toBe("Writer");
  });

  it("D95: gives a person their page's id, and leaves the index's strangers alone", () => {
    const groups = creditGroups(
      [
        line("Chuck Dixon", "Writer", "writer"),
        line("Bob Smith", "Artist", "inker"),
        line("Chuck Dixon", "Cover", "cover"),
      ],
      [
        creator("Chuck Dixon", 986512),
        // Credited twice under one name with two different pages: a link would have
        // to guess between them, so this name stays text.
        creator("Bob Smith", 12),
        creator("Bob Smith", 13),
        creator("Nobody Knows", null),
      ],
    );
    expect(groups.map((group) => group.role)).toEqual(["Writer", "Artist", "Cover"]);
    expect(groups[0]?.people).toEqual([
      { name: "Chuck Dixon", roles: "writer", canonicalId: 986512 },
    ]);
    expect(groups[1]?.people).toEqual([{ name: "Bob Smith", roles: "inker" }]);
    // The same person's second group carries the same address.
    expect(groups[2]?.people[0]?.canonicalId).toBe(986512);
    // No creators supplied: every line stays text, which is what an older caller gets.
    expect(creditGroups([line("Chuck Dixon", "Writer", "writer")])[0]?.people[0]).toEqual({
      name: "Chuck Dixon",
      roles: "writer",
    });
  });

  it("D95: a name the index cannot resolve is not a link", () => {
    const groups = creditGroups(
      [line("Scott Snyder", "Other", "write")],
      [creator("Scott Snyder", null)],
    );
    expect(groups[0]?.people[0]?.canonicalId).toBeUndefined();
  });

  it("names the editors as a count, not a paragraph", () => {
    expect(editingLabel(4)).toBe("Editing (4)");
    expect(editingLabel(1)).toBe("Editing (1)");
  });

  it("prints at most five collected editions and counts the rest", () => {
    const many = Array.from({ length: EDITION_ROWS + 5 }, (_, index) =>
      edition({ canonical_edition_id: index + 1 }),
    );
    const { shown, more } = editionRows(many);
    expect(shown).toHaveLength(EDITION_ROWS);
    expect(more).toBe(5);
    expect(moreEditionsLabel(more)).toBe("+5 more");
    // Three editions are three rows and no count.
    expect(editionRows(many.slice(0, 3))).toEqual({
      shown: many.slice(0, 3),
      more: 0,
    });
    expect(moreEditionsLabel(0)).toBe("");
  });

  it("prints an edition's display title and its pages in mono", () => {
    expect(editionTitle(edition({ display_title: "52 Vol. 1 · trade paperback" }))).toBe(
      "52 Vol. 1 · trade paperback",
    );
    expect(editionTitle(edition())).toBe("52");
    expect(editionPages(edition())).toBe("588 pp");
    expect(editionPages(edition({ page_count: null }))).toBe("");
    expect(editionPages(edition({ page_count: 1280.4 }))).toBe("1,280 pp");
  });

  it("caps the character chips at twelve and says how many there are", () => {
    expect(showAllCharacters(12, false)).toBeNull();
    expect(showAllCharacters(84, false)).toBe("Show all 84");
    expect(showAllCharacters(84, true)).toBe("Show fewer");
  });

  it("offers the fetch only with a ComicVine row, and a refetch once stored", () => {
    // Nothing to ask about: the schema gives every canonical issue a ComicVine id,
    // but a payload without one must draw no button at all.
    expect(fetchControl({ cv_issue_id: null })).toBeNull();
    expect(fetchControl({})).toBeNull();
    expect(fetchControl({ cv_issue_id: 89492 })).toEqual({
      label: "Fetch from ComicVine",
      overwrite: false,
    });
    // A page already stored is only worth a correction, and that path overwrites.
    expect(fetchControl({ cv_issue_id: 89492, page_stored: true })).toEqual({
      label: "Refetch anyway",
      overwrite: true,
    });
  });

  it("names the neighbour each arrow walks to", () => {
    expect(neighbourLabel("next", { number: "2" })).toBe("Next issue #2");
    expect(neighbourLabel("previous", { number: "52" })).toBe("Previous issue #52");
    // The first issue of a volume still draws its arrow, and says why it is dead.
    expect(neighbourLabel("previous", null)).toBe("No previous issue");
  });
});
