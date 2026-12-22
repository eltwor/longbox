// One issue's page, and D87's fetch for it.

import { request } from "./client";
import type { VolumeFetchPlan } from "./types";

export type IssueCharacter = {
  /**
   * D68: null when the issue's own story text names somebody the index cannot
   * resolve. The name still prints; there is nothing to open.
   */
  canonical_character_id: number | null;
  name: string;
  disambiguation: string | null;
  source: string;
  /** D68: cameo, villain, featured, guest, supporting, antagonist — or null. */
  role?: string | null;
  /** D68: GCD said the character is never named on the page ("cameo, unnamed"). */
  unnamed?: boolean;
  /**
   * D187: the story this credit came from — Jason Todd is in 52 #8 because of
   * "History of the DCU: Part 7". Null on a ComicVine credit and on an issue whose
   * stories carry a single content story, where the label would say nothing.
   */
  story_id?: number | null;
  story_title?: string | null;
};

export type IssueCreator = {
  cv_person_id: number;
  name: string;
  role: string;
  canonical_creator_id: number | null;
};

export type IssueEdition = {
  canonical_edition_id: number;
  name: string;
  number: string | null;
  year: number | null;
  page_count: number | null;
  is_collection: boolean;
  owned: boolean;
  shelf_issue_count: number;
  /** D37: the owner's jacket, else the book's first issue, else `null`. */
  cover_url: string | null;
  /** C2's name and mono subtitle, as every other edition row prints them. */
  display_title?: string | null;
  subtitle?: string | null;
};

/** One person in one of pattern 7's groups, with the roles they held there. */
export type IssueCreditLine = {
  name: string;
  group: string;
  roles: string;
};

/** The issue before or after this one, in the volume's own reading order. */
export type IssueNeighbour = {
  canonical_issue_id: number;
  number: string;
};

export type IssueDetail = {
  canonical_issue_id: number;
  canonical_series_id: number | null;
  series_name: string;
  issue_number: string;
  title: string;
  cover_date: string | null;
  store_date: string | null;
  cover_url: string | null;
  read: boolean;
  read_at: string | null;
  on_shelf: boolean;
  /** D135: an owned collection reprints this issue, so the header says "Owned". */
  owned?: boolean;
  /** D14: the issue's own short copy, or `null` when no page has been fetched. */
  summary?: string | null;
  /** D87: the ComicVine issue this page can fetch, and whether it already has. */
  cv_issue_id?: number | null;
  page_stored?: boolean;
  /** The volume page's address, so the page can offer "Open the volume". */
  cv_volume_id?: number | null;
  /** D121: this issue has a GCD identity, so it is not "CV only". */
  gcd_linked?: boolean;
  prev?: IssueNeighbour | null;
  next?: IssueNeighbour | null;
  characters: IssueCharacter[];
  creators: IssueCreator[];
  editions: IssueEdition[];
  /** The same credits folded for the two columns, and the editors behind them. */
  credits?: IssueCreditLine[];
  editing?: string[];
  creator_total?: number;
  /**
   * D103: the page's `--tint`, which is the issue's *volume's* colour — an issue has
   * no cover colour of its own to compute. Null falls back to the accent.
   */
  tint?: string | null;
};

/**
 * D87: this issue's own ComicVine page — its cover, cast and copy, in one call.
 *
 * `overwrite` is the page's "Refetch anyway": the stored deck and description are
 * replaced and the cast is re-read, so a first pass that half-filled it is corrected.
 * `queued: false` carries the reason it made none, the shape every fetch answers with.
 */
export function fetchIssuePage(
  canonicalIssueId: number,
  overwrite = false,
): Promise<VolumeFetchPlan> {
  const query = overwrite ? "?overwrite=true" : "";
  return request<VolumeFetchPlan>(`/issues/${canonicalIssueId}/fetch${query}`, {
    method: "POST",
  });
}

export function fetchIssueDetail(issueId: number): Promise<IssueDetail> {
  return request<IssueDetail>(`/issues/${issueId}/detail`);
}

/**
 * D217: what one issue's pair answers.
 *
 * `paired` is read back from the projection rather than echoed, and `changed` is false
 * on the second identical call — the idempotence every pairing route here has.
 * `replaced` is the owner's re-pair: naming a different GCD issue repoints the one row
 * the crosswalk keeps, rather than adding a second.
 */
export type IssuePair = {
  canonical_issue_id: number;
  gcd_issue_id: number;
  paired: boolean;
  changed: boolean;
  replaced: boolean;
  /** The series and the number, so the toast never prints an id. */
  gcd_series_name: string;
  gcd_issue_number: string;
};

/**
 * D217: pair THIS issue to a GCD issue, by the id the owner pasted.
 *
 * Local dump only — the server validates the GCD issue and writes the crosswalk row, so
 * no ComicVine request is made and the issue's page learns its identity the ordinary way.
 */
export function pairIssueWithGcd(
  canonicalIssueId: number,
  gcdIssueId: number,
): Promise<IssuePair> {
  return request<IssuePair>(`/issues/${canonicalIssueId}/pair-gcd`, {
    method: "POST",
    body: JSON.stringify({ gcd_issue_id: gcdIssueId }),
  });
}
