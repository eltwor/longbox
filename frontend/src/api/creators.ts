// D7: the creators index, one creator, and their volumes and issues.

import { request } from "./client";

export type CreatorRole = {
  role: string;
  catalog_issues: number;
  owned_issues: number;
};

export type CreatorItem = {
  canonical_creator_id: number;
  name: string;
  matched_alias: string | null;
  cv_person_id: number | null;
  gcd_creator_id: number | null;
  roles: CreatorRole[];
  owned_issues: number;
  read_issues: number;
  favourite: boolean;
  /** D7: the pattern 7 groups this person works in, so a row prints its letters. */
  groups?: string[];
};

export type CreatorPage = {
  total: number;
  page: number;
  page_size: number;
  items: CreatorItem[];
};

export type CreatorDetail = {
  canonical_creator_id: number;
  name: string;
  aliases: string[];
  cv_person_id: number | null;
  gcd_creator_id: number | null;
  roles: CreatorRole[];
  catalog_issues: number;
  owned_issues: number;
  read_issues: number;
  favourite: boolean;
};

export type CreatorIssue = {
  gcd_issue_id: number;
  series_name: string;
  issue_number: string;
  roles: string[];
  source: string;
  owned: boolean;
  read: boolean;
  canonical_issue_id: number | null;
};

export type CreatorIssuesPage = {
  total: number;
  page: number;
  page_size: number;
  items: CreatorIssue[];
};

/** D7's detail pane: the issues he worked on, grouped by volume and by role. */
export type CreatorVolumeIssue = {
  number: string;
  read: boolean;
  on_shelf: boolean;
  canonical_issue_id: number | null;
};

export type CreatorRoleRun = {
  role: string;
  issues: CreatorVolumeIssue[];
};

export type CreatorVolumeGroup = {
  series_id: number;
  name: string;
  year: number | null;
  cover_url: string | null;
  issue_count: number;
  read_count: number;
  on_shelf: boolean;
  /** D19: the volume page this row's name opens; `null` when it has none. */
  cv_volume_id?: number | null;
  runs: CreatorRoleRun[];
};

export type CreatorVolumes = {
  canonical_creator_id: number;
  name: string;
  total_issues: number;
  total_read: number;
  total_volumes: number;
  groups: CreatorVolumeGroup[];
};

export type CreatorFavouriteState = {
  canonical_creator_id: number;
  favourite: boolean;
};

export function fetchCreators(
  q: string,
  page: number,
  pageSize: number,
): Promise<CreatorPage> {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
  });
  if (q.trim()) params.set("q", q.trim());
  return request<CreatorPage>(`/creators?${params.toString()}`);
}

/** D7's master list: read-first, filtered by tab and by the three toggles. */
export type CreatorIndexParams = {
  q?: string;
  group?: "all" | "writer" | "artist" | "cover";
  creative?: boolean;
  readOnly?: boolean;
  favourites?: boolean;
  limit?: number;
};

export function fetchCreatorIndex(
  { q = "", group = "all", creative = true, readOnly = true, favourites = false, limit = 50 }: CreatorIndexParams = {},
): Promise<CreatorPage> {
  const params = new URLSearchParams({
    sort: "read",
    group,
    page_size: String(limit),
    // Sent even when false: a request's filters are readable in the network log
    // and in a test's trace, which an absent parameter is not.
    creative: String(creative),
    read_only: String(readOnly),
    favourites: String(favourites),
  });
  if (q.trim()) params.set("q", q.trim());
  return request<CreatorPage>(`/creators?${params.toString()}`);
}

export function fetchCreatorVolumes(
  id: number,
  group: "all" | "writer" | "artist" | "cover" = "all",
  readOnly = true,
): Promise<CreatorVolumes> {
  const params = new URLSearchParams({
    group,
    read_only: readOnly ? "true" : "false",
  });
  return request<CreatorVolumes>(`/creators/${id}/volumes?${params.toString()}`);
}

export function fetchCreator(id: number): Promise<CreatorDetail> {
  return request<CreatorDetail>(`/creators/${id}`);
}

export function fetchCreatorIssues(
  id: number,
  page: number,
  pageSize: number,
  role: string | null,
  scope: "all" | "shelf",
): Promise<CreatorIssuesPage> {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
    scope,
  });
  if (role) params.set("role", role);
  return request<CreatorIssuesPage>(`/creators/${id}/issues?${params.toString()}`);
}

export function setCreatorFavourite(
  creatorId: number,
  favourite: boolean,
): Promise<CreatorFavouriteState> {
  return request<CreatorFavouriteState>(`/creators/${creatorId}/favourite`, {
    method: favourite ? "PUT" : "DELETE",
  });
}
