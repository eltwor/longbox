/**
 * The rules the issue page applies, as pure functions.
 *
 * The page fetches one payload and renders it; everything that decides *what* it
 * renders — the header's meta line, which twelve character chips come first, how
 * many editions are rows and how many are a count — lives here, where it can be
 * tested without a server.
 *
 * DESIGN.md is the reason several of these exist at all: every count is pluralised
 * by one helper, a list longer than twelve chips gets "Show all N" (pattern 8) and
 * a person's roles follow their name in dim text (pattern 7).
 */

import type {
  IssueCreator,
  IssueCreditLine,
  IssueDetail,
  IssueEdition,
} from "../api";
import { thousands } from "./text";
import { CHIP_CAP, CREDIT_GROUPS } from "./volume";

/** The collected-edition rows the page prints before it counts the rest. */
export const EDITION_ROWS = 5;

/** "Codename · DC, unspecified" — hover text, never a column (pattern 12). */
export type CharacterChip = { name: string; title: string };

/**
 * The character chips, name only.
 *
 * A disambiguation exists because two people share a name, which is the reader's
 * problem only when they ask: the chip says the name and the hover text says which
 * of them it is, so 84 chips stay scannable.
 */
/**
 * D68: the role the issue's own story text gave a character, and whether GCD said
 * they are never named on the page — "cameo · unnamed". Null when the source said
 * nothing, which is most of the catalogue.
 */
export function roleTag(character: {
  role?: string | null;
  unnamed?: boolean;
}): string | null {
  const parts: string[] = [];
  if (character.role) parts.push(character.role);
  if (character.unnamed) parts.push("unnamed");
  return parts.length ? parts.join(" · ") : null;
}

/**
 * D114: which character names have a page, and which do not.
 *
 * The same rule D95 gave the credits: a name is a link only when *every* row under it
 * resolved to one and the same canonical id. An issue's cast dedupes by id but two
 * different people can share a name, and a link that guessed between them would open
 * the wrong page — so a name that maps to no id, or to more than one, stays text.
 */
export function characterIds(
  characters: { name: string; canonical_character_id: number | null }[],
): Map<string, number> {
  const seen = new Map<string, Set<number | null>>();
  for (const character of characters) {
    const ids = seen.get(character.name) ?? new Set<number | null>();
    ids.add(character.canonical_character_id);
    seen.set(character.name, ids);
  }
  const resolved = new Map<string, number>();
  for (const [name, ids] of seen) {
    const only = [...ids];
    if (only.length === 1 && only[0] !== null) resolved.set(name, only[0] as number);
  }
  return resolved;
}

export function characterChips(
  characters: { name: string; disambiguation: string | null }[],
): CharacterChip[] {
  return characters.map((character) => ({
    name: character.name,
    title: character.disambiguation
      ? `${character.name} · ${character.disambiguation}`
      : character.name,
  }));
}

/**
 * The one date the issue hero prints: the store date when there is one, else the
 * cover date, else "unknown" — bare, with no label and no second date (D170).
 */
export function datesLine(detail: IssueDetail): string {
  return detail.store_date || detail.cover_date || "unknown";
}

/**
 * D95: which credit names have a creator page, and which do not.
 *
 * A folded credit line carries a name and the roles it held, and nothing else — the
 * server folds it per ComicVine person and the page has no backend change to make —
 * so the id comes from `detail.creators`, which names the same people with their
 * canonical id. A name is only a link when *every* person credited under it resolved
 * to one and the same id: two ComicVine people can share a name on one issue, and a
 * link that guessed between them would open the wrong page. A name that maps to no
 * id, or to more than one, stays text.
 */
export function creatorIds(creators: IssueCreator[]): Map<string, number> {
  const seen = new Map<string, Set<number | null>>();
  for (const creator of creators) {
    const ids = seen.get(creator.name) ?? new Set<number | null>();
    ids.add(creator.canonical_creator_id);
    seen.set(creator.name, ids);
  }
  const resolved = new Map<string, number>();
  for (const [name, ids] of seen) {
    const only = [...ids];
    if (only.length === 1 && only[0] !== null) resolved.set(name, only[0] as number);
  }
  return resolved;
}

