// M24/D79: the owner's own books, and the fork that makes one from a derived book.

import { request } from "./client";

export type UserEditionSummary = {
  id: number;
  name: string;
  format: string | null;
  owned: boolean;
  issue_count: number;
  created_at: string;
};

export type UserEditionIssue = {
  canonical_issue_id: number;
  series_name: string;
  issue_number: string;
  position: number;
};

export type UserEditionDetail = {
  id: number;
  name: string;
  format: string | null;
  owned: boolean;
  issues: UserEditionIssue[];
};

export type UserEditionEntry = {
  user_edition_id: number;
  canonical_issue_id: number;
  position: number;
};

export type UserEditionOwnedState = {
  user_edition_id: number;
  owned: boolean;
};

export function fetchUserEditions(): Promise<UserEditionSummary[]> {
  return request<UserEditionSummary[]>("/user-editions");
}

export function createUserEdition(
  name: string,
  format: string,
): Promise<UserEditionSummary> {
  return request<UserEditionSummary>("/user-editions", {
    method: "POST",
    body: JSON.stringify({ name, format: format.trim() || null }),
  });
}

export function fetchUserEdition(id: number): Promise<UserEditionDetail> {
  return request<UserEditionDetail>(`/user-editions/${id}`);
}

export function updateUserEdition(
  id: number,
  patch: { name?: string; format?: string | null },
): Promise<UserEditionSummary> {
  return request<UserEditionSummary>(`/user-editions/${id}`, {
    method: "PUT",
    body: JSON.stringify(patch),
  });
}

export function deleteUserEdition(id: number): Promise<void> {
  return request<void>(`/user-editions/${id}`, { method: "DELETE" });
}

export function setUserEditionOwned(
  id: number,
  owned: boolean,
): Promise<UserEditionOwnedState> {
  return request<UserEditionOwnedState>(`/user-editions/${id}/owned`, {
    method: "PUT",
    body: JSON.stringify({ owned }),
  });
}

export function addIssueToUserEdition(
  id: number,
  issueId: number,
): Promise<UserEditionEntry> {
  return request<UserEditionEntry>(`/user-editions/${id}/issues`, {
    method: "POST",
    body: JSON.stringify({ canonical_issue_id: issueId }),
  });
}

/** D79: several issues, one request — the picker's multi-select. */
export type UserEditionBatch = {
  user_edition_id: number;
  added: number[];
  skipped: number[];
};

export function addIssuesToUserEdition(
  id: number,
  issueIds: number[],
): Promise<UserEditionBatch> {
  return request<UserEditionBatch>(`/user-editions/${id}/issues/batch`, {
    method: "POST",
    body: JSON.stringify({ canonical_issue_ids: issueIds }),
  });
}

/**
 * D79: edit a derived book — copy it into the owner's own book, then apply the edit.
 *
 * `edition_issue` is derived and a rebuild rewrites it, so the first add or remove
 * forks: the server copies name, kind, cover and every issue in one transaction and
 * applies `add`/`remove` to the copy. The answer is the copy, so the page can select
 * it; a book that already has a fork hands back that fork with the edit applied.
 */
export function forkEdition(
  editionId: number,
  change: { add?: number[]; remove?: number[] },
): Promise<UserEditionDetail> {
  return request<UserEditionDetail>(`/editions/${editionId}/fork`, {
    method: "POST",
    body: JSON.stringify({
      add: change.add ?? [],
      remove: change.remove ?? [],
    }),
  });
}

export function removeIssueFromUserEdition(
  id: number,
  issueId: number,
): Promise<void> {
  return request<void>(`/user-editions/${id}/issues/${issueId}`, {
    method: "DELETE",
  });
}
