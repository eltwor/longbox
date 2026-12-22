// D16: the header's search, and the issue picker's own.

import { request } from "./client";
import type { IssueChoice } from "./lists";

export type SearchSeries = {
  canonical_series_id: number;
  cv_volume_id: number;
  name: string;
  issue_count: number;
  read_count: number;
  cover_url: string | null;
};

export type SearchCharacter = {
  canonical_character_id: number;
  name: string;
  disambiguation: string | null;
  matched_alias: string | null;
};

export type SearchCreator = {
  canonical_creator_id: number;
  name: string;
  matched_alias: string | null;
  cv_creator_id: number | null;
  gcd_creator_id: number | null;
  read_issues: number;
};

export type SearchResponse = {
  series: SearchSeries[];
  characters: SearchCharacter[];
  creators: SearchCreator[];
};

export function fetchSearch(
  q: string,
  limit = 50,
): Promise<SearchResponse> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (q.trim()) params.set("q", q.trim());
  return request<SearchResponse>(`/search?${params.toString()}`);
}

/**
 * Issues by series name, title or number (D16's picker).
 *
 * Its own endpoint rather than a fourth group on `/search`: that one answers
 * "which series shall I open", this one answers "which issue shall I append".
 */
export function searchIssues(q: string, limit = 20): Promise<IssueChoice[]> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (q.trim()) params.set("q", q.trim());
  return request<IssueChoice[]>(`/search/issues?${params.toString()}`);
}