/**
 * Pattern 7's groups, in its order, from the server's already-folded lines.
 *
 * `canonicalId` is present only when the person has a creator page (`creatorIds`), so
 * the block can print a link for the people the index knows and plain text for the
 * rest.
 */
export function creditGroups(
  credits: IssueCreditLine[],
  creators: IssueCreator[] = [],
): {
  role: string;
  people: { name: string; roles: string; canonicalId?: number }[];
}[] {
  const ids = creatorIds(creators);
  return CREDIT_GROUPS.map((role) => ({
    role,
    people: credits
      .filter((line) => line.group === role)
      .map((line) => {
        const canonicalId = ids.get(line.name);
        return canonicalId === undefined
          ? { name: line.name, roles: line.roles }
          : { name: line.name, roles: line.roles, canonicalId };
      }),
  })).filter((group) => group.people.length > 0);
}

/** "Brian Bolland · penciler, inker, cover" — the one line a person gets. */
export function creditLine(line: { name: string; roles: string }): string {
  return line.roles ? `${line.name} · ${line.roles}` : line.name;
}

/** "Editing (4)": the disclosure that keeps editors off the page until asked. */
export function editingLabel(count: number): string {
  return `Editing (${count})`;
}

/**
 * The collected editions: at most five rows, and a count for the rest.
 *
 * Five is the page's own limit — "Collected in" is a footnote to the issue, not a
 * second page — so the sixth edition is a number rather than a row.
 */
export function editionRows(editions: IssueEdition[]): {
  shown: IssueEdition[];
  more: number;
} {
  return {
    shown: editions.slice(0, EDITION_ROWS),
    more: Math.max(0, editions.length - EDITION_ROWS),
  };
}

/** An edition's name as C2 prints it, falling back to what GCD called it. */
export function editionTitle(edition: IssueEdition): string {
  return edition.display_title || edition.name;
}

/** "588 pp" in mono, or nothing at all when the page count is unknown. */
export function editionPages(edition: IssueEdition): string {
  if (edition.page_count === null) return "";
  return `${thousands(Math.round(edition.page_count))} pp`;
}

/** "+5 more editions" under the five rows. */
export function moreEditionsLabel(more: number): string {
  return more > 0 ? `+${thousands(more)} more` : "";
}

/** "Show all 84 characters" once the list is longer than the twelve (pattern 8). */
export function showAllCharacters(total: number, expanded: boolean): string | null {
  if (total <= CHIP_CAP && !expanded) return null;
  return expanded ? "Show fewer" : `Show all ${thousands(total)}`;
}

/**
 * D87: the fetch control's label, or `null` when there is nothing to ask about.
 *
 * The rule is the milestone's: a page with no `cv_issue_id` has no button at all —
 * there is no ComicVine row behind it — and a page whose issue page is already
 * stored offers **"Refetch anyway"** instead of the plain fetch, because the only
 * useful thing left to do is to correct it.
 */
export type FetchControl = { label: string; overwrite: boolean };

export function fetchControl(detail: {
  cv_issue_id?: number | null;
  page_stored?: boolean;
}): FetchControl | null {
  if (!detail.cv_issue_id) return null;
  return detail.page_stored
    ? { label: "Refetch anyway", overwrite: true }
    : { label: "Fetch from ComicVine", overwrite: false };
}

/** The two arrows under the cover: "Previous issue #1", "Next issue #3". */
export function neighbourLabel(
  direction: "previous" | "next",
  neighbour: { number: string } | null | undefined,
): string {
  return neighbour
    ? `${direction === "previous" ? "Previous" : "Next"} issue #${neighbour.number}`
    : `No ${direction} issue`;
}
