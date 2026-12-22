// D5: the characters index, one character, and the pairs they share.

import { request } from "./client";
import type { VolumeFetchPlan } from "./types";

export type CharacterItem = {
  canonical_character_id: number;
  name: string;
  disambiguation: string | null;
  year_first_published: number | null;
  matched_alias: string | null;
  catalog_issues: number;
  owned_issues: number;
  read_issues: number;
  /** D5: the shelf holds at least one issue of this character. */
  on_shelf: boolean;
};

export type CharacterPage = {
  total: number;
  page: number;
  page_size: number;
  items: CharacterItem[];
  /** D5: every match, split by whether the shelf holds any of it. */
  shelf_total: number;
  catalog_total: number;
};

/** The scope a search may ask for: what you own, what you do not, or both. */
export type CharacterScope = "all" | "shelf" | "catalog";

/** One card on the Characters landing. */
export type CharacterPortrait = {
  canonical_character_id: number;
  name: string;
  disambiguation: string | null;
  cover_url: string | null;
  read_issues: number;
  owned_issues: number;
};

export type MostReadData = {
  total: number;
  characters_read: number;
  characters_on_shelf: number;
  items: CharacterPortrait[];
};

/** One issue inside a grouped volume row (D5, pattern 4). */
export type CharacterVolumeIssue = {
  number: string;
  read: boolean;
  on_shelf: boolean;
  /** D19: the shelf's issue this chip opens; `null` when there is no page. */
  canonical_issue_id?: number | null;
  /**
   * D187: the story the appearance was credited for, so a chip can say which story
   * it was — null on a ComicVine credit and on a single-content-story issue.
   */
  story_id?: number | null;
  story_title?: string | null;
};

/** D5: one volume with the issues a character appears in. */
export type CharacterVolumeGroup = {
  series_id: number;
  name: string;
  year: number | null;
  cover_url: string | null;
  issue_count: number;
  read_count: number;
  on_shelf: boolean;
  /** D19: the volume page this row's name opens; `null` when it has none. */
  cv_volume_id?: number | null;
  issues: CharacterVolumeIssue[];
};

export type VolumeTotals = {
  issues: number;
  volumes: number;
};

/** The grouped result list, for one character or for a pair. */
export type CharacterVolumes = {
  scope: "all" | "shelf";
  a: CharacterRef;
  b: CharacterRef | null;
  total_issues: number;
  total_volumes: number;
  shelf: VolumeTotals;
  appearances: VolumeTotals;
  groups: CharacterVolumeGroup[];
};

export type ShelfCoverage = {
  indexed_shelf_issues: number;
  total_shelf_issues: number;
};

export type CharacterDetail = {
  /** D103: the portrait's colour, `H S% L%`, or null for no portrait/tint. */
  tint?: string | null;
  canonical_character_id: number;
  name: string;
  disambiguation: string | null;
  year_first_published: number | null;
  cv_character_id: number | null;
  gcd_character_id: number | null;
  aliases: string[];
  catalog_issues: number;
  owned_issues: number;
  read_issues: number;
  shelf_coverage: ShelfCoverage;
  // D40: the portrait from the character's ComicVine row, or null until a run has
  // fetched it — the header draws a monogram then rather than an empty box.
  cover_url?: string | null;
};

export type CharacterIssue = {
  gcd_issue_id: number;
  series_name: string;
  issue_number: string;
  source: string;
  owned: boolean;
  read: boolean;
  canonical_issue_id: number | null;
};

export type CharacterIssuesPage = {
  total: number;
  page: number;
  page_size: number;
  items: CharacterIssue[];
};

export type CharacterRef = {
  id: number;
  name: string;
};

export type CoOccurrencePage = {
  a: CharacterRef;
  b: CharacterRef;
  total: number;
  page: number;
  page_size: number;
  items: CharacterIssue[];
};

export function fetchCharacters(
  q: string,
  page: number,
  pageSize: number,
  scope: CharacterScope = "all",
): Promise<CharacterPage> {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
    scope,
  });
  if (q.trim()) params.set("q", q.trim());
  return request<CharacterPage>(`/characters?${params.toString()}`);
}

export function fetchCharacter(id: number): Promise<CharacterDetail> {
  return request<CharacterDetail>(`/characters/${id}`);
}

/**
 * D41: one budgeted ComicVine call for this character's portrait.
 *
 * The same `FetchPlan` shape every fetch here answers with: `queued: false` and a
 * reason when nothing was asked for ("already imaged", "this character has no
 * ComicVine row to ask", a full rolling hour), so the page shows the reason rather
 * than failing.
 */
export function fetchCharacterImage(id: number): Promise<VolumeFetchPlan> {
  return request<VolumeFetchPlan>(`/characters/${id}/fetch-image`, {
    method: "POST",
  });
}

/** The landing's grid: characters this shelf has read most of. */
export function fetchMostRead(limit = 24, offset = 0): Promise<MostReadData> {
  return request<MostReadData>(`/characters/most-read?limit=${limit}&offset=${offset}`);
}

/** One character's issues, grouped by volume. */
export function fetchCharacterVolumes(
  id: number,
  scope: "all" | "shelf" = "shelf",
): Promise<CharacterVolumes> {
  return request<CharacterVolumes>(`/characters/${id}/volumes?scope=${scope}`);
}

/** The issues two characters share, grouped by volume. */
export function fetchPairVolumes(
  a: number,
  b: number,
  scope: "all" | "shelf" = "shelf",
): Promise<CharacterVolumes> {
  return request<CharacterVolumes>(
    `/characters/co-occur/volumes?a=${a}&b=${b}&scope=${scope}`,
  );
}

export function fetchCharacterIssues(
  id: number,
  page: number,
  pageSize: number,
  scope: "all" | "shelf",
): Promise<CharacterIssuesPage> {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
    scope,
  });
  return request<CharacterIssuesPage>(
    `/characters/${id}/issues?${params.toString()}`,
  );
}

export function fetchCoOccurrence(
  a: number,
  b: number,
  page: number,
  pageSize: number,
): Promise<CoOccurrencePage> {
  const params = new URLSearchParams({
    a: String(a),
    b: String(b),
    page: String(page),
    page_size: String(pageSize),
  });
  return request<CoOccurrencePage>(`/characters/co-occur?${params.toString()}`);
}
