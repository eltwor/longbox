// Reading lists: the lists, their entries, and D151/D157/D168's add flow.

import { request } from "./client";

export type ListSummary = {
  id: number;
  name: string;
  issue_count: number;
  created_at: string;
  /** D150: how many of `issue_count` are read — the master row's "3 / 12 read". */
  read_count: number;
};

export type ListIssue = {
  canonical_issue_id: number;
  series_name: string;
  issue_number: string;
  read: boolean;
  position: number;
  /** D150: ComicVine's volume id, which is what `#/volumes/<id>` addresses. */
  series_id: number | null;
  /**
   * D150: the issue's cover, or its volume's — a run row's thumbnail. D214: an entry
   * inside a book's block wears the book's own jacket when the owner set one, because
   * the server resolves it with the same expression History and the Editions page use —
   * one image for one book.
   */
  cover_url: string | null;
  /**
   * D210: the group this entry was filed under, or null for an ordinary entry. Two
   * consecutive entries of one group fold into one row whatever volumes they come from.
   */
  group_id: number | null;
  group_name: string | null;
  /**
   * D214: the book the entry's group was made from, when it was made from one — the id
   * `#/editions?ed=<id>` addresses. Absent for an entry outside a group and for a block
   * the reader named by hand, which are not books.
   */
  group_edition_id?: number | null;
};

/** D210: a named block inside a list — "Green Lantern Omnibus", "Batman: Murderer?". */
export type ListGroup = {
  id: number;
  name: string;
  issue_count: number;
  /** D214: the book this block was created from, or null for a hand-named block. */
  edition_id?: number | null;
};

export type ListDetail = {
  id: number;
  name: string;
  created_at: string;
  /** D210: the list's groups, so a pane can name a group a reorder has split. */
  groups: ListGroup[];
  issues: ListIssue[];
};

export type ListEntry = {
  list_id: number;
  canonical_issue_id: number;
  position: number;
};

/** What an append answers: the entry, and whether it was new. */
export type ListAdd = ListEntry & { created: boolean };

/**
 * D128: what a bulk add answers — the two numbers the modal's notice quotes.
 *
 * `positions` is not printed; it is the run's own record of the slots it took, so a page
 * (or a test) can see that a range landed consecutively.
 */
export type ListBulk = {
  list_id: number;
  added: number;
  skipped: number;
  positions: number[];
};

/** One row of the reading-list picker (D16). */
export type IssueChoice = {
  canonical_issue_id: number;
  series_name: string;
  /**
   * D128: the series the row belongs to, so the picker can group its results by volume
   * and offer that group's "Add all" and range controls. `null` is a row with no series
   * row behind it — grouped under its printed name, with no bulk control to press.
   */
  canonical_series_id: number | null;
  issue_number: string;
  year: string | null;
  cover_url: string | null;
  read: boolean;
};

export function fetchLists(): Promise<ListSummary[]> {
  return request<ListSummary[]>("/lists");
}

/** P4: the one issue an Up Next list row prints — bounded fields only. */
export type ListPreviewIssue = {
  canonical_issue_id: number;
  series_name: string;
  issue_number: string;
  cover_url: string | null;
};

/**
 * P4: one Up Next reading-list row — the summary's counts plus the first
 * unread issue in stored position order, null when caught up or empty.
 * No created_at, no groups, no issue bodies: the payload stays bounded.
 */
export type ListPreview = {
  id: number;
  name: string;
  issue_count: number;
  read_count: number;
  first_unread: ListPreviewIssue | null;
};

/**
 * P4: Up Next's whole reading-lists section in one read — the first six
 * lists in server order with counts and first unread, instead of GET /lists
 * plus one detail per unfinished list.
 */
export function fetchListPreviews(): Promise<ListPreview[]> {
  return request<ListPreview[]>("/lists/previews");
}

/** D150: the detail pane's overflow menu. Same two refusals as a create. */
export function renameList(listId: number, name: string): Promise<ListSummary> {
  return request<ListSummary>(`/lists/${listId}`, {
    method: "PATCH",
    body: JSON.stringify({ name }),
  });
}

export function createList(name: string): Promise<ListSummary> {
  return request<ListSummary>("/lists", {
    method: "POST",
    body: JSON.stringify({ name }),
  });
}

export function fetchList(listId: number): Promise<ListDetail> {
  return request<ListDetail>(`/lists/${listId}`);
}

export function deleteList(listId: number): Promise<void> {
  return request<void>(`/lists/${listId}`, { method: "DELETE" });
}

