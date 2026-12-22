// Books: Browse, the Owned panel, one book's contents, and its kind.

import { request } from "./client";
import type { ReadsFetchPlan } from "./types";

export type EditionItem = {
  canonical_edition_id: number;
  name: string;
  number: string | null;
  year: number | null;
  page_count: number | null;
  is_collection: boolean;
  owned: boolean;
  shelf_issue_count: number;
  /** C2: the unique title the page prints, and its mono line. */
  display_title: string;
  subtitle: string;
  /** D8: every issue the book contains, shelf or not. */
  issue_count: number;
  /** D21: the kind word the row's badge prints ("Omnibus", "Trade", "Hardcover"). */
  kind_label: string;
  /** D37: the owner's jacket, else the book's first issue, else `null`. */
  cover_url: string | null;
};

export type EditionsPage = {
  total: number;
  page: number;
  page_size: number;
  items: EditionItem[];
};

export type OwnedEdition = {
  kind: "edition" | "custom";
  edition_id: number;
  display_title: string;
  subtitle: string | null;
  /** A word, never a code: "Trade", "Hardcover", "Collection", "Custom". */
  kind_label: string;
  issue_count: number;
  read_issues: number;
  cover: string | null;
  owned: boolean;
};

/** D8's Owned tab: the rows, plus the two numbers the page header states. */
export type OwnedEditions = {
  owned_total: number;
  shelf_total: number;
  custom_total: number;
  items: OwnedEdition[];
};

export type EditionContentIssue = {
  canonical_issue_id: number;
  number: string;
  issue_date: string | null;
  read: boolean;
  cover: string | null;
  /** D135: the same issue is already in another book the owner marked Owned. */
  owned_elsewhere?: boolean;
  /** D206: the issue's ComicVine id, and whether its CV page is not stored yet. */
  cv_issue_id?: number | null;
  needs_fetch?: boolean;
};

export type EditionContentGroup = {
  volume_name: string;
  /** D19: the volume page this label opens; `null` when the series has none. */
  cv_volume_id?: number | null;
  issues: EditionContentIssue[];
};

/** One book's issues, in reading order, grouped by the volume they came from. */
export type EditionContents = {
  kind: "edition" | "custom";
  edition_id: number;
  display_title: string;
  subtitle: string | null;
  kind_label: string;
  /** D21: the word behind the label (`omnibus`), so a picker can mark it. */
  kind_word: string | null;
  /** D21: the owner's word, or `null` while the book follows its own data. */
  kind_override: string | null;
  owned: boolean;
  issue_count: number;
  read_issues: number;
  /** D37: the cover the pane header draws, by the same chain as the rows. */
  cover_url: string | null;
  /** D206: how many of the book's issues have no stored CV page yet. */
  missing_cv: number;
  groups: EditionContentGroup[];
};

/** D21: one book's kind, as the tables state it. */
export type EditionKindState = {
  canonical_edition_id: number;
  /** The kind in force: the owner's word when there is one, else the derivation. */
  kind: string;
  /** The same word as the badge prints it: "Omnibus", "Hardcover", "Trade". */
  kind_label: string;
  /** The owner's word, or `null` while the book follows its own data. */
  kind_override: string | null;
};

/** D21: the kind words this library already uses, for a form's suggestions. */
export type EditionKindWords = { kinds: string[] };

export type OwnedState = {
  canonical_edition_id: number;
  owned: boolean;
};

export function fetchEditions(
  page: number,
  pageSize: number,
  q: string,
  collection: "all" | "only" | "exclude",
  editionId: number | null = null,
): Promise<EditionsPage> {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
    collection,
  });
  if (q.trim()) params.set("q", q.trim());
  // D36: one book, named by a `?ed=` link, so Browse can open it without a search.
  if (editionId !== null) params.set("edition_id", String(editionId));
  return request<EditionsPage>(`/editions?${params.toString()}`);
}

/** D8: the Owned panel and the header's two numbers, in one read. */
export function fetchOwnedEditions(): Promise<OwnedEditions> {
  return request<OwnedEditions>("/editions/owned");
}

/**
 * D8: one book's issues. Two id spaces, one shape — the page draws one list
 * whichever kind of book it is looking at.
 */
export function fetchEditionContents(
  kind: "edition" | "custom",
  editionId: number,
): Promise<EditionContents> {
  const path = kind === "custom" ? "user-editions" : "editions";
  return request<EditionContents>(`/${path}/${editionId}/contents`);
}

/**
 * D206: fetch the book's issues whose CV page is not stored yet, through the
 * fetch queue — the same plan shape as every fetch route: `planned_calls` is the
 * book's whole missing set, and `queued: false` carries the reason when it made none.
 */
export function fetchMissingInEdition(
  kind: "edition" | "custom",
  editionId: number,
): Promise<ReadsFetchPlan> {
  const path = kind === "custom" ? "user-editions" : "editions";
  return request<ReadsFetchPlan>(`/${path}/${editionId}/fetch-missing`, {
    method: "POST",
  });
}

/** D21: relabel one book in place — `null` hands it back to its own data. */
export function setEditionKind(
  editionId: number,
  kind: string | null,
): Promise<EditionKindState> {
  return request<EditionKindState>(`/editions/${editionId}/kind`, {
    method: "PUT",
    body: JSON.stringify({ kind }),
  });
}

export function fetchEditionKinds(): Promise<EditionKindWords> {
  return request<EditionKindWords>("/editions/kinds");
}

export function setEditionOwned(
  editionId: number,
  owned: boolean,
): Promise<OwnedState> {
  return request<OwnedState>(`/editions/${editionId}/owned`, {
    method: owned ? "PUT" : "DELETE",
  });
}