/**
 * Append an issue to a reading list, at the next position.
 *
 * The server answers 201 for a new entry and 200 for one the list already held —
 * a re-add is not an error and does not move the entry. Either way the position
 * is the answer, so the page can say where the issue now sits.
 */
export async function addIssueToList(
  listId: number,
  issueId: number,
): Promise<ListAdd> {
  const seen = { status: 0 };
  const entry = await request<ListEntry>(
    `/lists/${listId}/issues`,
    {
      method: "POST",
      body: JSON.stringify({ canonical_issue_id: issueId }),
    },
    seen,
  );
  return { ...entry, created: seen.status === 201 };
}

/**
 * P6: append a hand-picked selection in ONE request.
 *
 * The server validates every id in bulk before writing anything — an unknown id
 * refuses the whole selection — skips what the list already holds, counts a
 * repeat inside the request once, and appends the rest in the selection's own
 * order at contiguous positions. The answer's `added`/`skipped` are the numbers
 * the notice prints, exactly as the series and book routes state them.
 */
export function addIssuesToList(
  listId: number,
  issueIds: number[],
): Promise<ListBulk> {
  return request<ListBulk>(`/lists/${listId}/issues/batch`, {
    method: "POST",
    body: JSON.stringify({ canonical_issue_ids: issueIds }),
  });
}

/**
 * P6: remove a multi-entry selection in ONE request.
 *
 * Atomic like the add: an id the list does not hold refuses the whole removal
 * and nothing partial is deleted. The server deletes the set together and
 * compacts the positions and prunes the emptied groups once, under one lock.
 */
export function removeIssuesFromList(
  listId: number,
  issueIds: number[],
): Promise<void> {
  return request<void>(`/lists/${listId}/issues/batch`, {
    method: "DELETE",
    body: JSON.stringify({ canonical_issue_ids: issueIds }),
  });
}

/**
 * D151: step 1 of the add flow — the shelf's volumes, by NAME, with this list's holdings.
 *
 * Not an issue search: the owner typed "Batman" and got #52 and "Absolute Batman", which
 * is an issue search answering a question about volumes. `in_list` is how many of the
 * volume's issues the list already holds, which is what the row's badge states.
 */
export type ListCandidate = {
  canonical_series_id: number;
  cv_volume_id: number;
  name: string;
  start_year: number | null;
  cover_url: string | null;
  issue_count: number;
  read_count: number;
  in_list: number;
};

/**
 * D157: a volume ComicVine knows and this shelf does not hold.
 *
 * It has no `canonical_series_id`: nothing local addresses its run until its issues are
 * fetched (and paired to a GCD series). `on_shelf` is the row's label and is always
 * false here — a volume on the shelf is answered by the `shelf` group.
 */
export type CatalogueVolume = {
  cv_volume_id: number;
  name: string;
  start_year: number | null;
  publisher: string | null;
  issue_count: number | null;
  cover_url: string | null;
  on_shelf: boolean;
};

/**
 * D168: a book the shelf holds part of — the answer to an arc that spans volumes.
 *
 * A volume row cannot be the answer to "Superman: Up, Up and Away": its eight issues run
 * through Action Comics *and* Superman, so adding it is one click per issue. `volume_count`
 * is what says the row spans them; `issue_count` is how many the Add button would append
 * and `in_list` how many of those this list already holds.
 */
export type ListEdition = {
  edition_id: number;
  name: string;
  subtitle: string | null;
  kind_label: string;
  issue_count: number;
  volume_count: number;
  in_list: number;
  cover_url: string | null;
};

/**
 * D157/D168: step 1's answer — the shelf's volumes, the shelf's books, then the catalogue's.
 *
 * `editions` is local data, so it is present for an empty query too; only `catalogue`
 * costs a ComicVine call, and only a non-empty term asks for it.
 */
export type ListCandidateGroups = {
  shelf: ListCandidate[];
  editions: ListEdition[];
  catalogue: CatalogueVolume[];
};

/**
 * D157: step 1's two groups.
 *
 * An empty query answers the shelf alone and never calls ComicVine; a query also asks
 * the catalogue, which is one real API call the server pays for out of the rolling hour
 * and caps at twenty rows. A catalogue row is not addable as it stands — it needs
 * `fetchVolumeIssues` first, which is what the row's own button does.
 */
export function fetchListCandidates(
  listId: number,
  query = "",
): Promise<ListCandidateGroups> {
  const search = query.trim() ? `?q=${encodeURIComponent(query.trim())}` : "";
  return request<ListCandidateGroups>(`/lists/${listId}/candidates${search}`);
}

/** D151: one pill in step 2's Pick — the number, the year, and two states. */
export type ListPickIssue = {
  canonical_issue_id: number;
  issue_number: string;
  year: string | null;
  read: boolean;
  in_list: boolean;
};

export function fetchListSeriesIssues(
  listId: number,
  seriesId: number,
): Promise<ListPickIssue[]> {
  return request<ListPickIssue[]>(`/lists/${listId}/series/${seriesId}/issues`);
}

/**
 * D128: append a whole series' run, in the order its issue list prints.
 *
 * Local and idempotent: a second call adds 0 and skips every issue, like the single
 * add's 200 said as a count.
 */
export function addSeriesToList(
  listId: number,
  seriesId: number,
): Promise<ListBulk> {
  return request<ListBulk>(`/lists/${listId}/series/${seriesId}/all`, {
    method: "POST",
  });
}

/**
 * D128: append "#a to #b" of one series; an empty `to` is just that one issue.
 *
 * The numbers are the printed ones and they resolve against the series' own run, so a
 * reversed range is a range written the other way round rather than an error.
 */
/**
 * D168: append a whole book — every issue it reprints, across every volume.
 *
 * The expansion is the server's: the same contents the edition page draws, flattened in
 * reading order, so an eight-issue arc across two volumes lands as one contiguous block
 * and the pane draws it as the runs it is. Idempotent like the series routes — a second
 * call answers `added: 0` and skips every issue.
 */
export function addEditionToList(
  listId: number,
  editionId: number,
): Promise<ListBulk> {
  return request<ListBulk>(`/lists/${listId}/editions/${editionId}/all`, {
    method: "POST",
  });
}

export function addSeriesRangeToList(
  listId: number,
  seriesId: number,
  from: string,
  to: string,
): Promise<ListBulk> {
  return request<ListBulk>(`/lists/${listId}/series/${seriesId}/range`, {
    method: "POST",
    body: JSON.stringify({ from, to: to.trim() ? to.trim() : null }),
  });
}

/**
 * D139: rewrite a reading list's order, and answer the order it now holds.
 *
 * The array is the list *entirely* — every id it holds, each once, in the order to
 * print them — because that is the only shape the server can check: a set that does not
 * match what the list holds is a 400 naming the difference, not a partial rewrite. The
 * answer is the list as the rows now stand, so a page never counts positions itself.
 */
export function reorderList(
  listId: number,
  canonicalIssueIds: number[],
): Promise<ListDetail> {
  return request<ListDetail>(`/lists/${listId}/order`, {
    method: "PUT",
    body: JSON.stringify({ canonical_issue_ids: canonicalIssueIds }),
  });
}

export function removeIssueFromList(
  listId: number,
  issueId: number,
): Promise<void> {
  return request<void>(`/lists/${listId}/issues/${issueId}`, {
    method: "DELETE",
  });
}

/**
 * D210: open a named block over these entries, and answer the list.
 *
 * The entries keep their positions — a group is a label, not a reorder — and each is
 * filed under the new group. An entry already in another group is a 409 naming it, and
 * a name this list already uses is a 409 too: two blocks with one name are one block the
 * reader cannot tell apart.
 */
export function createListGroup(
  listId: number,
  name: string,
  canonicalIssueIds: number[],
): Promise<ListDetail> {
  return request<ListDetail>(`/lists/${listId}/groups`, {
    method: "POST",
    body: JSON.stringify({ name, canonical_issue_ids: canonicalIssueIds }),
  });
}

/** D210: rename a block. The entries never move. */
export function renameListGroup(
  listId: number,
  groupId: number,
  name: string,
): Promise<ListDetail> {
  return request<ListDetail>(`/lists/${listId}/groups/${groupId}`, {
    method: "PATCH",
    body: JSON.stringify({ name }),
  });
}

/**
 * D210: file these entries under a group, or take them out with `null`.
 *
 * Ungrouping is how one issue leaves a book: the entry stays on the list at its position
 * and the group keeps what is left.
 */
export function moveListGroupMembers(
  listId: number,
  groupId: number | null,
  canonicalIssueIds: number[],
): Promise<ListDetail> {
  return request<ListDetail>(`/lists/${listId}/groups/members`, {
    method: "PUT",
    body: JSON.stringify({
      group_id: groupId,
      canonical_issue_ids: canonicalIssueIds,
    }),
  });
}

/** D210: delete a block, keeping every entry it held. */
export function deleteListGroup(
  listId: number,
  groupId: number,
): Promise<ListDetail> {
  return request<ListDetail>(`/lists/${listId}/groups/${groupId}`, {
    method: "DELETE",
  });
}
